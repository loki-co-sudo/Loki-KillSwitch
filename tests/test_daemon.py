import json
import signal
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from loki_killswitch.daemon import KillSwitchDaemon, disarm, get_status, restore_firewall
from tests.test_firewall import _fake_run_factory


class DaemonTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.sys_class_net = self.tmp_path / "sys_class_net"
        self.sys_class_net.mkdir()
        self.backup_dir = self.tmp_path / "lockdown-state"
        self.pid_file = self.tmp_path / "loki-killswitch.pid"

    def tearDown(self):
        self._tmp.cleanup()

    def _set_iface_state(self, iface: str, state: str) -> None:
        iface_dir = self.sys_class_net / iface
        iface_dir.mkdir(exist_ok=True)
        (iface_dir / "operstate").write_text(state + "\n")

    def _config(self, **overrides):
        config = {
            "scan_interval_sec": 0.01,
            "pid_file": str(self.pid_file),
            "lockdown_backup_dir": str(self.backup_dir),
            "vpn": {"interface": "wg0", "allowed_exceptions": ["8.8.8.8"]},
        }
        config.update(overrides)
        return config


class GetStatusTest(DaemonTestBase):
    def test_reports_absent_interface_and_disarmed(self):
        info = get_status(self._config(), sys_class_net=self.sys_class_net)
        self.assertEqual(info["vpn_state"], "absent")
        self.assertFalse(info["vpn_connected"])
        self.assertFalse(info["armed"])
        self.assertFalse(info["daemon_running"])

    def test_reports_connected_when_interface_is_up(self):
        self._set_iface_state("wg0", "up")
        info = get_status(self._config(), sys_class_net=self.sys_class_net)
        self.assertTrue(info["vpn_connected"])

    def test_reports_daemon_running_when_pid_file_points_to_live_process(self):
        import os

        self.pid_file.write_text(str(os.getpid()))
        info = get_status(self._config(), sys_class_net=self.sys_class_net)
        self.assertTrue(info["daemon_running"])

    def test_reports_daemon_not_running_when_pid_file_points_to_dead_process(self):
        # PID 1は通常このコンテナ/テスト環境から見えないPID空間に居ることが多いが、
        # ここでは「まず存在しえない非常に大きいPID」を使い判定ロジックだけを検証する。
        self.pid_file.write_text("999999")
        info = get_status(self._config(), sys_class_net=self.sys_class_net)
        self.assertFalse(info["daemon_running"])

    def test_multi_interface_any_up_reports_connected_via_backup(self):
        # docs/ROADMAP.md Phase 3 T3-1: メイン(wg0)が落ちていてもバックアップ
        # (tun0)が生きていればvpn_connectedはTrueになる(failover)。
        self._set_iface_state("wg0", "down")
        self._set_iface_state("tun0", "up")
        config = self._config(vpn={"interfaces": ["wg0", "tun0"], "policy": "any_up"})
        info = get_status(config, sys_class_net=self.sys_class_net)
        self.assertTrue(info["vpn_connected"])
        self.assertEqual(info["interfaces"], {"wg0": "down", "tun0": "up"})

    def test_multi_interface_required_policy_ignores_backup(self):
        self._set_iface_state("wg0", "down")
        self._set_iface_state("tun0", "up")
        config = self._config(
            vpn={"interfaces": ["wg0", "tun0"], "policy": "required", "required_interface": "wg0"}
        )
        info = get_status(config, sys_class_net=self.sys_class_net)
        self.assertFalse(info["vpn_connected"])
        self.assertEqual(info["iface"], "wg0")

    def test_get_status_shape_is_safe_for_cli_and_tray_consumers(self):
        # tray_app.TrayApp._on_show_detail / cli.pyのstatus表示は info['iface'] /
        # info['vpn_state'] / info.get('interfaces', {}) に依存している。
        # get_status()の戻り値の形を変えたときに、これらのキーが欠けていないかを
        # 直接固定化する(advisor指摘: status_to_displayのテストはリテラル辞書を
        # 使っているため、get_status()自体の形の崩れを検知できない)。
        info = get_status(self._config(), sys_class_net=self.sys_class_net)
        for key in ("iface", "vpn_state", "interfaces", "vpn_connected", "armed", "daemon_running"):
            self.assertIn(key, info)


