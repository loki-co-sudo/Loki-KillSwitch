"""docs/ROADMAP.md Phase 3 T3-2: 外部ツール(Loki Watchtower等)向けのオプトイン・
イベント出力アダプタ。

Loki Protectionの`event_export.py`(T4-2)と同じJSON Lines形式で武装/解除
イベントを出力する。Loki ProtectionとLoki KillSwitchは別プロセス・別リポジトリの
独立ツールであり、**取り込み側(Loki Watchtower)の実装はこのツールの範囲外**
(Loki Watchtowerの`loki_watchtower/sources.py`は`source`名ごとに専用のパーサーを
持つ固定辞書(`_PARSERS`)で読み込み先を管理しており、"loki-killswitch"という
新しいsourceをそちら側にも追加する必要がある。Loki Protection自身のT4-2も
同じ理由でここまでしか実装しておらず、本モジュールはその方針を踏襲する)。

既定では無効(`config.event_export.enabled: false`)。有効化しても、メインの
ログ・デスクトップ通知(`notify.py`)には一切影響しない(完全に独立した追加出力)。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

_SEVERITY_RANK = {"info": 0, "low": 1, "warning": 2, "critical": 3}
_DEFAULT_MIN_SEVERITY = "critical"
DEFAULT_OUTPUT_PATH = "/var/log/loki-killswitch-events.jsonl"


class EventExporter:
    """min_severity以上のイベントのみを、メインログとは別のJSON Linesファイルへ追記する。"""

    def __init__(
        self,
        output_path: str | Path = DEFAULT_OUTPUT_PATH,
        min_severity: str = _DEFAULT_MIN_SEVERITY,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self._output_path = Path(output_path)
        self._min_rank = _SEVERITY_RANK.get(min_severity, _SEVERITY_RANK[_DEFAULT_MIN_SEVERITY])
        self._logger = logger

    def export(self, event_type: str, severity: str, details: dict[str, Any]) -> None:
        if _SEVERITY_RANK.get(severity, 0) < self._min_rank:
            return
        record = {
            "timestamp": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "event_type": event_type,
            "severity": severity,
            "details": details,
        }
        try:
            self._output_path.parent.mkdir(parents=True, exist_ok=True)
            with self._output_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError as exc:
            if self._logger:
                self._logger.warning(f"イベント連携ファイル({self._output_path})への書き込みに失敗しました: {exc}")


def build_event_exporter(
    config: dict[str, Any], logger: Optional[logging.Logger] = None
) -> Optional[EventExporter]:
    """config.event_exportからEventExporterを構築する(既定off、opt-in)。"""
    export_cfg = config.get("event_export", {})
    if not export_cfg.get("enabled", False):
        return None
    return EventExporter(
        output_path=export_cfg.get("output_path", DEFAULT_OUTPUT_PATH),
        min_severity=export_cfg.get("min_severity", _DEFAULT_MIN_SEVERITY),
        logger=logger,
    )
