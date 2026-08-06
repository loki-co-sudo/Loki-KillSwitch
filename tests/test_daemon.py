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

    def test_reports_connected_when_interface_is_up(self):
        self._set_iface_state("wg0", "up")
        info = get_status(self._config(), sys_class_net=self.sys_class_net)
        self.assertTrue(info["vpn_connected"])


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


if __name__ == "__main__":
    unittest.main()
