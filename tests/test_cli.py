import json
import tempfile
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
