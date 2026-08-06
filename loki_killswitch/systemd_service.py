"""systemdサービスとしての登録/解除。docs/ROADMAP.md Phase 2 T2-2。

`ufw`操作と同じ思想で、`dry_run=True`のときは実際にはファイルを書かず
`systemctl`も呼ばずに、実行予定の操作一覧だけを返す。
"""
from __future__ import annotations

import subprocess
from pathlib import Path

SERVICE_NAME = "loki-killswitch.service"

# scripts/install.sh がeditable install(`pip install -e`)する前提のため、
# パッケージのソースツリーから見て2階層上(リポジトリルート)にsystemd/があることを
# 前提にできる(loki_killswitch/config.pyの_EXAMPLE_CONFIG_PATHと同じ考え方)。
_PACKAGE_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_UNIT_SRC = _PACKAGE_ROOT / "systemd" / "loki-killswitch.service"
DEFAULT_UNIT_DST = Path("/etc/systemd/system") / SERVICE_NAME


def install_service(
    unit_src: Path = DEFAULT_UNIT_SRC, unit_dst: Path = DEFAULT_UNIT_DST, dry_run: bool = False
) -> list[str]:
    """systemdユニットファイルを配置し、daemon-reload/enableを行う。

    Returns:
        実行した(dry_run時は実行予定の)操作の説明文字列リスト。
    """
    actions = [
        f"install -m 644 {unit_src} {unit_dst}",
        "systemctl daemon-reload",
        f"systemctl enable {SERVICE_NAME}",
    ]
    if dry_run:
        return actions

    unit_dst.parent.mkdir(parents=True, exist_ok=True)
    unit_dst.write_text(unit_src.read_text(encoding="utf-8"), encoding="utf-8")
    subprocess.run(["systemctl", "daemon-reload"], check=False, timeout=10)
    subprocess.run(["systemctl", "enable", SERVICE_NAME], check=False, timeout=10)
    return actions


def uninstall_service(unit_dst: Path = DEFAULT_UNIT_DST, dry_run: bool = False) -> list[str]:
    """systemdサービスの登録を解除する(停止・無効化・ユニットファイル削除)。"""
    actions = [
        f"systemctl stop {SERVICE_NAME}",
        f"systemctl disable {SERVICE_NAME}",
        f"rm {unit_dst}",
        "systemctl daemon-reload",
    ]
    if dry_run:
        return actions

    subprocess.run(["systemctl", "stop", SERVICE_NAME], check=False, timeout=10)
    subprocess.run(["systemctl", "disable", SERVICE_NAME], check=False, timeout=10)
    unit_dst.unlink(missing_ok=True)
    subprocess.run(["systemctl", "daemon-reload"], check=False, timeout=10)
    return actions
