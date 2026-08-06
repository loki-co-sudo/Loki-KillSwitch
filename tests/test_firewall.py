import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from loki_killswitch.firewall import RULE_COMMENT_TAG, FirewallController


def _fake_run_factory(active=True, default_outgoing="allow", fail_args=None):
    """subprocess.run の差し替え用。ufw_path付き引数リストを見て応答を組み立てる。"""
    fail_args = fail_args or []

    class _Result:
        def __init__(self, returncode=0, stdout="", stderr=""):
            self.returncode = returncode
            self.stdout = stdout
            self.stderr = stderr

    def _fake_run(cmd, check=False, timeout=10, capture_output=True, text=True):
        args = cmd[1:] if cmd and cmd[0] in ("ufw", "sudo") else cmd
        if args and args[0] == "sudo":
            args = args[1:]
        if "status" in args and "verbose" in args:
            status_line = "Status: active" if active else "Status: inactive"
            return _Result(0, f"{status_line}\nDefault: deny (incoming), {default_outgoing} (outgoing)\n")
        if "status" in args:
            return _Result(0, "Status: active\n" if active else "Status: inactive\n")
        if any(f in cmd for f in fail_args):
            return _Result(1, "", "failed")
        return _Result(0, "", "")

    return _fake_run


class FirewallControllerTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.backup_dir = Path(self._tmp.name) / "lockdown-state"
        self.missing_loki_protection_marker = Path(self._tmp.name) / "no-loki-protection-marker.json"

    def tearDown(self):
        self._tmp.cleanup()

    def _make_controller(self, dry_run=False, allowed_exceptions=None, loki_protection_marker=None):
        return FirewallController(
            interfaces="wg0",
            allowed_exceptions=allowed_exceptions or [],
            dry_run=dry_run,
            backup_dir=self.backup_dir,
            ufw_path="ufw",
            loki_protection_marker_path=loki_protection_marker or self.missing_loki_protection_marker,
        )

    def test_dry_run_apply_never_calls_subprocess_and_does_not_arm(self):
        controller = self._make_controller(dry_run=True, allowed_exceptions=["8.8.8.8"])
        with patch("loki_killswitch.firewall.subprocess.run") as mock_run:
            cmds = controller.apply_lockdown()
        mock_run.assert_not_called()
        self.assertTrue(any("deny outgoing" in c for c in cmds))
        self.assertFalse(controller.is_armed())

    def test_apply_includes_tag_on_every_allow_command(self):
        controller = self._make_controller(allowed_exceptions=["8.8.8.8"])
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()):
            cmds = controller.apply_lockdown()
        allow_cmds = [c for c in cmds if " allow " in c]
        self.assertTrue(allow_cmds)
        for c in allow_cmds:
            self.assertIn(f"comment {RULE_COMMENT_TAG}", c)

    def test_apply_skips_when_loki_protection_marker_exists(self):
        loki_marker = Path(self._tmp.name) / "loki-protection-applied.json"
        loki_marker.write_text("{}")
        controller = self._make_controller(loki_protection_marker=loki_marker)
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()) as mock_run:
            cmds = controller.apply_lockdown()
        mock_run.assert_not_called()
        self.assertEqual(cmds, [])
        self.assertFalse(controller.is_armed())

    def test_apply_refuses_when_ufw_not_active(self):
        controller = self._make_controller()
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory(active=False)):
            cmds = controller.apply_lockdown()
        self.assertEqual(cmds, [])
        self.assertFalse(controller.is_armed())

    def test_apply_writes_world_readable_marker_and_arms(self):
        controller = self._make_controller(allowed_exceptions=["8.8.8.8"])
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()):
            controller.apply_lockdown()
        self.assertTrue(controller.is_armed())
        mode = controller.marker_path().stat().st_mode & 0o777
        self.assertEqual(mode, 0o644)
        marker = json.loads(controller.marker_path().read_text())
        self.assertEqual(marker["original_output_policy"], "allow")
        self.assertIn("rule_specs", marker)

    def test_apply_is_idempotent_when_already_armed(self):
        controller = self._make_controller()
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()) as mock_run:
            controller.apply_lockdown()
            call_count_after_first = mock_run.call_count
            cmds_second = controller.apply_lockdown()
        self.assertEqual(cmds_second, [])
        self.assertEqual(mock_run.call_count, call_count_after_first)

    def test_release_restores_policy_and_removes_marker(self):
        controller = self._make_controller(allowed_exceptions=["8.8.8.8"])
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory(default_outgoing="allow")):
            controller.apply_lockdown()
            self.assertTrue(controller.is_armed())
            cmds = controller.release_lockdown()
        self.assertTrue(any("default allow outgoing" in c for c in cmds))
        self.assertFalse(controller.is_armed())

    def test_release_keeps_marker_when_delete_command_fails(self):
        controller = self._make_controller(allowed_exceptions=["8.8.8.8"])
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()):
            controller.apply_lockdown()
        self.assertTrue(controller.is_armed())

        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory(fail_args=["delete"])):
            controller.release_lockdown()
        # 削除コマンドが失敗した場合、markerを消してはいけない
        # (「解除済み」と偽ると、実際には遮断されたままrestore-firewallの手段を失うため)。
        self.assertTrue(controller.is_armed())

    def test_release_when_not_armed_is_noop(self):
        controller = self._make_controller()
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()) as mock_run:
            cmds = controller.release_lockdown()
        mock_run.assert_not_called()
        self.assertEqual(cmds, [])

    def test_invalid_exception_entry_is_skipped(self):
        controller = self._make_controller(allowed_exceptions=["not-an-ip", "8.8.8.8"])
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()):
            cmds = controller.apply_lockdown()
        self.assertFalse(any("not-an-ip" in c for c in cmds))
        self.assertTrue(any("8.8.8.8" in c for c in cmds))

    def test_exception_with_port_generates_tcp_and_udp_rules(self):
        controller = self._make_controller(allowed_exceptions=["8.8.8.8:53"])
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()):
            cmds = controller.apply_lockdown()
        self.assertTrue(any("port 53" in c and "proto tcp" in c for c in cmds))
        self.assertTrue(any("port 53" in c and "proto udp" in c for c in cmds))

    def test_exception_with_explicit_proto_generates_single_rule(self):
        controller = self._make_controller(allowed_exceptions=["8.8.8.8:53/udp"])
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()):
            cmds = controller.apply_lockdown()
        proto_cmds = [c for c in cmds if "port 53" in c]
        self.assertEqual(len(proto_cmds), 1)
        self.assertIn("proto udp", proto_cmds[0])

    def test_repeated_arm_disarm_cycles_do_not_leak_rules(self):
        """docs/ROADMAP.md Phase 4 T4-1: 停止→起動(武装→解除)を繰り返しても
        UFWルールが増殖しない(冪等性)ことを固定化する回帰テスト。

        モックはUFWの実ルールテーブルを再現しないため、「テーブルが増えない」こと
        自体は直接見られない。代わりに、武装で追加したallowルールの数と、解除で
        発行したdeleteルールの数(=中身も含めて)が全サイクルにわたって一致することを
        確認する。もしrelease_lockdownがある回だけ削除を取りこぼす/多重発行する
        バグが混入すれば、このassertが失敗する。
        """
        controller = self._make_controller(allowed_exceptions=["8.8.8.8"])
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()) as mock_run:
            for _ in range(5):
                controller.apply_lockdown()
                self.assertTrue(controller.is_armed())
                controller.release_lockdown()
                self.assertFalse(controller.is_armed())

        add_allow_specs = []
        delete_allow_specs = []
        for call in mock_run.call_args_list:
            cmd = [a for a in call.args[0] if a != "sudo"]
            rest = cmd[1:]  # "ufw"を除く
            if not rest:
                continue
            if rest[0] == "delete":
                delete_allow_specs.append(tuple(rest[1:]))
            elif rest[0] == "allow":
                add_allow_specs.append(tuple(rest))

        self.assertEqual(len(add_allow_specs), 5 * 3)  # lo・wg0・8.8.8.8 の3ルール x 5サイクル
        self.assertEqual(sorted(add_allow_specs), sorted(delete_allow_specs))


if __name__ == "__main__":
    unittest.main()
