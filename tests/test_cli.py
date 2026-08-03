import unittest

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

    def test_unimplemented_subcommand_returns_nonzero(self):
        # Phase 1のタスクが実装されるまでは、黙って何もしないより明示的に
        # 失敗させる方が安全(README/cli.py参照)。
        exit_code = main(["status"])
        self.assertEqual(exit_code, 1)


if __name__ == "__main__":
    unittest.main()
