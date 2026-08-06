"""デスクトップ通知(notify-send)。docs/ROADMAP.md Phase 2 T2-3。

Loki Protectionの`alerting.py`が確立した通知経路
(`loginctl`でアクティブなグラフィカルセッションを見つけ、`runuser`経由で
`notify-send`を実行する)を、Loki KillSwitch用に最小構成で移植する。

sudoではなくrunuserを使う理由: sudoはsetuidビット経由での権限取得に依存しており、
systemdユニットの`NoNewPrivileges=true`下ではsetuidが無効化されるため
「unable to open /etc/sudoers」等で失敗し、通知が静かに送信されなくなる。
runuserはsetuidではなく、呼び出し元が既に持つroot権限(CAP_SETUID/CAP_SETGID)
だけで動作するため影響を受けない(`systemd/loki-killswitch.service`の
AmbientCapabilities参照)。
"""
from __future__ import annotations

import logging
import subprocess
from typing import Optional

_URGENCY_ICON = {
    "low": "dialog-information",
    "normal": "dialog-warning",
    "critical": "dialog-error",
}


class DesktopNotifier:
    """デスクトップ通知を送るだけの薄いラッパー。失敗してもデーモンを落とさない。"""

    def __init__(self, enabled: bool = True, logger: Optional[logging.Logger] = None) -> None:
        self._enabled = enabled
        self._logger = logger
        self._graphical_target: Optional[tuple[int, str, str]] = None
        self._graphical_target_resolved = False

    def notify(self, title: str, message: str, urgency: str = "normal") -> None:
        if not self._enabled:
            return
        try:
            self._send(title, message, urgency)
        except Exception as exc:
            # 通知の失敗はデーモンの停止理由にしない
            if self._logger:
                self._logger.warning(f"デスクトップ通知の送信中に予期しないエラーが発生しました: {exc}")

    def _send(self, title: str, message: str, urgency: str) -> None:
        icon = _URGENCY_ICON.get(urgency, "dialog-warning")
        base_cmd = ["notify-send", "-u", urgency, "-i", icon, "-a", "Loki KillSwitch", title, message]
        target = self._resolve_graphical_session()

        if target is None:
            # グラフィカルセッションが見つからない場合(ヘッドレス等)は現在のユーザーで直接試みる
            subprocess.run(base_cmd, check=False, timeout=5, capture_output=True)
            return

        uid, user, display = target
        cmd = [
            "runuser", "-u", user, "--", "env", f"DISPLAY={display}",
            f"DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{uid}/bus", *base_cmd,
        ]
        result = subprocess.run(cmd, check=False, timeout=5, capture_output=True)
        if result.returncode != 0 and self._logger:
            stderr = result.stderr.decode(errors="replace").strip() if result.stderr else ""
            self._logger.warning(
                f"デスクトップ通知コマンドが失敗しました (returncode={result.returncode}): {stderr}"
            )

    def _resolve_graphical_session(self) -> Optional[tuple[int, str, str]]:
        """root デーモンから、ログイン中のデスクトップユーザーのセッション情報を推定する。

        見つからない/失敗した場合はNone(結果はプロセス寿命中キャッシュする)。
        """
        if self._graphical_target_resolved:
            return self._graphical_target

        self._graphical_target_resolved = True
        try:
            result = subprocess.run(
                ["loginctl", "list-sessions", "--no-legend"],
                check=False, timeout=5, capture_output=True, text=True,
            )
            for line in result.stdout.splitlines():
                parts = line.split()
                if len(parts) < 3:
                    continue
                session_id, user = parts[0], parts[2]

                show = subprocess.run(
                    ["loginctl", "show-session", session_id, "-p", "Type", "-p", "Active", "-p", "Display"],
                    check=False, timeout=5, capture_output=True, text=True,
                )
                props = dict(line.split("=", 1) for line in show.stdout.splitlines() if "=" in line)
                if props.get("Active") != "yes":
                    continue
                if props.get("Type", "") not in ("x11", "wayland"):
                    continue

                uid_result = subprocess.run(
                    ["id", "-u", user], check=False, timeout=5, capture_output=True, text=True
                )
                if uid_result.returncode != 0:
                    continue
                uid = int(uid_result.stdout.strip())
                display = props.get("Display") or ":0"
                self._graphical_target = (uid, user, display)
                return self._graphical_target
        except Exception:
            pass

        self._graphical_target = None
        return None
