"""ロガーの構築。docs/ROADMAP.md Phase 1 T1-3(最小実装)。

構造化(JSON Lines)ログ・syslogへの多重化等の高度化はT2-3(デスクトップ通知と合わせて)で追加する。
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

LOGGER_NAME = "loki_killswitch"


def setup_logger(log_path: str) -> logging.Logger:
    """標準出力とログファイルの両方へ出力するロガーを構築する。

    ログファイルへ書き込めない場合(権限不足等)は、警告を出したうえで
    標準出力のみへのロギングにフォールバックする(ログ出力の失敗で
    デーモンの起動自体を妨げないため)。
    """
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    if logger.handlers:
        return logger

    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

    try:
        target = Path(log_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(target, encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    except OSError as exc:
        logger.warning(f"ログファイル {log_path} を開けません({exc})。標準出力のみへ記録します。")

    return logger
