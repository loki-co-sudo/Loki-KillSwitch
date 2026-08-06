#!/usr/bin/env bash
# Loki KillSwitch のアンインストールスクリプト(現時点では最小限)。
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "root権限で実行してください: sudo bash scripts/uninstall.sh" >&2
  exit 1
fi

# install.shと同じ理由(sudoのsecure_pathにpipのインストール先が無い環境がある)で
# 絶対パスを解決してから呼ぶ。ここを黙って失敗させる(2>/dev/null || true)と、
# ユニットファイルが登録されたまま/usr/local/bin/loki-killswitchだけが
# 消えることになり、Restart=alwaysが実行不能なユニットを再起動し続ける
# (武装状態のままアンインストールした場合は復旧手段も失われる)。
KS_BIN="$(python3 -c 'import sysconfig; print(sysconfig.get_path("scripts"))')/loki-killswitch"
if [[ -x "$KS_BIN" ]]; then
  "$KS_BIN" uninstall-service
else
  echo "警告: $KS_BIN が見つからないため、systemdサービスの登録解除をスキップしました。" >&2
  echo "      手動で 'systemctl disable --now loki-killswitch' 等を実行してください。" >&2
fi

rm -f /usr/share/icons/hicolor/scalable/apps/loki-killswitch*.svg
gtk-update-icon-cache /usr/share/icons/hicolor >/dev/null 2>&1 || true
rm -f /usr/share/applications/loki-killswitch-tray.desktop
rm -f /etc/xdg/autostart/loki-killswitch-tray.desktop

TARGET_USER="${SUDO_USER:-$(id -un)}"
TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
DESKTOP_DIR="$(sudo -u "$TARGET_USER" xdg-user-dir DESKTOP 2>/dev/null || echo "$TARGET_HOME/Desktop")"
rm -f "$DESKTOP_DIR/loki-killswitch-tray.desktop"

python3 -m pip uninstall --break-system-packages -y loki-killswitch || true

echo "アンインストールしました。設定ファイル(/etc/loki-killswitch/)は残しています。"
echo "完全に削除する場合は 'sudo rm -rf /etc/loki-killswitch' を実行してください。"
