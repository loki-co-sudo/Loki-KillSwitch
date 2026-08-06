"""VPNインターフェースの死活監視。docs/ROADMAP.md Phase 1 T1-1。

`get_interface_state()` は1回だけ状態を読む最小関数。`VpnMonitor` はそれを
継続的にポーリングし、**非対称デバウンス**を適用したうえで接続状態の変化を
コールバックへ通知するスレッドである。

非対称にする理由(docs/ROADMAP.md 冒頭の「正直な前提」を参照):
- 切断(down_confirm_samples、既定1=即時)は素早く確定させる。ここを遅らせると
  「切れたのに気づかず素通し」という最悪の事故の窓を広げてしまう。
- 復旧(up_confirm_samples、既定3)は複数回連続でUPを確認してから確定させる。
  ここを即時にすると、VPNが不安定な瞬間に遮断→解除→遮断…を繰り返し
  (フラッピング)、UFWルールの増殖や「解除したと思ったらまだ切れていた」
  という事故につながる。
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable, Optional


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


class VpnMonitor(threading.Thread):
    """VPNインターフェースをポーリングし、確定した接続状態の変化を通知するスレッド。

    `on_change(connected, raw_state)` は、デバウンスによって接続状態が確定的に
    変化したときにだけ呼ばれる(内部の生サンプルすべてではない)。起動直後の
    最初のサンプルは、デバウンスを待たずに即座に確定させる(デーモン起動時点の
    実際の状態を、遅延なく`on_change`へ反映するため)。
    """

    def __init__(
        self,
        iface: str,
        on_change: Callable[[bool, str], None],
        stop_event: Optional[threading.Event] = None,
        sys_class_net: Path = Path("/sys/class/net"),
        poll_interval_sec: float = 1.0,
        down_confirm_samples: int = 1,
        up_confirm_samples: int = 3,
    ) -> None:
        super().__init__(name="VpnMonitor", daemon=True)
        self._iface = iface
        self._on_change = on_change
        self._stop_event = stop_event if stop_event is not None else threading.Event()
        self._sys_class_net = sys_class_net
        self._poll_interval_sec = poll_interval_sec
        self._down_confirm_samples = max(1, down_confirm_samples)
        self._up_confirm_samples = max(1, up_confirm_samples)

        self._connected: Optional[bool] = None
        self._consecutive_up = 0
        self._consecutive_down = 0

    def sample(self) -> tuple[str, Optional[bool]]:
        """1回サンプリングする。

        Returns:
            (生の状態, 確定した接続状態が変化していればその新しいbool。
            変化がなければNone)
        """
        raw = get_interface_state(self._iface, self._sys_class_net)
        is_up = raw == InterfaceState.UP

        if is_up:
            self._consecutive_up += 1
            self._consecutive_down = 0
        else:
            self._consecutive_down += 1
            self._consecutive_up = 0

        if self._connected is None:
            # 起動直後の初回判定は、デバウンスを待たずに即座に確定させる
            # (デーモン起動時にVPNが既に切れていれば、遅延なく遮断できるようにするため)。
            self._connected = is_up
            return raw, self._connected

        if self._connected and not is_up and self._consecutive_down >= self._down_confirm_samples:
            self._connected = False
            return raw, False

        if not self._connected and is_up and self._consecutive_up >= self._up_confirm_samples:
            self._connected = True
            return raw, True

        return raw, None

    def run(self) -> None:
        while not self._stop_event.is_set():
            raw, changed = self.sample()
            if changed is not None:
                self._on_change(changed, raw)
            self._stop_event.wait(self._poll_interval_sec)

    def stop(self) -> None:
        self._stop_event.set()
