import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from loki_killswitch import __version__
from loki_killswitch.cli import build_parser, main


class CliTest(unittest.TestCase):
    def test_version_flag_exits_zero(self):
        with self.assertRaises(SystemExit) as ctx:
            build_parser().parse_args(["--version"])
        self.assertEqual(ctx.exception.code, 0)

    def test_missing_command_is_required(self):
        with self.assertRaises(SystemExit):
            build_parser().parse_args([])

    def test_status_command_is_implemented_and_returns_zero(self):
        # T1-3でstatusを実装したため、旧来の「未実装」プレースホルダー挙動
        # (常に1を返す)は本コミットで置き換える。statusはroot権限無しで
        # 読める情報(marker + operstate)だけで完結するので、テスト環境でも
        # 安全に実行できる(ufwコマンドは一切呼ばれない)。
        exit_code = main(["--config", "/tmp/this-path-should-not-exist-loki-killswitch.json", "status"])
        self.assertEqual(exit_code, 0)

    def test_init_config_creates_file_and_returns_zero(self):
        # T2-1でinit-configを実装したため、旧来の「未実装」プレースホルダー挙動
        # (常に1を返す)は本コミットで置き換える。
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "config.json"
            exit_code = main(["--config", str(target), "init-config"])
            self.assertEqual(exit_code, 0)
            self.assertTrue(target.exists())
            config = json.loads(target.read_text())
            self.assertIn("vpn", config)


    def test_status_command_shows_all_interfaces_when_multiple_configured(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            config_path.write_text(
                json.dumps({"vpn": {"interfaces": ["wg0", "tun0"], "policy": "any_up"}})
            )
            captured = io.StringIO()
            old_stdout = sys.stdout
            sys.stdout = captured
            try:
                exit_code = main(["--config", str(config_path), "status"])
            finally:
                sys.stdout = old_stdout
        self.assertEqual(exit_code, 0)
        output = captured.getvalue()
        self.assertIn("wg0=", output)
        self.assertIn("tun0=", output)

    def test_install_service_dry_run_does_not_require_root(self):
        with patch("loki_killswitch.cli.os.geteuid", return_value=1000), patch(
            "loki_killswitch.systemd_service.subprocess.run"
        ) as mock_run:
            exit_code = main(["install-service", "--dry-run"])
        self.assertEqual(exit_code, 0)
        mock_run.assert_not_called()

    def test_install_service_without_root_and_without_dry_run_fails(self):
        with patch("loki_killswitch.cli.os.geteuid", return_value=1000):
            exit_code = main(["install-service"])
        self.assertEqual(exit_code, 1)

    def test_uninstall_service_dry_run_does_not_require_root(self):
        with patch("loki_killswitch.cli.os.geteuid", return_value=1000), patch(
            "loki_killswitch.systemd_service.subprocess.run"
        ) as mock_run:
            exit_code = main(["uninstall-service", "--dry-run"])
        self.assertEqual(exit_code, 0)
        mock_run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
