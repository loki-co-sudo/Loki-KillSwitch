import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from loki_killswitch.tray_app import (
    ICON_ARMED,
    ICON_DANGER,
    ICON_SAFE,
    TrayApp,
    find_cli_path,
    resolve_icon_theme_path,
    run_privileged_command,
    status_to_display,
)


class StatusToDisplayTest(unittest.TestCase):
    def test_daemon_not_running_is_danger_regardless_of_other_fields(self):
        info = {"daemon_running": False, "armed": True, "vpn_connected": True}
        icon, _label, is_danger = status_to_display(info)
        self.assertEqual(icon, ICON_DANGER)
        self.assertTrue(is_danger)

    def test_disconnected_and_unarmed_is_the_most_dangerous_state(self):
        info = {"daemon_running": True, "armed": False, "vpn_connected": False}
        icon, _label, is_danger = status_to_display(info)
        self.assertEqual(icon, ICON_DANGER)
        self.assertTrue(is_danger)

    def test_disconnected_and_armed_is_normal_operation(self):
        info = {"daemon_running": True, "armed": True, "vpn_connected": False}
        icon, _label, is_danger = status_to_display(info)
        self.assertEqual(icon, ICON_ARMED)
        self.assertFalse(is_danger)

    def test_connected_and_unarmed_is_safe(self):
        info = {"daemon_running": True, "armed": False, "vpn_connected": True}
        icon, _label, is_danger = status_to_display(info)
        self.assertEqual(icon, ICON_SAFE)
        self.assertFalse(is_danger)

    def test_connected_and_armed_is_transient_but_not_flagged_as_danger(self):
        # VPN復旧直後、デバウンスにより解除がまだ確定していない一瞬の状態。
        info = {"daemon_running": True, "armed": True, "vpn_connected": True}
        icon, _label, is_danger = status_to_display(info)
        self.assertEqual(icon, ICON_ARMED)
        self.assertFalse(is_danger)


