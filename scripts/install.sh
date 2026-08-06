#!/usr/bin/env bash
# Loki KillSwitch のインストールスクリプト。
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "root権限で実行してください: sudo bash scripts/install.sh" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"

echo "== 依存パッケージの確認 =="
if ! command -v ufw >/dev/null 2>&1; then
  echo "警告: ufw が見つかりません。'apt install ufw' でインストールすることを推奨します。" >&2
fi
if ! python3 -c "import gi; gi.require_version('Gtk', '3.0'); gi.require_version('AyatanaAppIndicator3', '0.1')" >/dev/null 2>&1; then
  echo "警告: GUIトレイに必要なPyGObject/AyatanaAppIndicator3が見つかりません。" >&2
  echo "      'apt install python3-gi gir1.2-ayatanaappindicator3-0.1' でインストールしてください" >&2
  echo "      (トレイを使わない場合は無視して構いません。デーモン本体には影響しません)。" >&2
fi

echo "== Python パッケージのインストール =="
python3 -m pip install --break-system-packages -e "$PROJECT_ROOT"

echo "== 設定ファイルの作成 =="
loki-killswitch init-config

echo ""
echo "重要: /etc/loki-killswitch/config.json の vpn.interface と vpn.allowed_exceptions"
echo "(VPNサーバのエンドポイントを必ず含めること)を編集してから、次のコマンドで動作確認してください。"
echo "  sudo loki-killswitch run --dry-run"
echo ""

echo "== systemd サービスの登録 =="
loki-killswitch install-service

echo "== GUIトレイのアイコン・ランチャー登録 =="
ICON_DIR="/usr/share/icons/hicolor/scalable/apps"
mkdir -p "$ICON_DIR"
cp "$PROJECT_ROOT"/icons/loki-killswitch*.svg "$ICON_DIR"/
gtk-update-icon-cache /usr/share/icons/hicolor >/dev/null 2>&1 || true

mkdir -p /usr/share/applications /etc/xdg/autostart
cp "$PROJECT_ROOT/loki-killswitch-tray.desktop" /usr/share/applications/
cp "$PROJECT_ROOT/loki-killswitch-tray.desktop" /etc/xdg/autostart/

echo ""
echo "インストールが完了しました。"
echo "起動:     sudo systemctl start loki-killswitch"
echo "状態確認: sudo systemctl status loki-killswitch"
echo "ログ確認: tail -f /var/log/loki-killswitch.log"
echo "GUIトレイ: 次回ログイン時から自動起動します(手動起動: loki-killswitch-tray)。"
