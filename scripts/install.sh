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

# 環境によっては sudo の secure_path に /usr/local/bin が含まれず、
# PATH 経由の `loki-killswitch` 呼び出しが command not found (exit 127) になり、
# set -euo pipefail の下でここから先(設定作成・サービス登録・アイコン登録)が
# 実行されないまま黙って止まってしまう。pip のインストール先を sysconfig から
# 直接解決し、絶対パスで呼び出す(Loki Protectionのinstall.shと同じ対策)。
KS_BIN="$(python3 -c 'import sysconfig; print(sysconfig.get_path("scripts"))')/loki-killswitch"
if [[ ! -x "$KS_BIN" ]]; then
  echo "エラー: $KS_BIN が見つかりません(pip install に失敗している可能性があります)" >&2
  exit 1
fi

echo "== 設定ファイルの作成 =="
"$KS_BIN" init-config

echo ""
echo "重要: /etc/loki-killswitch/config.json の vpn.interface と vpn.allowed_exceptions"
echo "(VPNサーバのエンドポイントを必ず含めること)を編集してから、次のコマンドで動作確認してください。"
echo "  sudo loki-killswitch run --dry-run"
echo ""

echo "== systemd サービスの登録 =="
"$KS_BIN" install-service

echo "== GUIトレイのアイコン・ランチャー登録 =="
ICON_DIR="/usr/share/icons/hicolor/scalable/apps"
mkdir -p "$ICON_DIR"
cp "$PROJECT_ROOT"/icons/loki-killswitch*.svg "$ICON_DIR"/
gtk-update-icon-cache /usr/share/icons/hicolor >/dev/null 2>&1 || true

mkdir -p /usr/share/applications /etc/xdg/autostart
cp "$PROJECT_ROOT/loki-killswitch-tray.desktop" /usr/share/applications/
cp "$PROJECT_ROOT/loki-killswitch-tray.desktop" /etc/xdg/autostart/

echo "== デスクトップアイコンの配置 =="
# sudoで実行された場合、rootではなく実際にログインしているユーザーの
# デスクトップへ置く(SUDO_USERから実ユーザーのホームディレクトリを解決する)。
TARGET_USER="${SUDO_USER:-}"
if [[ -n "$TARGET_USER" ]]; then
  TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
else
  TARGET_USER="$(id -un)"
  TARGET_HOME="$HOME"
fi
# xdg-user-dirsはロケールによってディレクトリ名をローカライズする
# (例: 日本語環境では ~/Desktop ではなく ~/デスクトップ)。対象ユーザーの
# ~/.config/user-dirs.dirs を読ませる必要があるため、対象ユーザー権限で実行する
# (rootのままだと常に素の"Desktop"を返し、実際のデスクトップに配置できない)。
DESKTOP_DIR="$(sudo -u "$TARGET_USER" xdg-user-dir DESKTOP 2>/dev/null || echo "$TARGET_HOME/Desktop")"
mkdir -p "$DESKTOP_DIR"
cp "$PROJECT_ROOT/loki-killswitch-tray.desktop" "$DESKTOP_DIR/"
chmod +x "$DESKTOP_DIR/loki-killswitch-tray.desktop"
chown "$TARGET_USER:$TARGET_USER" "$DESKTOP_DIR/loki-killswitch-tray.desktop" 2>/dev/null || true
echo "デスクトップにアイコンを配置しました: $DESKTOP_DIR/loki-killswitch-tray.desktop"
echo "(デスクトップ環境によっては、初回だけアイコンを右クリックして「起動を許可」/「信頼する」の選択が必要な場合があります)"

echo ""
echo "インストールが完了しました。"
echo "起動:     sudo systemctl start loki-killswitch"
echo "状態確認: sudo systemctl status loki-killswitch"
echo "ログ確認: tail -f /var/log/loki-killswitch.log"
echo "GUIトレイ: 次回ログイン時から自動起動します(手動起動: loki-killswitch-tray)。"
