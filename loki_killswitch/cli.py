"""Loki KillSwitch CLI エントリポイント。"""
from __future__ import annotations

import argparse
import os
import sys

from . import __version__
from .config import DEFAULT_CONFIG_PATH, init_config, load_config
from .daemon import KillSwitchDaemon, disarm, get_status, restore_firewall
from .logging_utils import setup_logger
from .systemd_service import install_service, uninstall_service


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="loki-killswitch", description="Loki KillSwitch")
    parser.add_argument("--version", action="version", version=f"loki-killswitch {__version__}")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH, help="設定ファイルのパス")

    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="デーモンをフォアグラウンドで起動する")
    p_run.add_argument("--dry-run", action="store_true", help="UFWコマンドを実行せずログのみ出力する")

    p_init_config = sub.add_parser("init-config", help="デフォルト設定ファイルを作成する")
    p_init_config.add_argument(
        "--force", action="store_true", help="既存の設定ファイルがあっても上書きする"
    )
    sub.add_parser("status", help="現在のVPN状態/キルスイッチ状態を表示する")

    p_disarm = sub.add_parser("disarm", help="遮断を強制解除する")
    p_disarm.add_argument("--dry-run", action="store_true", help="UFWコマンドを実行せずログのみ出力する")

    p_restore = sub.add_parser("restore-firewall", help="異常終了後の手動復旧")
    p_restore.add_argument("--dry-run", action="store_true", help="UFWコマンドを実行せずログのみ出力する")

    p_install_service = sub.add_parser("install-service", help="systemdサービスとして登録する(要root)")
    p_install_service.add_argument(
        "--dry-run", action="store_true", help="実際にはファイル配置・systemctlを実行せず操作予定のみ表示する"
    )

    p_uninstall_service = sub.add_parser("uninstall-service", help="systemdサービス登録を解除する(要root)")
    p_uninstall_service.add_argument(
        "--dry-run", action="store_true", help="実際にはファイル削除・systemctlを実行せず操作予定のみ表示する"
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    config = load_config(args.config)

    if args.command == "init-config":
        target, created = init_config(args.config, force=args.force)
        if created:
            print(f"設定ファイルを作成しました: {target}")
        else:
            print(f"既存の設定ファイルを保持します: {target}")
        return 0

    if args.command == "run":
        logger = setup_logger(config.get("log_path", "/var/log/loki-killswitch.log"))
        daemon = KillSwitchDaemon(config, dry_run=args.dry_run, logger=logger)
        daemon.start(foreground=True)
        return 0

    if args.command == "status":
        info = get_status(config)
        armed_label = "武装中(VPN以外の通信を遮断中)" if info["armed"] else "解除済み"
        connected_label = "接続中" if info["vpn_connected"] else "未接続"
        daemon_label = "実行中" if info["daemon_running"] else "停止中"
        interfaces = info.get("interfaces", {})
        if len(interfaces) > 1:
            details = ", ".join(f"{name}={state}" for name, state in sorted(interfaces.items()))
            print(f"VPNインターフェース(複数): {details} -> 総合判定: {connected_label}")
        else:
            print(f"VPNインターフェース: {info['iface']} (状態: {info['vpn_state']}, {connected_label})")
        print(f"キルスイッチ: {armed_label}")
        print(f"監視デーモン: {daemon_label}")
        if not info["vpn_connected"] and not info["armed"]:
            print(
                "警告: VPNが未接続なのに通信も遮断されていません"
                "(監視デーモンが動いていないか、手動でdisarmされた可能性があります)。",
                file=sys.stderr,
            )
        return 0

    if args.command == "disarm":
        logger = setup_logger(config.get("log_path", "/var/log/loki-killswitch.log"))
        ok = disarm(config, dry_run=args.dry_run, logger=logger)
        return 0 if ok else 1

    if args.command == "restore-firewall":
        logger = setup_logger(config.get("log_path", "/var/log/loki-killswitch.log"))
        ok = restore_firewall(config, dry_run=args.dry_run, logger=logger)
        return 0 if ok else 1

    if args.command == "install-service":
        if not args.dry_run and os.geteuid() != 0:
            print("root権限で実行してください(例: sudo loki-killswitch install-service)", file=sys.stderr)
            return 1
        actions = install_service(dry_run=args.dry_run)
        prefix = "[dry-run] " if args.dry_run else ""
        for action in actions:
            print(f"{prefix}{action}")
        return 0

    if args.command == "uninstall-service":
        if not args.dry_run and os.geteuid() != 0:
            print("root権限で実行してください(例: sudo loki-killswitch uninstall-service)", file=sys.stderr)
            return 1
        actions = uninstall_service(dry_run=args.dry_run)
        prefix = "[dry-run] " if args.dry_run else ""
        for action in actions:
            print(f"{prefix}{action}")
        return 0

    # argparseのsubparsersが上記の全コマンドに限定しているため、ここには到達しない。
    raise AssertionError(f"未知のサブコマンド: {args.command!r}")


if __name__ == "__main__":
    raise SystemExit(main())
