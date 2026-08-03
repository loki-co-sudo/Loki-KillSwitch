"""VPNインターフェースの死活監視。docs/ROADMAP.md Phase 1 T1-1。

現時点では「インターフェースの状態を1回読む」ところまでの最小実装。
継続的なポーリングループ・デバウンス処理はまだ実装していない(T1-1の残り)。
"""
from __future__ import annotations

from pathlib import Path


class InterfaceState:
    UP = "up"
    DOWN = "down"
    # インターフェース自体が存在しない(VPNクライアント未起動、ケーブル名の設定ミス等)。
    # "down"と区別するのは、原因切り分けのログを分かりやすくするため
    # (README/ROADMAPで要求されている挙動)。
    ABSENT = "absent"


def get_interface_state(iface: str, sys_class_net: Path = Path("/sys/class/net")) -> str:
    """指定インターフェースの状態を返す。

    `sys_class_net` はテスト用に差し替え可能にしている(実機の`/sys/class/net`には
    書き込めないため、一時ディレクトリで存在パターンを再現してテストする)。
    """
    operstate_path = sys_class_net / iface / "operstate"
    if not operstate_path.exists():
        return InterfaceState.ABSENT
    state = operstate_path.read_text().strip().lower()
    return InterfaceState.UP if state == "up" else InterfaceState.DOWN
