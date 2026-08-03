"""Loki KillSwitch CLI エントリポイント。

現時点ではコマンドライン引数の骨格のみ。各サブコマンドの実処理は
docs/ROADMAP.md の該当タスク(T1-2, T1-3, T2-1)で実装する。
"""
from __future__ import annotations

import argparse
import sys

from . import __version__
from .config import DEFAULT_CONFIG_PATH


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="loki-killswitch", description="Loki KillSwitch")
    parser.add_argument("--version", action="version", version=f"loki-killswitch {__version__}")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH, help="設定ファイルのパス")

    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="デーモンをフォアグラウンドで起動する(未実装)")
    p_run.add_argument("--dry-run", action="store_true", help="UFWコマンドを実行せずログのみ出力する")

    sub.add_parser("init-config", help="デフォルト設定ファイルを作成する(未実装、T2-1)")
    sub.add_parser("status", help="現在のVPN状態/キルスイッチ状態を表示する(未実装、T1-3)")
    sub.add_parser("disarm", help="遮断を強制解除する(未実装、T1-3)")
    sub.add_parser("restore-firewall", help="異常終了後の手動復旧(未実装、T1-3)")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    # docs/ROADMAP.md Phase 1 の各タスクが完了するまでは、意図的に「未実装」を明示して
    # 終了する(黙って何もしない・誤動作するよりは、ここで止まる方が安全なため)。
    print(f"[未実装] '{args.command}' はまだ実装されていません。docs/ROADMAP.md を参照してください。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