class DisarmRestoreTest(DaemonTestBase):
    def test_disarm_is_noop_when_not_armed(self):
        self.assertTrue(disarm(self._config()))

    def test_disarm_clears_marker_when_armed(self):
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()):
            from loki_killswitch.daemon import _build_firewall

            firewall = _build_firewall(self._config(), dry_run=False, logger=None)
            firewall.apply_lockdown()
            self.assertTrue(firewall.is_armed())

            ok = disarm(self._config())
        self.assertTrue(ok)
        self.assertFalse(_build_firewall(self._config(), dry_run=False, logger=None).is_armed())

    def test_restore_firewall_falls_back_to_marker_less_cleanup(self):
        # markerファイルが無い(=デーモンがmarker書き込み前にクラッシュした)状態でも、
        # restore-firewallは現在の設定から推測した決定的なルール集合で復旧を試みる。
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()):
            ok = restore_firewall(self._config())
        self.assertTrue(ok)

    def test_restore_firewall_is_alias_for_disarm(self):
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()):
            from loki_killswitch.daemon import _build_firewall

            firewall = _build_firewall(self._config(), dry_run=False, logger=None)
            firewall.apply_lockdown()

            ok = restore_firewall(self._config())
        self.assertTrue(ok)


class KillSwitchDaemonLifecycleTest(DaemonTestBase):
    def test_startup_arms_when_vpn_is_down(self):
        self._set_iface_state("wg0", "down")
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()):
            daemon = KillSwitchDaemon(self._config(), dry_run=False, sys_class_net=self.sys_class_net)
            daemon._monitor.start()
            time.sleep(0.1)
            self.assertTrue(daemon._firewall.is_armed())
            daemon.stop()
        self.assertFalse(daemon._firewall.is_armed())
        self.assertFalse(self.pid_file.exists())

    def test_daemon_does_not_arm_when_backup_interface_is_up(self):
        # docs/ROADMAP.md Phase 3 T3-1: any_upポリシーでは、設定した
        # インターフェースのいずれか1つでも生きていれば武装しない(failover)。
        self._set_iface_state("wg0", "down")
        self._set_iface_state("tun0", "up")
        config = self._config(vpn={"interfaces": ["wg0", "tun0"], "policy": "any_up"})
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()):
            daemon = KillSwitchDaemon(config, dry_run=False, sys_class_net=self.sys_class_net)
            daemon._monitor.start()
            time.sleep(0.05)
            self.assertFalse(daemon._firewall.is_armed())
            daemon._stop_event.set()
            daemon._monitor.join(timeout=1)

    def test_pid_file_is_world_readable(self):
        # GUIトレイは非root権限で動き、get_status()がpid_fileを読んで
        # daemon_runningを判定する。UMask=0077下(systemdユニット)では既定0600に
        # なってしまい、PermissionErrorをOSErrorとして握りつぶして常に
        # 「デーモンが動いていない」(危険/赤)と誤判定するため、明示的に
        # 0644であることを固定するリグレッションテスト。
        self._set_iface_state("wg0", "down")
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()):
            daemon = KillSwitchDaemon(self._config(), dry_run=False, sys_class_net=self.sys_class_net)
            daemon._write_pid_file()
            mode = self.pid_file.stat().st_mode & 0o777
            self.assertEqual(mode, 0o644)
            daemon._remove_pid_file()

    def test_startup_releases_stale_marker_when_vpn_already_up(self):
        self._set_iface_state("wg0", "up")
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()):
            from loki_killswitch.daemon import _build_firewall

            # 前回起動時に武装したまま異常終了した状況を再現する。
            stale_firewall = _build_firewall(self._config(), dry_run=False, logger=None)
            self._set_iface_state("wg0", "down")
            stale_firewall.apply_lockdown()
            self.assertTrue(stale_firewall.is_armed())

            self._set_iface_state("wg0", "up")
            daemon = KillSwitchDaemon(self._config(), dry_run=False, sys_class_net=self.sys_class_net)
            daemon._monitor.start()
            time.sleep(0.1)
            self.assertFalse(daemon._firewall.is_armed())
            daemon._stop_event.set()
            daemon._monitor.join(timeout=1)

    def test_signal_handler_only_sets_stop_event_without_blocking(self):
        daemon = KillSwitchDaemon(self._config(), dry_run=True, sys_class_net=self.sys_class_net)
        self.assertFalse(daemon._stop_event.is_set())
        daemon._on_signal(signal.SIGTERM, None)
        self.assertTrue(daemon._stop_event.is_set())

    def test_on_vpn_change_does_not_rearm_after_stop_event_set(self):
        self._set_iface_state("wg0", "down")
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()):
            daemon = KillSwitchDaemon(self._config(), dry_run=False, sys_class_net=self.sys_class_net)
            daemon._stop_event.set()
            # 監視スレッドを起動していない状態で、遅延したコールバックが
            # 発火したのと同じ状況を直接シミュレートする。
            daemon._on_vpn_change(False, "down")
        self.assertFalse(daemon._firewall.is_armed())

    def test_momentary_vpn_blip_arms_then_self_heals(self):
        """docs/ROADMAP.md Phase 4 T4-1(誤検知・誤動作の回帰スイート)。

        ROADMAP原文は「VPNの一瞬の瞬断(数百ms)で誤ってキルスイッチが作動しない」
        ことを求めているが、T1-1で意図的に選んだ非対称デバウンス
        (down_confirm_samples=既定1=即時武装)の下では、瞬断でも実際にサンプル
        された時点で一瞬武装しうる。これは「切断の見逃し」という最悪の事故を
        避けるための設計判断であり、down側を遅らせて瞬断を無視する方向の
        「修正」はしない(docs/HANDOFF.md参照)。
        このテストが固定化するのは、ROADMAPの実質的な意図である
        「瞬断で武装しっぱなしにならず自己回復する」こと。
        """
        self._set_iface_state("wg0", "up")
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()):
            daemon = KillSwitchDaemon(self._config(), dry_run=False, sys_class_net=self.sys_class_net)
            daemon._monitor.start()
            time.sleep(0.05)
            self.assertFalse(daemon._firewall.is_armed())

            # 瞬断: 一瞬downにする(down_confirm_samples=1なので即座に武装する)
            self._set_iface_state("wg0", "down")
            time.sleep(0.05)
            self.assertTrue(daemon._firewall.is_armed())

            # 即座に復旧: up_confirm_samples(既定3)分の連続UPで自己回復する
            self._set_iface_state("wg0", "up")
            time.sleep(0.15)
            self.assertFalse(daemon._firewall.is_armed())

            daemon._stop_event.set()
            daemon._monitor.join(timeout=1)

    def test_rapid_flapping_does_not_reapply_or_duplicate_rules(self):
        """docs/ROADMAP.md Phase 4 T4-1。フラッピング中に武装済みのまま何度
        down判定が続いても、apply_lockdownが再実行されない(=UFWルールが
        増殖しない)ことを固定化する回帰テスト。
        """
        self._set_iface_state("wg0", "down")
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()) as mock_run:
            daemon = KillSwitchDaemon(self._config(), dry_run=False, sys_class_net=self.sys_class_net)
            daemon._monitor.start()
            time.sleep(0.05)
            self.assertTrue(daemon._firewall.is_armed())
            call_count_after_arm = mock_run.call_count

            # up確認カウンタが毎回リセットされる程度の短い上下動(再接続は確定しない)
            for _ in range(5):
                self._set_iface_state("wg0", "up")
                time.sleep(0.02)
                self._set_iface_state("wg0", "down")
                time.sleep(0.02)

            self.assertTrue(daemon._firewall.is_armed())
            self.assertEqual(mock_run.call_count, call_count_after_arm)

            daemon._stop_event.set()
            daemon._monitor.join(timeout=1)

    def test_stop_only_releases_lockdown_armed_by_this_instance(self):
        # 他インスタンス(または手動操作)が作ったmarkerを、無関係なstop()が
        # 誤って解除してしまわないことを確認する。
        self._set_iface_state("wg0", "up")
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()):
            from loki_killswitch.daemon import _build_firewall

            other_firewall = _build_firewall(self._config(), dry_run=False, logger=None)
            self._set_iface_state("wg0", "down")
            other_firewall.apply_lockdown()
            self.assertTrue(other_firewall.is_armed())

            self._set_iface_state("wg0", "up")
            daemon = KillSwitchDaemon(self._config(), dry_run=False, sys_class_net=self.sys_class_net)
            # このインスタンスは何も武装していないので、stop()はother_firewallが
            # 作ったmarkerに触れてはいけない。
            daemon.stop()
        self.assertTrue(other_firewall.is_armed())

    def test_notifies_on_arm_and_on_real_release(self):
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()):
            daemon = KillSwitchDaemon(self._config(), dry_run=False, sys_class_net=self.sys_class_net)
            with patch.object(daemon._notifier, "notify") as mock_notify:
                daemon._on_vpn_change(False, "down")
                self.assertEqual(mock_notify.call_args.kwargs.get("urgency"), "critical")

                mock_notify.reset_mock()
                daemon._on_vpn_change(True, "up")
                self.assertEqual(mock_notify.call_args.kwargs.get("urgency"), "normal")

    def test_exports_events_when_event_export_enabled(self):
        event_export_path = self.tmp_path / "events.jsonl"
        config = self._config(
            event_export={"enabled": True, "output_path": str(event_export_path), "min_severity": "low"}
        )
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()):
            daemon = KillSwitchDaemon(config, dry_run=False, sys_class_net=self.sys_class_net)
            daemon._on_vpn_change(False, "down")
            daemon._on_vpn_change(True, "up")

        lines = event_export_path.read_text(encoding="utf-8").splitlines()
        events = [json.loads(line) for line in lines]
        self.assertEqual([e["event_type"] for e in events], ["lockdown_applied", "lockdown_released"])
        self.assertEqual(events[0]["severity"], "critical")
        self.assertEqual(events[1]["severity"], "low")

    def test_does_not_export_events_when_disabled_by_default(self):
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()):
            daemon = KillSwitchDaemon(self._config(), dry_run=False, sys_class_net=self.sys_class_net)
            self.assertIsNone(daemon._event_exporter)
            daemon._on_vpn_change(False, "down")  # 例外を投げないことを確認する

    def test_does_not_notify_release_when_nothing_was_armed(self):
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()):
            daemon = KillSwitchDaemon(self._config(), dry_run=False, sys_class_net=self.sys_class_net)
            with patch.object(daemon._notifier, "notify") as mock_notify:
                daemon._on_vpn_change(True, "up")
                mock_notify.assert_not_called()

    def test_stop_is_idempotent_safe_under_concurrent_release(self):
        self._set_iface_state("wg0", "down")
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=_fake_run_factory()):
            daemon = KillSwitchDaemon(self._config(), dry_run=False, sys_class_net=self.sys_class_net)
            daemon._monitor.start()
            time.sleep(0.1)
            daemon.stop()
            # stop()を2回呼んでも例外にならず、markerも解除されたままであること。
            daemon.stop()
        self.assertFalse(daemon._firewall.is_armed())


