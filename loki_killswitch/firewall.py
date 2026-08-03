"""UFW操作によるネットワーク遮断/解除。docs/ROADMAP.md Phase 1 T1-2。

**現時点では未実装(関数シグネチャと設計メモのみ)。** 実装時は以下を必ず守ること:
- Loki Protectionが適用するUFWルールと衝突しないよう、このツールが追加する
  ルールには必ず `RULE_COMMENT_TAG` を付与し、削除時もこのタグが付いたルールだけを
  対象にする(README「位置づけ」/ROADMAP Phase 0参照)。
- `dry_run=True` のときは実際に `ufw` コマンドを実行せず、実行予定のコマンド列を
  返す/ログに残すだけにする(Loki Protectionの`--dry-run`と同じ思想)。
- 適用前に現在のUFW状態をバックアップし、解除時に確実に原状復帰できるようにする。
"""
from __future__ import annotations

# Loki Protection側のルールと区別するための一意なコメントタグ。
# ufwルール追加時に `comment "<RULE_COMMENT_TAG>"` を付与し、削除時もこの文字列で
# フィルタする。
RULE_COMMENT_TAG = "loki-killswitch"


class FirewallError(RuntimeError):
    """UFW操作に失敗した場合に送出する。"""


def apply_lockdown(allowed_exceptions: list[str], dry_run: bool = False) -> list[str]:
    """ループバック・VPNインターフェース経由の通信・allowed_exceptions以外の
    outboundを遮断するUFWルールを適用する。

    Returns:
        実行した(dry_run時は実行予定の)ufwコマンド文字列のリスト。
    """
    raise NotImplementedError("T1-2で実装する")


def release_lockdown(dry_run: bool = False) -> list[str]:
    """apply_lockdownで追加したルール(RULE_COMMENT_TAGが付いたもの)だけを削除する。"""
    raise NotImplementedError("T1-2で実装する")
