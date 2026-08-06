import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from loki_killswitch.systemd_service import install_service, uninstall_service


class SystemdServiceTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.unit_src = self.tmp_path / "loki-killswitch.service"
        self.unit_src.write_text("[Unit]\nDescription=test\n")
        self.unit_dst = self.tmp_path / "etc-systemd-system" / "loki-killswitch.service"

    def tearDown(self):
        self._tmp.cleanup()

    def test_install_dry_run_does_not_touch_filesystem_or_subprocess(self):
        with patch("loki_killswitch.systemd_service.subprocess.run") as mock_run:
            actions = install_service(self.unit_src, self.unit_dst, dry_run=True)
        mock_run.assert_not_called()
        self.assertFalse(self.unit_dst.exists())
        self.assertTrue(any("daemon-reload" in a for a in actions))
        self.assertTrue(any("enable" in a for a in actions))

    def test_install_writes_unit_file_and_calls_systemctl(self):
        with patch("loki_killswitch.systemd_service.subprocess.run") as mock_run:
            install_service(self.unit_src, self.unit_dst, dry_run=False)
        self.assertEqual(self.unit_dst.read_text(), self.unit_src.read_text())
        called_args = [call.args[0] for call in mock_run.call_args_list]
        self.assertIn(["systemctl", "daemon-reload"], called_args)
        self.assertIn(["systemctl", "enable", "loki-killswitch.service"], called_args)

    def test_uninstall_dry_run_does_not_touch_filesystem_or_subprocess(self):
        self.unit_dst.parent.mkdir(parents=True, exist_ok=True)
        self.unit_dst.write_text("[Unit]\n")
        with patch("loki_killswitch.systemd_service.subprocess.run") as mock_run:
            uninstall_service(self.unit_dst, dry_run=True)
        mock_run.assert_not_called()
        self.assertTrue(self.unit_dst.exists())

    def test_uninstall_removes_unit_file_and_calls_systemctl(self):
        self.unit_dst.parent.mkdir(parents=True, exist_ok=True)
        self.unit_dst.write_text("[Unit]\n")
        with patch("loki_killswitch.systemd_service.subprocess.run") as mock_run:
            uninstall_service(self.unit_dst, dry_run=False)
        self.assertFalse(self.unit_dst.exists())
        called_args = [call.args[0] for call in mock_run.call_args_list]
        self.assertIn(["systemctl", "stop", "loki-killswitch.service"], called_args)
        self.assertIn(["systemctl", "disable", "loki-killswitch.service"], called_args)

    def test_uninstall_when_unit_file_missing_is_safe(self):
        with patch("loki_killswitch.systemd_service.subprocess.run"):
            actions = uninstall_service(self.unit_dst, dry_run=False)
        self.assertTrue(actions)


if __name__ == "__main__":
    unittest.main()