class ArmingFailureTest(DaemonTestBase):
    """武装できなかったのに「遮断しました」と通知しないことを固定化する。"""

    def _disconnect(self, fake_run, dry_run=False, protection_marker=None):
        """VPN切断を1回通知し、(デーモン, 通知のタイトル, 出力イベント種別)を返す。"""
        events_path = self.tmp_path / "events.jsonl"
        config = self._config(
            event_export={"enabled": True, "output_path": str(events_path), "min_severity": "low"}
        )
        with patch("loki_killswitch.firewall.subprocess.run", side_effect=fake_run):
            daemon = KillSwitchDaemon(config, dry_run=dry_run, sys_class_net=self.sys_class_net)
            daemon._firewall._ufw_path = "ufw"
            daemon._firewall._loki_protection_marker_path = (
                protection_marker or self.tmp_path / "no-protection-marker.json"
            )
            with patch.object(daemon._notifier, "notify") as mock_notify:
                daemon._on_vpn_change(False, "down")
        titles = [call.args[0] for call in mock_notify.call_args_list]
        self.assertEqual([call.kwargs["urgency"] for call in mock_notify.call_args_list], ["critical"])
        events = [json.loads(line)["event_type"] for line in events_path.read_text(encoding="utf-8").splitlines()]
        return daemon, titles, events

    def _assert_reported_as_failure(self, result):
        daemon, titles, events = result
        self.assertEqual(titles, ["⚠ Loki KillSwitch 武装失敗"])
        self.assertEqual(events, ["lockdown_failed"])
        self.assertFalse(daemon._armed_by_me)
        self.assertFalse(daemon._firewall.is_armed())

    def test_reports_failure_when_ufw_is_inactive(self):
        self._assert_reported_as_failure(self._disconnect(_fake_run_factory(active=False)))

    def test_reports_failure_when_protection_default_deny_is_applied(self):
        marker = self.tmp_path / "applied.json"
        marker.write_text("{}")
        self._assert_reported_as_failure(
            self._disconnect(_fake_run_factory(), protection_marker=marker)
        )

    def test_reports_failure_when_ufw_command_fails(self):
        self._assert_reported_as_failure(self._disconnect(_fake_run_factory(fail_args=["deny"])))

    def test_reports_success_when_armed(self):
        daemon, titles, events = self._disconnect(_fake_run_factory())
        self.assertEqual(titles, ["⚠ Loki KillSwitch 作動"])
        self.assertEqual(events, ["lockdown_applied"])
        self.assertTrue(daemon._armed_by_me)

    def test_dry_run_keeps_reporting_success(self):
        _daemon, titles, events = self._disconnect(_fake_run_factory(), dry_run=True)
        self.assertEqual(titles, ["⚠ Loki KillSwitch 作動"])
        self.assertEqual(events, ["lockdown_applied"])


if __name__ == "__main__":
    unittest.main()
