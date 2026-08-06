"""設定ファイルの読み込みと生成。docs/ROADMAP.md Phase 2 T2-1。"""
from __future__ import annotations

import json
import shutil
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

# scripts/install.sh がeditable install(`pip install -e`)する前提のため、
# パッケージのソースツリーから見て2階層上(リポジトリルート)にconfig/があることを
# 前提にできる。見つからない場合(通常installなど)はDEFAULT_CONFIGへフォールバックする。
_EXAMPLE_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "config.example.json"


def load_config(path: str | Path = DEFAULT_CONFIG_PATH) -> dict:
    """設定ファイルを読み込む。存在しない場合は既定値を返す
    (`init-config`未実行でも`--dry-run`確認程度はできるようにするため)。
    """
    p = Path(path)
    if not p.exists():
        return dict(DEFAULT_CONFIG)
    with p.open(encoding="utf-8") as f:
        return json.load(f)


def init_config(path: str | Path = DEFAULT_CONFIG_PATH, force: bool = False) -> tuple[Path, bool]:
    """設定ファイルを作成する(`loki-killswitch init-config`)。

    `config/config.example.json`(コメント付きの手書きテンプレート)を優先してコピーし、
    見つからない場合(editable installでない環境等)はDEFAULT_CONFIGをJSONとして書き出す。

    Returns:
        (作成/確認したパス, 新規作成したかどうか)。既に存在し`force=False`の場合は
        何も変更せず`(path, False)`を返す(`scripts/install.sh`の
        「既存の設定ファイルを保持する」挙動と合わせるため)。
    """
    target = Path(path)
    if target.exists() and not force:
        return target, False

    target.parent.mkdir(parents=True, exist_ok=True)
    if _EXAMPLE_CONFIG_PATH.exists():
        shutil.copy2(_EXAMPLE_CONFIG_PATH, target)
    else:
        target.write_text(json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target, True
