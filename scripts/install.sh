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

echo ""
echo "インストールが完了しました。"
echo "起動:     sudo systemctl start loki-killswitch"
echo "状態確認: sudo systemctl status loki-killswitch"
echo "ログ確認: tail -f /var/log/loki-killswitch.log"
