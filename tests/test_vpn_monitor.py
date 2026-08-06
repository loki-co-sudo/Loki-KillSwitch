import tempfile
import threading
import time
import unittest
from pathlib import Path

from loki_killswitch.vpn_monitor import (
    FailoverPolicy,
    InterfaceState,
    VpnMonitor,
    evaluate_connected,
    format_states,
    get_interface_state,
    get_interfaces_state,
)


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


class EvaluateConnectedTest(unittest.TestCase):
    def test_any_up_is_true_if_at_least_one_interface_is_up(self):
        states = {"wg0": InterfaceState.DOWN, "tun0": InterfaceState.UP}
        self.assertTrue(evaluate_connected(states, FailoverPolicy.ANY_UP))

    def test_any_up_is_false_if_all_interfaces_are_down_or_absent(self):
        states = {"wg0": InterfaceState.DOWN, "tun0": InterfaceState.ABSENT}
        self.assertFalse(evaluate_connected(states, FailoverPolicy.ANY_UP))

    def test_required_ignores_other_interfaces(self):
        states = {"wg0": InterfaceState.DOWN, "tun0": InterfaceState.UP}
        self.assertFalse(
            evaluate_connected(states, FailoverPolicy.REQUIRED, required_interface="wg0")
        )
        self.assertTrue(
            evaluate_connected(states, FailoverPolicy.REQUIRED, required_interface="tun0")
        )

    def test_required_without_required_interface_raises(self):
        with self.assertRaises(ValueError):
            evaluate_connected({"wg0": InterfaceState.UP}, FailoverPolicy.REQUIRED)


class FormatStatesTest(unittest.TestCase):
    def test_single_interface_returns_bare_state_for_backward_compat(self):
        self.assertEqual(format_states({"wg0": InterfaceState.UP}), InterfaceState.UP)

    def test_multiple_interfaces_are_sorted_and_labeled(self):
        states = {"tun0": InterfaceState.ABSENT, "wg0": InterfaceState.UP}
        self.assertEqual(format_states(states), "tun0=absent,wg0=up")


class GetInterfacesStateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.sys_class_net = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_reads_multiple_interfaces(self):
        (self.sys_class_net / "wg0").mkdir()
        (self.sys_class_net / "wg0" / "operstate").write_text("up\n")
        states = get_interfaces_state(["wg0", "tun0"], self.sys_class_net)
        self.assertEqual(states, {"wg0": InterfaceState.UP, "tun0": InterfaceState.ABSENT})


class VpnMonitorMultiInterfaceTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.sys_class_net = Path(self._tmp.name)
        for iface in ("wg0", "tun0"):
            iface_dir = self.sys_class_net / iface
            iface_dir.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def _set_state(self, iface: str, state: str) -> None:
        (self.sys_class_net / iface / "operstate").write_text(state + "\n")

    def test_accepts_single_string_for_backward_compat(self):
        self._set_state("wg0", "up")
        monitor = VpnMonitor("wg0", on_change=lambda c, r: None, sys_class_net=self.sys_class_net)
        raw, changed = monitor.sample()
        self.assertEqual(raw, InterfaceState.UP)
        self.assertTrue(changed)

    def test_any_up_policy_does_not_disconnect_on_failover(self):
        # メインVPN(wg0)が落ちてもバックアップ(tun0)が生きていれば接続扱いのまま。
        self._set_state("wg0", "up")
        self._set_state("tun0", "down")
        monitor = VpnMonitor(
            ["wg0", "tun0"],
            on_change=lambda c, r: None,
            sys_class_net=self.sys_class_net,
            policy=FailoverPolicy.ANY_UP,
        )
        monitor.sample()  # 初回確定(接続)

        self._set_state("wg0", "down")
        self._set_state("tun0", "up")
        _raw, changed = monitor.sample()
        self.assertIsNone(changed)  # どちらか生きているので接続状態のまま変化なし

    def test_required_policy_disconnects_when_required_interface_goes_down(self):
        self._set_state("wg0", "up")
        self._set_state("tun0", "up")
        monitor = VpnMonitor(
            ["wg0", "tun0"],
            on_change=lambda c, r: None,
            sys_class_net=self.sys_class_net,
            policy=FailoverPolicy.REQUIRED,
            required_interface="wg0",
        )
        monitor.sample()  # 初回確定(接続)

        self._set_state("wg0", "down")  # tun0は生きているがrequiredはwg0
        _raw, changed = monitor.sample()
        self.assertFalse(changed)


if __name__ == "__main__":
    unittest.main()
