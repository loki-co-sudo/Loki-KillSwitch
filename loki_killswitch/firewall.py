"""UFW操作によるネットワーク遮断/解除。docs/ROADMAP.md Phase 1 T1-2。

設計方針(詳細は docs/HANDOFF.md の「Phase 0」決定事項を参照):

- **許可(allow)ルールはタグ付けして自分の分だけ操作する。** loopback・VPN
  インターフェース・`allowed_exceptions` それぞれに `comment loki-killswitch`
  (`RULE_COMMENT_TAG`)を付与する。解除時は、適用時に使った正確なルール仕様
  (`rule_specs`)を marker ファイルに保存しておき、`ufw delete <同じ仕様>` で
  ピンポイントに削除する(番号ベースの削除は、他ツールが同時にルールを
  増減させると番号がずれて事故るため避ける)。
- **デフォルトのoutboundポリシー切り替えは、切り替え前の値を記録して
  そのまま復元する**(`ufw default <元の値> outgoing`)。ファイル全体の
  バックアップ/復元ではなく、この1点だけを記録することで、Loki Protection等
  他ツールが同じ期間に user.rules へ加えた変更を巻き戻して壊すリスクを避ける。
- **Loki Protectionが既にdefault-deny-egressを適用済み
  (`/etc/loki-protection/default-deny-backup/.applied.json` が存在する)場合は
  武装をスキップし、警告ログのみ出す。** 両ツールが同時にデフォルトポリシーを
  奪い合うと、どちらの原状復帰も信用できなくなるため。
- **markerファイルは世界読み取り可能(0644)にする。** GUIトレイアプリが
  root権限無しで武装状態を読めるようにするため。そのため機密情報は含めない。
- `dry_run=True` のときは実際に `ufw` コマンドを実行せず、実行予定のコマンド列を
  返す/ログに残すだけにする。ディスクへの書き込み(backup/marker)も行わない。
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Union

# Loki Protection側のルールと区別するための一意なコメントタグ。
RULE_COMMENT_TAG = "loki-killswitch"

# Loki Protectionがdefault-deny-egressを適用済みかどうかを示すmarker
# (~/projects/Loki-Protection-for-Kali-Linux/loki_protection/default_deny.py 参照)。
LOKI_PROTECTION_MARKER_PATH = Path("/etc/loki-protection/default-deny-backup/.applied.json")

DEFAULT_BACKUP_DIR = Path("/etc/loki-killswitch/lockdown-state")
_MARKER_FILENAME = "armed.json"
DEFAULT_MARKER_PATH = DEFAULT_BACKUP_DIR / _MARKER_FILENAME
_MARKER_MODE = 0o644  # GUIトレイ(非root)からの読み取りを許可するため。機密情報は含めない。


class FirewallError(RuntimeError):
    """UFW操作に失敗した場合に送出する。"""


class FirewallController:
    """VPN切断時のロックダウン(全outbound遮断)を適用/解除するコントローラー。"""

    def __init__(
        self,
        interfaces: Union[str, list[str]],
        allowed_exceptions: Optional[list[str]] = None,
        logger: Optional[logging.Logger] = None,
        dry_run: bool = False,
        backup_dir: Optional[Path] = None,
        ufw_path: Optional[str] = None,
        loki_protection_marker_path: Path = LOKI_PROTECTION_MARKER_PATH,
    ) -> None:
        # 単一文字列(従来通りの呼び出し方)も複数インターフェースのリストも受け付ける
        # (docs/ROADMAP.md Phase 3 T3-1、複数VPN/フェイルオーバー対応)。
        self._interfaces = [interfaces] if isinstance(interfaces, str) else list(interfaces)
        self._allowed_exceptions = list(allowed_exceptions or [])
        self._logger = logger
        self._dry_run = dry_run
        self._backup_dir = Path(backup_dir) if backup_dir is not None else DEFAULT_BACKUP_DIR
        self._ufw_path = ufw_path if ufw_path is not None else shutil.which("ufw")
        self._loki_protection_marker_path = Path(loki_protection_marker_path)

    # -- 公開状態確認 -------------------------------------------------

    def marker_path(self) -> Path:
        return self._backup_dir / _MARKER_FILENAME

    def is_armed(self) -> bool:
        return self.marker_path().exists()

    def is_active(self) -> bool:
        """UFWが有効化(enable)されているかを確認する(読み取り専用、dry_runでも実行する)。

        UFW未インストール・状態取得失敗の場合は安全側でFalseを返す。
        """
        if self._ufw_path is None:
            return False
        try:
            result = subprocess.run(
                self._build_cmd(["status"]), check=False, timeout=10, capture_output=True, text=True
            )
        except (subprocess.TimeoutExpired, OSError):
            return False
        if result.returncode != 0:
            return False
        return result.stdout.strip().lower().startswith("status: active")

    # -- 武装/解除 ----------------------------------------------------

    def apply_lockdown(self) -> list[str]:
        """ループバック・VPNインターフェース経由の通信・allowed_exceptions以外の
        outboundを遮断するUFWルールを適用する。

        Returns:
            実行した(dry_run時は実行予定の)ufwコマンド文字列のリスト。
        """
        if self.is_armed():
            self._log_info("既に武装済みのため、再適用しません。")
            return []

        if self._loki_protection_marker_path.exists():
            self._log_warning(
                "Loki Protectionのdefault-deny-egressが既に適用されているため、"
                "Loki KillSwitchの武装をスキップしました"
                f"({self._loki_protection_marker_path} が存在します)。"
                "両ツールが同時にデフォルトoutboundポリシーを奪い合うと原状復帰できなくなるため。"
            )
            return []

        if not self._dry_run and not self.is_active():
            self._log_warning(
                "UFWが有効化されていないため武装しませんでした"
                "(適用しても実際には何も強制されないため)。先に `sudo ufw enable` を実行してください。"
            )
            return []

        rule_specs = self._build_allow_rule_specs()
        original_policy = self._get_default_outgoing_policy()
        if not self._dry_run and original_policy is None:
            self._log_warning("UFWのデフォルトoutboundポリシーを取得できなかったため武装を中止しました。")
            return []

        cmds: list[str] = []
        ok = True
        for spec in rule_specs:
            ok = self._run(spec) and ok
            cmds.append(self._format_cmd(spec))
        deny_spec = ["default", "deny", "outgoing"]
        ok = self._run(deny_spec) and ok
        cmds.append(self._format_cmd(deny_spec))

        if self._dry_run:
            self._log_info("[dry-run] 武装予定のコマンド:\n" + "\n".join(cmds))
            return cmds

        if not ok:
            self._log_warning("武装コマンドの一部が失敗したため、ロールバックします。")
            self._rollback_partial(rule_specs, original_policy)
            return cmds

        self._write_marker(rule_specs, original_policy)
        self._log_info(f"武装しました(VPNインターフェース={self._interfaces!r}, 許可例外={self._allowed_exceptions})。")
        return cmds

    def release_lockdown(self) -> list[str]:
        """apply_lockdownで適用したルール・デフォルトポリシーを元に戻す。"""
        if not self.is_armed():
            self._log_info("武装されていないため、解除処理は不要です。")
            return []

        marker = self._read_marker()
        cmds: list[str] = []
        ok = True

        for spec in marker.get("rule_specs", []):
            delete_spec = ["delete", *spec]
            ok = self._run(delete_spec) and ok
            cmds.append(self._format_cmd(delete_spec))

        original_policy = marker.get("original_output_policy")
        if original_policy:
            restore_spec = ["default", original_policy, "outgoing"]
            ok = self._run(restore_spec) and ok
            cmds.append(self._format_cmd(restore_spec))

        if self._dry_run:
            self._log_info("[dry-run] 解除予定のコマンド:\n" + "\n".join(cmds))
            return cmds

        if not ok:
            self._log_warning(
                "解除コマンドの一部が失敗しました。`loki-killswitch restore-firewall` で再試行してください。"
            )
            return cmds

        self._remove_marker()
        self._log_info("解除しました。")
        return cmds

    def force_release_without_marker(self) -> tuple[list[str], bool]:
        """markerが無い状態からのベストエフォート解除(`restore-firewall`専用)。

        デーモンがmarker書き込み前にクラッシュした場合、タグ付きルールと
        デフォルトポリシーの変更だけが残り、`release_lockdown`はmarkerが無いため
        何もしない。

        以前は現在のconfigから`_build_allow_rule_specs()`で逆算したルール仕様を
        削除していたが、これは「武装した時点のconfig」と「復旧を実行する時点の
        config」が同じであることが前提になっており、その間にconfig(例:
        `vpn.interfaces`)を編集すると、実際にufwへ入っているのに削除対象から
        漏れるタグ付きルールが発生しうる(advisor指摘、2026-08-07)。そのため
        現在は`_delete_by_tag()`で実際の`ufw status numbered`出力を数え上げ、
        `RULE_COMMENT_TAG`が付いたルールをそのまま(configの内容に関係なく)
        削除する。デフォルトoutboundポリシーは元の値がmarker無しでは分からない
        ため、UFWの標準既定値`allow`へフォールバックする(ログに明示する)。
        """
        self._log_warning(
            "markerファイルが無いため、現在ufwに入っているタグ付き"
            f"({RULE_COMMENT_TAG})ルールを直接削除するベストエフォート復旧を"
            "行います(デフォルトoutboundポリシーは元の値が不明なため "
            "'allow' へ戻します)。"
        )
        cmds, ok = self._delete_by_tag()
        if not cmds:
            # タグ付きルールが1つも無い=復旧すべき武装痕跡が無い状態
            # (advisor指摘、2026-08-07: 武装されていない健全な状態で
            # restore-firewallを念のため実行しただけのケースを含む)。
            # ここでデフォルトポリシーを'allow'へ変更すると、Loki Protectionの
            # default-deny-egressやユーザー自身が設定したポリシーを不必要に
            # 緩めてしまうため、ポリシー変更は行わない。
            self._log_info(
                f"タグ({RULE_COMMENT_TAG})付きルールが見つからなかったため、"
                "デフォルトoutboundポリシーは変更しません。"
            )
            return cmds, ok
        restore_spec = ["default", "allow", "outgoing"]
        ok = self._run(restore_spec) and ok
        cmds.append(self._format_cmd(restore_spec))
        return cmds, ok

    def _delete_by_tag(self) -> tuple[list[str], bool]:
        """`ufw status numbered`を読み取り、`RULE_COMMENT_TAG`が付いた行を
        番号ベースで削除する(marker不在時の`force_release_without_marker`専用)。

        configから逆算した仕様と実際のルールがズレていても確実に削除できるよう、
        「今ufwに実在するタグ付きルール」だけを対象にする。番号は削除するたびに
        後続のルールがズレるため、必ず大きい番号から順に処理する。

        `status numbered`の問い合わせ自体は読み取り専用のため、`is_active()`と
        同様に`dry_run`でも実行する(そうしないとプレビューが実態と無関係な
        config逆算値になってしまうため)。実際に消えるのは`self._run()`が
        `dry_run=True`のとき内部でスキップする`delete`コマンドのみで、
        このメソッド自体が状態を変更することは無い。
        """
        try:
            result = subprocess.run(
                self._build_cmd(["status", "numbered"]),
                check=False,
                timeout=10,
                capture_output=True,
                text=True,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            self._log_warning(f"ufw status numbered の実行に失敗しました: {exc}")
            return [], False
        if result.returncode != 0:
            self._log_warning(
                "ufw status numbered の取得に失敗したため、タグ付きルールの削除をスキップしました。"
            )
            return [], False

        numbers: list[int] = []
        for line in result.stdout.splitlines():
            if RULE_COMMENT_TAG not in line:
                continue
            match = re.match(r"\[\s*(\d+)\]", line)
            if match:
                numbers.append(int(match.group(1)))

        cmds: list[str] = []
        ok = True
        for number in sorted(numbers, reverse=True):
            delete_spec = ["--force", "delete", str(number)]
            ok = self._run(delete_spec) and ok
            cmds.append(self._format_cmd(delete_spec))
        return cmds, ok

    # -- ルール構築 -----------------------------------------------------

    def _build_allow_rule_specs(self) -> list[list[str]]:
        specs: list[list[str]] = [["allow", "out", "on", "lo", "comment", RULE_COMMENT_TAG]]
        # 設定した全てのVPNインターフェースを許可する(policy="required"時に
        # requiredでないインターフェースが生きていても、それは依然として暗号化
        # されたVPNトンネルであり、遮断すべき「生の回線」ではないため。
        # docs/HANDOFF.md T3-1参照)。
        for iface in self._interfaces:
            specs.append(["allow", "out", "on", iface, "comment", RULE_COMMENT_TAG])
        for entry in self._allowed_exceptions:
            specs.extend(self._parse_exception(entry))
        return specs

    def _parse_exception(self, entry: str) -> list[list[str]]:
        entry = entry.strip()
        if not entry:
            return []

        host = entry
        port_proto = None
        if entry.startswith("["):
            end = entry.find("]")
            if end == -1:
                self._log_warning(f"allowed_exceptions の指定が不正なため無視します: {entry!r}")
                return []
            host = entry[1:end]
            rest = entry[end + 1 :]
            if rest.startswith(":"):
                port_proto = rest[1:]
        elif entry.count(":") == 1:
            host, _, port_proto = entry.partition(":")
        # entry.count(":") >= 2 はブラケット無しのIPv6アドレスとみなし、そのまま扱う。

        try:
            validated_host = str(ipaddress.ip_network(host, strict=False))
        except ValueError:
            self._log_warning(f"allowed_exceptions に不正なIP/CIDRエントリがあるため無視します: {entry!r}")
            return []

        base = ["allow", "out", "to", validated_host]
        if not port_proto:
            return [base + ["comment", RULE_COMMENT_TAG]]

        if "/" in port_proto:
            port_str, proto = port_proto.split("/", 1)
        else:
            port_str, proto = port_proto, None

        if not port_str.isdigit() or not (0 < int(port_str) < 65536):
            self._log_warning(f"allowed_exceptions のポート指定が不正なため無視します: {entry!r}")
            return [base + ["comment", RULE_COMMENT_TAG]]

        protos = [proto] if proto else ["tcp", "udp"]
        return [
            base + ["port", port_str, "proto", p, "comment", RULE_COMMENT_TAG]
            for p in protos
        ]

    # -- ufw status のパース ---------------------------------------------

    def _get_default_outgoing_policy(self) -> Optional[str]:
        if self._dry_run:
            # dry-runでは実際のufwコマンドを一切実行しない(プレビュー目的のため
            # 仮の値を返す。実運用の適用/復元では使われない)。
            return "allow"
        try:
            result = subprocess.run(
                self._build_cmd(["status", "verbose"]), check=False, timeout=10, capture_output=True, text=True
            )
        except (subprocess.TimeoutExpired, OSError):
            return None
        if result.returncode != 0:
            return None
        match = re.search(r"(\w+)\s*\(outgoing\)", result.stdout)
        return match.group(1).lower() if match else None

    # -- ロールバック/マーカー -------------------------------------------

    def _rollback_partial(self, rule_specs: list[list[str]], original_policy: Optional[str]) -> None:
        for spec in rule_specs:
            self._run(["delete", *spec])
        if original_policy:
            self._run(["default", original_policy, "outgoing"])

    def _write_marker(self, rule_specs: list[list[str]], original_policy: str) -> None:
        try:
            self._backup_dir.mkdir(parents=True, exist_ok=True)
            # T2-2でsystemdユニットにUMaskの制限(例: UMask=0077)を追加すると、
            # mkdir自体が0700相当になりGUIトレイ(非root)がディレクトリへ
            # たどり着けなくなる。marker本体だけでなくディレクトリのパーミッションも
            # 明示的に緩める。
            os.chmod(self._backup_dir, 0o755)
            data = {
                "applied_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
                "interfaces": self._interfaces,
                "allowed_exceptions": self._allowed_exceptions,
                "rule_specs": rule_specs,
                "original_output_policy": original_policy,
            }
            self.marker_path().write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.chmod(self.marker_path(), _MARKER_MODE)
        except OSError as exc:
            self._log_warning(f"武装状態のmarkerファイル書き込みに失敗しました: {exc}")

    def _read_marker(self) -> dict[str, Any]:
        try:
            return json.loads(self.marker_path().read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            self._log_warning(f"markerファイルの読み込みに失敗しました: {exc}")
            return {}

    def _remove_marker(self) -> None:
        try:
            self.marker_path().unlink(missing_ok=True)
        except OSError as exc:
            self._log_warning(f"markerファイルの削除に失敗しました: {exc}")

    # -- コマンド実行 -----------------------------------------------------

    def _build_cmd(self, args: list[str]) -> list[str]:
        if self._ufw_path is None and not self._dry_run:
            raise FirewallError("ufw コマンドが見つかりません。インストールされているか確認してください。")
        base = [self._ufw_path or "ufw", *args]
        if os.geteuid() != 0:
            return ["sudo", *base]
        return base

    def _format_cmd(self, args: list[str]) -> str:
        return " ".join(self._build_cmd(args))

    def _run(self, args: list[str]) -> bool:
        cmd = self._build_cmd(args)
        if self._dry_run:
            self._log_info(f"[dry-run] コマンドを実行せずスキップ: {' '.join(cmd)}")
            return True
        try:
            result = subprocess.run(cmd, check=False, timeout=10, capture_output=True, text=True)
        except (subprocess.TimeoutExpired, OSError) as exc:
            self._log_warning(f"ufw コマンドの実行中にエラー: {exc}")
            return False
        if result.returncode != 0:
            self._log_warning(f"ufw コマンドが失敗しました: {' '.join(cmd)} -> {result.stderr.strip()}")
            return False
        return True

    def _log_info(self, msg: str) -> None:
        if self._logger:
            self._logger.info(msg)

    def _log_warning(self, msg: str) -> None:
        if self._logger:
            self._logger.warning(msg)
