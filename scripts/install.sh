#!/usr/bin/env bash
# Loki KillSwitch のインストールスクリプト。
# 現時点ではPythonパッケージのインストールと設定ファイルの作成までしか行わない。
# systemdサービスの自動登録は docs/ROADMAP.md の T2-2 実装後に追加すること
# (Loki Protectionの scripts/install.sh の "== systemd サービスの登録 ==" 節を参考にできる)。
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
mkdir -p /etc/loki-killswitch
if [[ ! -f /etc/loki-killswitch/config.json ]]; then
  cp "$PROJECT_ROOT/config/config.example.json" /etc/loki-killswitch/config.json
  echo "設定ファイルを作成しました: /etc/loki-killswitch/config.json"
else
  echo "既存の設定ファイルを保持します: /etc/loki-killswitch/config.json"
fi

echo ""
echo "[未実装] systemdサービスの自動登録はまだ実装されていません(docs/ROADMAP.md T2-2)。"
echo "手動で登録する場合は systemd/loki-killswitch.service を /etc/systemd/system/ へコピーしてください。"
