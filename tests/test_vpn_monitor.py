import tempfile
import threading
import time
import unittest
from pathlib import Path

from loki_killswitch.vpn_monitor import InterfaceState, VpnMonitor, get_interface_state


class VpnMonitorTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.sys_class_net = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_absent_interface_is_reported_as_absent(self):
        state = get_interface_state("wg0", sys_class_net=self.sys_class_net)
        self.assertEqual(state, InterfaceState.ABSENT)

    def test_up_interface_is_reported_as_up(self):
        iface_dir = self.sys_class_net / "wg0"
        iface_dir.mkdir()
        (iface_dir / "operstate").write_text("up\n")
        self.assertEqual(get_interface_state("wg0", sys_class_net=self.sys_class_net), InterfaceState.UP)

    def test_down_interface_is_reported_as_down(self):
        iface_dir = self.sys_class_net / "wg0"
        iface_dir.mkdir()
        (iface_dir / "operstate").write_text("down\n")
        self.assertEqual(get_interface_state("wg0", sys_class_net=self.sys_class_net), InterfaceState.DOWN)


class VpnMonitorDebounceTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.sys_class_net = Path(self._tmp.name)
        self.iface_dir = self.sys_class_net / "wg0"
        self.iface_dir.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def _set_state(self, state: str) -> None:
        (self.iface_dir / "operstate").write_text(state + "\n")

    def _make_monitor(self, **kwargs) -> VpnMonitor:
        return VpnMonitor(
            "wg0",
            on_change=lambda connected, raw: None,
            sys_class_net=self.sys_class_net,
            **kwargs,
        )

    def test_first_sample_confirms_immediately_without_debounce(self):
        self._set_state("up")
        monitor = self._make_monitor(down_confirm_samples=5, up_confirm_samples=5)
        raw, changed = monitor.sample()
        self.assertEqual(raw, InterfaceState.UP)
        self.assertTrue(changed)

    def test_disconnect_is_confirmed_on_first_down_sample_by_default(self):
        self._set_state("up")
        monitor = self._make_monitor()
        monitor.sample()  # 初回確定(connected)

        self._set_state("down")
        raw, changed = monitor.sample()
        self.assertEqual(raw, InterfaceState.DOWN)
        self.assertFalse(changed)  # down_confirm_samples=1で即座に確定するのでFalse=切断

    def test_reconnect_requires_multiple_consecutive_up_samples(self):
        self._set_state("down")
        monitor = self._make_monitor(up_confirm_samples=3)
        monitor.sample()  # 初回確定(切断)

        self._set_state("up")
        _, changed1 = monitor.sample()
        _, changed2 = monitor.sample()
        _, changed3 = monitor.sample()
        self.assertIsNone(changed1)
        self.assertIsNone(changed2)
        self.assertTrue(changed3)

    def test_flapping_does_not_prematurely_confirm_reconnect(self):
        self._set_state("down")
        monitor = self._make_monitor(up_confirm_samples=3)
        monitor.sample()  # 初回確定(切断)

        self._set_state("up")
        monitor.sample()
        self._set_state("down")
        raw, changed = monitor.sample()
        # up確認カウンタがリセットされ、まだ切断確定のままなので変化なし扱い
        self.assertIsNone(changed)
        self.assertEqual(raw, InterfaceState.DOWN)

    def test_run_calls_on_change_and_stops_cleanly(self):
        self._set_state("up")
        events: list[tuple[bool, str]] = []
        stop_event = threading.Event()
        monitor = VpnMonitor(
            "wg0",
            on_change=lambda connected, raw: events.append((connected, raw)),
            stop_event=stop_event,
            sys_class_net=self.sys_class_net,
            poll_interval_sec=0.01,
        )
        monitor.start()
        time.sleep(0.05)
        stop_event.set()
        monitor.join(timeout=1)
        self.assertFalse(monitor.is_alive())
        self.assertIn((True, InterfaceState.UP), events)


if __name__ == "__main__":
    unittest.main()
