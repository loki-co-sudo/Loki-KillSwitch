"""VPNインターフェースの死活監視。docs/ROADMAP.md Phase 1 T1-1 / Phase 3 T3-1。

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

Phase 3 T3-1で複数インターフェース対応を追加した。`VpnMonitor`は単一の文字列
(従来通り)、または複数インターフェースのリストのどちらも受け付ける。
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable, Optional, Union


class InterfaceState:
    UP = "up"
    DOWN = "down"
    # インターフェース自体が存在しない(VPNクライアント未起動、ケーブル名の設定ミス等)。
    # "down"と区別するのは、原因切り分けのログを分かりやすくするため
    # (README/ROADMAPで要求されている挙動)。
    ABSENT = "absent"


class FailoverPolicy:
    # 設定した各インターフェースのうち、いずれか1つでもUPなら接続とみなす
    # (フェイルオーバー: メインVPNが落ちてもバックアップVPNが生きていれば遮断しない)。
    ANY_UP = "any_up"
    # `required_interface`で指定した1つのインターフェースがUPであることを必須とする
    # (他のインターフェースの状態は接続判定に使わない)。
    REQUIRED = "required"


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


def get_interfaces_state(
    interfaces: list[str], sys_class_net: Path = Path("/sys/class/net")
) -> dict[str, str]:
    """複数インターフェースの状態をまとめて読む。"""
    return {iface: get_interface_state(iface, sys_class_net) for iface in interfaces}


def evaluate_connected(
    states: dict[str, str],
    policy: str = FailoverPolicy.ANY_UP,
    required_interface: Optional[str] = None,
) -> bool:
    """複数インターフェースの生状態から、単一の「VPNに接続しているか」を判定する。"""
    if policy == FailoverPolicy.REQUIRED:
        if not required_interface:
            raise ValueError("policy='required'にはrequired_interfaceの指定が必須です。")
        return states.get(required_interface) == InterfaceState.UP
    return any(state == InterfaceState.UP for state in states.values())


def format_states(states: dict[str, str]) -> str:
    """状態dictをログ/コールバック用の文字列へ整形する。

    単一インターフェースの場合は従来通り生の状態文字列だけを返す(既存の
    ログ・テストとの後方互換のため)。複数インターフェースの場合は
    `"wg0=up,tun0=absent"`のように整形する。
    """
    if len(states) == 1:
        return next(iter(states.values()))
    return ",".join(f"{iface}={state}" for iface, state in sorted(states.items()))


class VpnMonitor(threading.Thread):
    """VPNインターフェース(群)をポーリングし、確定した接続状態の変化を通知するスレッド。

    `on_change(connected, raw_state)` は、デバウンスによって接続状態が確定的に
    変化したときにだけ呼ばれる(内部の生サンプルすべてではない)。起動直後の
    最初のサンプルは、デバウンスを待たずに即座に確定させる(デーモン起動時点の
    実際の状態を、遅延なく`on_change`へ反映するため)。
    """

    def __init__(
        self,
        interfaces: Union[str, list[str]],
        on_change: Callable[[bool, str], None],
        stop_event: Optional[threading.Event] = None,
        sys_class_net: Path = Path("/sys/class/net"),
        poll_interval_sec: float = 1.0,
        down_confirm_samples: int = 1,
        up_confirm_samples: int = 3,
        policy: str = FailoverPolicy.ANY_UP,
        required_interface: Optional[str] = None,
    ) -> None:
        super().__init__(name="VpnMonitor", daemon=True)
        # 単一文字列(従来通りの呼び出し方)も複数インターフェースのリストも受け付ける。
        self._interfaces = [interfaces] if isinstance(interfaces, str) else list(interfaces)
        if policy == FailoverPolicy.REQUIRED and not required_interface:
            raise ValueError("policy='required'にはrequired_interfaceの指定が必須です。")
        self._policy = policy
        self._required_interface = required_interface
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
            (生の状態を整形した文字列, 確定した接続状態が変化していればその新しいbool。
            変化がなければNone)
        """
        states = get_interfaces_state(self._interfaces, self._sys_class_net)
        is_up = evaluate_connected(states, self._policy, self._required_interface)
        raw = format_states(states)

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
