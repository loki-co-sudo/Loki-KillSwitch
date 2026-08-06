"""設定ファイルの読み込み。docs/ROADMAP.md Phase 2 T2-1(現時点ではロードのみの最小実装)。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATH = "/etc/loki-killswitch/config.json"

DEFAULT_CONFIG: dict[str, Any] = {
    "scan_interval_sec": 1,
    "log_path": "/var/log/loki-killswitch.log",
    "pid_file": "/run/loki-killswitch.pid",
    "vpn": {
        "interface": "wg0",
        "allowed_exceptions": [],
    },
    "notification": {
        "enabled": True,
    },
}


def load_config(path: str | Path = DEFAULT_CONFIG_PATH) -> dict:
    """設定ファイルを読み込む。存在しない場合は既定値を返す
    (`init-config`未実行でも`--dry-run`確認程度はできるようにするため)。
    """
    p = Path(path)
    if not p.exists():
        return dict(DEFAULT_CONFIG)
    with p.open(encoding="utf-8") as f:
        return json.load(f)
