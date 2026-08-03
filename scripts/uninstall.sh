#!/usr/bin/env bash
# Loki KillSwitch のアンインストールスクリプト(現時点では最小限)。
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "root権限で実行してください: sudo bash scripts/uninstall.sh" >&2
  exit 1
fi

systemctl stop loki-killswitch 2>/dev/null || true
systemctl disable loki-killswitch 2>/dev/null || true
rm -f /etc/systemd/system/loki-killswitch.service
systemctl daemon-reload 2>/dev/null || true

python3 -m pip uninstall --break-system-packages -y loki-killswitch || true

echo "アンインストールしました。設定ファイル(/etc/loki-killswitch/)は残しています。"
echo "完全に削除する場合は 'sudo rm -rf /etc/loki-killswitch' を実行してください。"
