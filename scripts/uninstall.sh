#!/usr/bin/env bash
# Loki KillSwitch のアンインストールスクリプト(現時点では最小限)。
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "root権限で実行してください: sudo bash scripts/uninstall.sh" >&2
  exit 1
fi

loki-killswitch uninstall-service 2>/dev/null || true

rm -f /usr/share/icons/hicolor/scalable/apps/loki-killswitch*.svg
gtk-update-icon-cache /usr/share/icons/hicolor >/dev/null 2>&1 || true
rm -f /usr/share/applications/loki-killswitch-tray.desktop
rm -f /etc/xdg/autostart/loki-killswitch-tray.desktop

python3 -m pip uninstall --break-system-packages -y loki-killswitch || true

echo "アンインストールしました。設定ファイル(/etc/loki-killswitch/)は残しています。"
echo "完全に削除する場合は 'sudo rm -rf /etc/loki-killswitch' を実行してください。"