class RunPrivilegedCommandTest(unittest.TestCase):
    def test_returns_error_when_cli_not_found(self):
        # cli_path=Noneは「未解決なのでfind_cli_path()に任せる」の意味なので、
        # 実機にloki-killswitchが実際にインストールされていると誤って見つかって
        # しまう(このリポジトリ自身が実機にインストール済みになったことで顕在化した
        # テストの不備)。「本当に見つからない」場合を明示的に固定するため、
        # find_cli_path自体をNoneに差し替える。
        with patch("loki_killswitch.tray_app.find_cli_path", return_value=None):
            ok, message = run_privileged_command("disarm", cli_path=None)
        self.assertFalse(ok)
        self.assertTrue(message)

    def test_success_returns_true(self):
        with patch("loki_killswitch.tray_app.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stderr="")
            ok, message = run_privileged_command("disarm", cli_path="/usr/local/bin/loki-killswitch")
        self.assertTrue(ok)
        self.assertTrue(message)
        mock_run.assert_called_once()
        called_cmd = mock_run.call_args.args[0]
        self.assertEqual(called_cmd, ["pkexec", "/usr/local/bin/loki-killswitch", "disarm"])

    def test_user_cancel_returns_empty_message_not_error_dialog(self):
        with patch("loki_killswitch.tray_app.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=126, stderr="")
            ok, message = run_privileged_command("disarm", cli_path="/usr/local/bin/loki-killswitch")
        self.assertFalse(ok)
        self.assertEqual(message, "")

    def test_real_failure_returns_stderr_message(self):
        with patch("loki_killswitch.tray_app.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=1, stderr="ufw error")
            ok, message = run_privileged_command("disarm", cli_path="/usr/local/bin/loki-killswitch")
        self.assertFalse(ok)
        self.assertIn("ufw error", message)


class ResolveIconThemePathTest(unittest.TestCase):
    def test_returns_repo_icons_dir_when_present(self):
        # このリポジトリはicons/を同梱しているため、editable install相当の
        # 開発環境では常にこちらが見つかる想定。
        path = resolve_icon_theme_path()
        self.assertIsNotNone(path)
        self.assertTrue((path / "loki-killswitch-safe.svg").exists())


class FindCliPathTest(unittest.TestCase):
    def test_delegates_to_shutil_which(self):
        with patch("loki_killswitch.tray_app.shutil.which", return_value="/usr/local/bin/loki-killswitch") as mock_which:
            path = find_cli_path()
        mock_which.assert_called_once_with("loki-killswitch")
        self.assertEqual(path, "/usr/local/bin/loki-killswitch")


def _make_gi_mocks():
    gtk = MagicMock()
    gtk.MenuItem.side_effect = lambda label: MagicMock(name=f"MenuItem({label})")
    glib = MagicMock()
    app_indicator = MagicMock()
    indicator_instance = MagicMock()
    app_indicator.Indicator.new.return_value = indicator_instance
    return gtk, glib, app_indicator, indicator_instance


class TrayAppConstructionTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.config_path = Path(self._tmp.name) / "config.json"
        self.config_path.write_text('{"vpn": {"interface": "wg0", "allowed_exceptions": []}}')

    def tearDown(self):
        self._tmp.cleanup()

    def test_construction_disables_actions_when_cli_not_found(self):
        gtk, glib, app_indicator, indicator_instance = _make_gi_mocks()
        with patch("loki_killswitch.tray_app.find_cli_path", return_value=None):
            app = TrayApp(gtk, glib, app_indicator, config_path=str(self.config_path))
        app._disarm_item.set_sensitive.assert_called_with(False)
        app._restore_item.set_sensitive.assert_called_with(False)
        indicator_instance.set_menu.assert_called_once()

    def test_construction_registers_poll_timeout(self):
        gtk, glib, app_indicator, _indicator_instance = _make_gi_mocks()
        with patch("loki_killswitch.tray_app.find_cli_path", return_value="/usr/local/bin/loki-killswitch"):
            TrayApp(gtk, glib, app_indicator, config_path=str(self.config_path))
        glib.timeout_add_seconds.assert_called_once()


class ShowDetailIntegrationTest(unittest.TestCase):
    """advisor指摘: status_to_displayのテストはリテラル辞書を使うため、
    get_status()自体の戻り値の形が崩れても検知できない。ここではモックせず
    実際のget_status()をTrayApp._on_show_detailへ通し、info['iface']等への
    直接アクセスがKeyErrorにならないことを固定化する。
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self._tmp.cleanup()

    def _build_app(self, vpn_config: dict) -> TrayApp:
        config_path = Path(self._tmp.name) / "config.json"
        import json

        config_path.write_text(json.dumps({"vpn": vpn_config}))
        gtk, glib, app_indicator, _indicator_instance = _make_gi_mocks()
        with patch("loki_killswitch.tray_app.find_cli_path", return_value=None):
            return TrayApp(gtk, glib, app_indicator, config_path=str(config_path))

    def test_show_detail_with_single_interface_config_does_not_raise(self):
        app = self._build_app({"interface": "wg0", "allowed_exceptions": []})
        app._on_show_detail(None)  # 例外を投げないことを確認する
        dialog = app._gtk.MessageDialog.return_value
        detail_text = dialog.format_secondary_text.call_args.args[0]
        self.assertIn("wg0", detail_text)

    def test_show_detail_with_multiple_interfaces_config_does_not_raise(self):
        app = self._build_app({"interfaces": ["wg0", "tun0"], "policy": "any_up"})
        app._on_show_detail(None)  # 例外を投げないことを確認する
        dialog = app._gtk.MessageDialog.return_value
        detail_text = dialog.format_secondary_text.call_args.args[0]
        self.assertIn("wg0", detail_text)
        self.assertIn("tun0", detail_text)


if __name__ == "__main__":
    unittest.main()
