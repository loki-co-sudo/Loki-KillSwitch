import tempfile
import unittest
from pathlib import Path

from loki_killswitch.vpn_monitor import InterfaceState, get_interface_state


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


if __name__ == "__main__":
    unittest.main()
