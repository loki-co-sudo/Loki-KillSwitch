"""VPN監視とファイアウォール制御を統合するデーモン本体。
docs/ROADMAP.md Phase 1 T1-3 / Phase 3 T3-2。
"""
from __future__ import annotations

import logging
import os
import signal
import threading
from pathlib import Path
from typing import Any, Optional

from .config import resolve_vpn_settings
from .event_export import build_event_exporter
from .firewall import FirewallController
from .notify import DesktopNotifier
from .vpn_monitor import (
    FailoverPolicy,
    InterfaceState,
    VpnMonitor,
    evaluate_connected,
    get_interfaces_state,
)


def _build_firewall(
    config: dict[str, Any], dry_run: bool, logger: Optional[logging.Logger]
) -> FirewallController:
    interfaces, _policy, _required = resolve_vpn_settings(config)
    vpn_cfg = config.get("vpn", {})
    kwargs: dict[str, Any] = {}
    if config.get("lockdown_backup_dir"):
        kwargs["backup_dir"] = Path(config["lockdown_backup_dir"])
    return FirewallController(
        interfaces=interfaces,
        allowed_exceptions=vpn_cfg.get("allowed_exceptions", []),
        logger=logger,
        dry_run=dry_run,
        **kwargs,
    )


class KillSwitchDaemon:
    """VpnMonitorとFirewallControllerを統合し、デーモンのライフサイクル
    (起動/停止/シグナル処理)を管理する。
    """

    def __init__(
        self,
        config: dict[str, Any],
        dry_run: bool = False,
        logger: Optional[logging.Logger] = None,
        sys_class_net: Path = Path("/sys/class/net"),
    ) -> None:
        self._config = config
        self._dry_run = dry_run
        self._logger = logger
        # VpnMonitorのコールバック(監視スレッド)とstop()(メインスレッド/シグナル経由)が
        # 同時にufw操作を行わないようにする(片方が武装処理中にもう片方が解除処理を
        # 割り込ませると、markerと実際のUFW状態が食い違う事故になるため)。
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        # このデーモンインスタンス自身が武装したかどうか(is_armed()はmarker
        # ファイルの存在だけを見るため、他インスタンスや手動disarmとの区別が
        # 付かない。stop()で誤って「自分が武装していないのに解除する」事故を
        # 防ぐためのフラグ)。
        self._armed_by_me = False
        self._stopped = False
        self._monitor_started = False

        self._firewall = _build_firewall(config, dry_run, logger)
        self._notifier = DesktopNotifier(
            enabled=config.get("notification", {}).get("enabled", True), logger=logger
        )
        # Phase 3 T3-2: 既定off。有効化された場合のみ、Loki Protectionと同じ
        # JSON Lines形式で武装/解除イベントを追加出力する(メインログ・
        # デスクトップ通知には影響しない完全に独立した経路)。
        self._event_exporter = build_event_exporter(config, logger)
        interfaces, policy, required_interface = resolve_vpn_settings(config)
        self._monitor = VpnMonitor(
            interfaces,
            on_change=self._on_vpn_change,
            stop_event=self._stop_event,
            sys_class_net=sys_class_net,
            poll_interval_sec=config.get("scan_interval_sec", 1),
            policy=policy,
            required_interface=required_interface,
        )

    def _on_vpn_change(self, connected: bool, raw_state: str) -> None:
        with self._lock:
            if self._stop_event.is_set():
                # stop()が既にロックダウンを解除した後に、監視スレッドで実行中
                # だったsample()のコールバックが遅れて発火するケース。ここで
                # 再武装すると、デーモンが停止済みなのに遮断だけが永久に残る事故になる。
                return
            if connected:
                self._log_info(f"VPN接続を確認しました(state={raw_state})。ロックダウンを解除します。")
                # is_armed()は自分がこのインスタンスで武装したかに関わらず、markerの
                # 存在(前回異常終了で残った古いmarker含む)を見る。「本当に何か
                # 解除された」場合にだけ通知することで、平常時の起動(元々未武装)で
                # 毎回「解除しました」と誤解を招く通知を出さないようにする。
                was_armed = self._firewall.is_armed()
                self._firewall.release_lockdown()
                self._armed_by_me = False
                if was_armed:
                    self._notifier.notify(
                        "Loki KillSwitch 解除",
                        "VPN接続を確認したため、通信の遮断を解除しました。",
                        urgency="normal",
                    )
                    self._export_event("lockdown_released", "low", raw_state)
            else:
                self._log_info(f"VPN切断を検知しました(state={raw_state})。ロックダウンを適用します。")
                self._firewall.apply_lockdown()
                # apply_lockdown()はUFW無効・Protectionのdefault-deny適用中・コマンド失敗の
                # ときに武装せず戻る。markerの有無で実際に武装できたかを確認し、素通しの
                # まま「遮断しました」と通知しない(dry-runはmarkerを書かないため成功扱い)。
                self._armed_by_me = self._dry_run or self._firewall.is_armed()
                if self._armed_by_me:
                    self._notifier.notify(
                        "⚠ Loki KillSwitch 作動",
                        "VPN切断を検知したため、VPN以外の通信を遮断しました。",
                        urgency="critical",
                    )
                    self._export_event("lockdown_applied", "critical", raw_state)
                else:
                    self._log_warning("VPN切断を検知しましたが、ロックダウンを適用できませんでした。")
                    self._notifier.notify(
                        "⚠ Loki KillSwitch 武装失敗",
                        "VPN切断を検知しましたが、ロックダウンを適用できませんでした。"
                        "通信が遮断されていない可能性があります。ログを確認してください。",
                        urgency="critical",
                    )
                    self._export_event("lockdown_failed", "critical", raw_state)

    def _export_event(self, event_type: str, severity: str, raw_state: str) -> None:
        if self._event_exporter is None:
            return
        try:
            self._event_exporter.export(
                event_type, severity, {"vpn_state": raw_state, "dry_run": self._dry_run}
            )
        except Exception as exc:
            # 連携出力の失敗でデーモンを落とさない(メインログ・通知は既に完了している)。
            self._log_warning(f"イベント連携出力に失敗しました: {exc}")

    def start(self, foreground: bool = True) -> None:
        self._write_pid_file()
        self._install_signal_handlers()
        self._monitor.start()
        self._monitor_started = True
        self._log_info(f"Loki KillSwitchを起動しました(dry_run={self._dry_run})。")

        if foreground:
            try:
                while not self._stop_event.is_set():
                    self._stop_event.wait(0.5)
            except KeyboardInterrupt:
                pass
            self.stop()

    def stop(self) -> None:
        if self._stopped:
            return
        self._stop_event.set()
        if self._monitor_started:
            self._monitor.join(timeout=10)
        with self._lock:
            # 自分がis_armed()を確認しただけで実際には武装していない(=他インスタンス
            # や手動disarmが作ったmarker)場合まで解除してしまわないよう、自分自身が
            # 武装した場合にだけ解除する。
            if self._armed_by_me:
                self._firewall.release_lockdown()
                self._armed_by_me = False
        self._stopped = True
        self._remove_pid_file()
        self._log_info("Loki KillSwitchを停止しました。")

    def _install_signal_handlers(self) -> None:
        signal.signal(signal.SIGTERM, self._on_signal)
        signal.signal(signal.SIGINT, self._on_signal)

    def _on_signal(self, signum: int, frame: Any) -> None:
        # シグナルハンドラは停止フラグを立てるだけにする。ufwコマンドを含む
        # 重い処理(release_lockdown)はここで実行せず、メインループ側のstop()に
        # 任せる(シグナルハンドラ内での再入・スレッド安全性の問題を避けるため)。
        self._log_info(f"シグナル {signum} を受信しました。停止処理を開始します。")
        self._stop_event.set()

    def _write_pid_file(self) -> None:
        pid_path = Path(self._config.get("pid_file", "/run/loki-killswitch.pid"))
        try:
            pid_path.parent.mkdir(parents=True, exist_ok=True)
            pid_path.write_text(str(os.getpid()), encoding="utf-8")
            # systemdユニットのUMask=0077下では既定0600(root専有)になり、
            # 非rootで動くGUIトレイのget_status()がPermissionError(OSErrorの
            # サブクラス)を握りつぶして「デーモンが動いていない」と誤判定し、
            # 常に危険状態(赤)を表示し続けてしまう。markerファイルと同じ理由で
            # 明示的に世界読み取り可能にする(pid番号自体は機密情報ではない)。
            os.chmod(pid_path, 0o644)
        except OSError as exc:
            self._log_warning(f"PIDファイルを書き込めません: {pid_path} ({exc})")

    def _remove_pid_file(self) -> None:
        pid_path = Path(self._config.get("pid_file", "/run/loki-killswitch.pid"))
        try:
            pid_path.unlink(missing_ok=True)
        except OSError:
            pass

    def _log_info(self, msg: str) -> None:
        if self._logger:
            self._logger.info(msg)

    def _log_warning(self, msg: str) -> None:
        if self._logger:
            self._logger.warning(msg)


def _is_daemon_running(pid_file: str) -> bool:
    """pid_fileに記録されたPIDのプロセスが実際に存在するかを確認する(root不要)。"""
    try:
        pid = int(Path(pid_file).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    return Path(f"/proc/{pid}").exists()


def get_status(config: dict[str, Any], sys_class_net: Path = Path("/sys/class/net")) -> dict[str, Any]:
    """root権限無しで読める範囲の状態を返す。

    markerファイル・pid_file・`/sys/class/net`の読み取りだけで完結し、ufwコマンドは
    一切呼ばない。GUIトレイアプリもこの関数と全く同じ情報源を使う
    (docs/HANDOFF.md参照。専用のIPCソケットや別ステータスファイルは作らない)。

    `armed`(markerの有無)と`vpn_connected`(現在のVPN状態)は独立している点に注意。
    例えば「武装されていないのにVPNも未接続」は、ユーザーが手動でdisarmした後や
    デーモン自体が動いていない状態でも起こりうる、本来最も危険な組み合わせ。
    呼び出し側(CLI/GUI)は`armed`と`vpn_connected`と`daemon_running`の3つを
    合わせて判断すること(READMEの「実装状況」に状態の一覧表がある)。

    Phase 3 T3-1(複数VPN対応)で`interfaces`(全インターフェースの生状態)を追加した。
    `iface`/`vpn_state`は後方互換のため維持し、代表インターフェース
    (`policy="required"`なら`required_interface`、それ以外は設定順の先頭)の
    値を入れる。`vpn_connected`は生の状態そのものではなく、フェイルオーバー
    ポリシーを適用した後の判定結果(`evaluate_connected`)である点に注意
    (`policy="any_up"`でバックアップが生きていれば、代表インターフェースが
    downでも`vpn_connected`はTrueになりうる)。
    """
    interfaces, policy, required_interface = resolve_vpn_settings(config)
    states = get_interfaces_state(interfaces, sys_class_net)
    connected = evaluate_connected(states, policy, required_interface)

    primary_iface = required_interface if policy == FailoverPolicy.REQUIRED else (
        interfaces[0] if interfaces else "wg0"
    )
    primary_state = states.get(primary_iface, InterfaceState.ABSENT)

    firewall = _build_firewall(config, dry_run=True, logger=None)
    return {
        "iface": primary_iface,
        "vpn_state": primary_state,
        "interfaces": states,
        "vpn_connected": connected,
        "armed": firewall.is_armed(),
        "daemon_running": _is_daemon_running(config.get("pid_file", "/run/loki-killswitch.pid")),
    }


def disarm(config: dict[str, Any], dry_run: bool = False, logger: Optional[logging.Logger] = None) -> bool:
    """遮断を強制解除する(`loki-killswitch disarm`)。"""
    firewall = _build_firewall(config, dry_run, logger)
    if not firewall.is_armed():
        if logger:
            logger.info("武装されていないため、disarmは不要です。")
        return True
    firewall.release_lockdown()
    return dry_run or not firewall.is_armed()


def restore_firewall(
    config: dict[str, Any], dry_run: bool = False, logger: Optional[logging.Logger] = None
) -> bool:
    """異常終了後の手動復旧(`loki-killswitch restore-firewall`)。

    markerが残っていればdisarmと同じ経路(正確なrule_specsで復元)を使う。
    markerが無い場合(デーモンがmarker書き込み前にクラッシュした等)は、
    現在の設定から推測したベストエフォートの復旧を行う
    (`FirewallController.force_release_without_marker`)。
    """
    firewall = _build_firewall(config, dry_run, logger)
    if firewall.is_armed():
        return disarm(config, dry_run=dry_run, logger=logger)
    _cmds, ok = firewall.force_release_without_marker()
    return dry_run or ok
