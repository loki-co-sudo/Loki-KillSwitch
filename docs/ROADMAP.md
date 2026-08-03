# Loki KillSwitch 実装ロードマップ

## 0. このドキュメントの目的と前提

このリポジトリは現時点でスケルトンのみ(README/CLAUDE.md/ディレクトリ構成のみ)。
将来のAIエージェントが、上から順に(または依存関係に従って)タスクを拾って実装できるよう、
各タスクに **目的・実装方針・受け入れ条件(テスト)** を明記する。

### 正直な前提(過大約束をしない)

- キルスイッチは「VPNが切れたら通信を止める」という単純な仕組みだが、**UFWのルール適用の
  タイミングと確実性**が生命線であり、雑に作ると「切れたのに気づかず素通し」
  「復旧したのに解除し忘れてネット全断のまま」のどちらの事故も起こり得る。
  Phase 1では、まずこの2つの事故を起こさないことを最優先する。
- **ネットワーク全断はそれ自体が「自己ロックアウト」を引き起こしうる**
  (SSH経由で作業している場合、通信を止めた瞬間に自分自身が繋がらなくなる)。
  Loki Protectionのdefault-deny系機能と同様、**セルフロックアウト対策を最優先**で設計する。

### Loki Protectionとの棲み分け(実装前に必読)

同一ホストで併用する前提。**UFWのルール管理が競合しないようにすること。**

- Loki Protectionは`network.egress.default_deny_egress`で「常時、許可リスト以外への
  outboundを遮断する」機能を持つ。これが有効な環境では、Loki KillSwitchが追加で
  適用するルールと**二重管理**にならないよう、以下のいずれかの方針を採る:
  1. Loki KillSwitchは自分が適用したルールに一意なコメントタグ(例: `loki-killswitch`)を
     付け、自分のルールだけを追加・削除する(Loki Protection側のルールには触れない)。
  2. Loki Protection側がdefault-deny-egressを既に有効にしている環境を検知したら、
     Loki KillSwitchは「重複适用せず警告ログを出して何もしない」を選べるようにする。
  - どちらを採るかはPhase 1のT1-2で決定する。
- Loki KillSwitchは**プロセスのkill/quarantineやファイル整合性監視は一切行わない**
  (それぞれai-edr/Loki Protectionの担当。役割を混ぜない)。

---

## Phase 1 ― 最小限のキルスイッチ(MVP)

### T1-1. VPNインターフェースの死活監視

- **目的**: VPNインターフェース(例: `wg0`, `tun0`)が存在する/しない、UPしている/していない
  を継続的に監視できるようにする。
- **実装方針**:
  - `loki_killswitch/vpn_monitor.py` を新設。`ip link show <iface>` の出力または
    `/sys/class/net/<iface>/operstate` を定期ポーリング(既定1秒)して状態を判定する。
  - 監視対象インターフェース名は設定ファイル(`config.vpn.interface`)で指定
    (複数対応はPhase 3で検討、まずは単一インターフェースでよい)。
  - インターフェースが「存在しない」状態と「存在するがDOWN」状態は区別してログに残す
    (原因切り分けのため)。
- **受け入れ条件**:
  - 存在しないインターフェース名を指定した場合に「未接続」と判定するテスト。
  - `operstate`ファイルをモック(一時ディレクトリ)し、up/downの遷移を検知できるテスト。

### T1-2. 切断検知時の全遮断(キルスイッチ本体)

- **目的**: VPNが切断されたと判定した瞬間に、ネットワーク通信を遮断する。
- **実装方針**:
  - `loki_killswitch/firewall.py` を新設。UFWで「ループバック・VPNインターフェース経由の
    通信・`config.vpn.allowed_exceptions`(DNS等、明示許可したIP/ポート)以外の
    outboundを全てdrop」するルールセットを適用する。
  - 適用するルールには一意なコメントタグを付与し(Phase 0参照)、Loki Protectionの
    ルールと衝突しないようにする。
  - **`--dry-run`で実際にはUFWを変更せず、適用予定のルールをログにのみ出力できること**
    (Loki Protectionの`--dry-run`と同じ思想)。
- **受け入れ条件**:
  - dry-runモードでUFWコマンドが実行されない(モックで呼び出し回数0を確認)テスト。
  - 適用ルールにコメントタグが含まれることを確認するテスト。

### T1-3. VPN復旧時の自動解除、および手動解除コマンド

- **目的**: VPNが復旧したら自動的に(または明示的なコマンドで)遮断を解除する。
  異常終了時にも遮断状態がロックされたままにならないようにする。
- **実装方針**:
  - `vpn_monitor`がVPN復旧を検知したら`firewall`の解除処理を呼ぶ。
  - CLIに`loki-killswitch disarm`(強制解除)、`loki-killswitch status`(現在armed/disarmed
    かとVPN状態を表示)を用意する。
  - デーモンが`SIGTERM`/`SIGINT`で正常終了する際も、必ず遮断を解除してから終了する
    (Loki Protectionのdefault-deny系と同じ「原状復帰」の思想)。
  - `SIGKILL`等で解除できなかった場合のための手動復旧コマンド
    (`loki-killswitch restore-firewall`)も用意する(Loki Protectionの
    `restore-firewall`と同名・同じ思想で揃える)。
- **受け入れ条件**:
  - VPN状態がdown→upへ遷移した際に解除処理が1回だけ呼ばれるテスト。
  - `disarm`/`restore-firewall`コマンドが遮断解除処理を呼ぶことを確認するテスト。
  - 停止シグナルハンドラで解除処理が呼ばれることを確認するテスト。

---

## Phase 2 ― 運用性の向上

### T2-1. 設定ファイル・CLI・init-configコマンド

- **目的**: Loki Protectionと同じ操作感(`init-config` / `run` / `status`)で使えるようにする。
- **実装方針**: `loki_killswitch/cli.py`、`loki_killswitch/config.py`を実装し、
  `config/config.example.json`をテンプレートとして`/etc/loki-killswitch/config.json`へ
  展開する`init-config`サブコマンドを用意する。
- **受け入れ条件**: `init-config`実行後に設定ファイルが生成され、想定キーが揃っていることを
  確認するテスト。

### T2-2. systemdサービス化

- **目的**: 常時稼働させ、クラッシュ時は自動再起動する。
- **実装方針**: `systemd/loki-killswitch.service.template`を実体化し
  (`Restart=always`、`WatchdogSec`、`NoNewPrivileges`等、Loki Protectionのunitを踏襲)、
  `scripts/install.sh`で登録する。
  **重要**: 遮断状態のままプロセスが死ぬと再起動までネット全断が続くため、
  `RestartSec`は短めに、かつ起動直後にVPN状態を再評価して不要な遮断を残さないこと。
- **受け入れ条件**: `install.sh`のdry-run相当(実際にsystemctlを呼ばない検証)テスト。

### T2-3. デスクトップ通知

- **目的**: キルスイッチが作動した/解除されたことを利用者に即座に知らせる。
- **実装方針**: Loki Protectionの`alerting.py`(`runuser -u <user> -- notify-send`方式、
  T7-6で確立済みの`AmbientCapabilities`込みの構成)を参考に実装する。
- **受け入れ条件**: 通知呼び出し関数のユニットテスト(実際の`notify-send`はモック)。

---

## Phase 3 ― 高度化

### T3-1. 複数VPN/フェイルオーバー対応

- 複数のVPNインターフェースを許容し、「いずれか1つでも生きていれば通す」
  「指定した1つが必須」等のポリシーを選べるようにする。

### T3-2. Loki Protectionとのイベント連携

- Loki Protectionの`event_export`(JSON Lines)方式に合わせた出力を追加し、
  将来のLoki Watchtower(ログ集約ビューア)で両ツールの状態を横断して見られるようにする。

---

## Phase 4 ― 継続的検証

### T4-1. 誤検知・誤動作の回帰スイート

- VPNの一瞬の瞬断(数百ms)で誤ってキルスイッチが作動しないよう、デバウンス処理の
  妥当性をテストで固定化する。
- 停止→起動を繰り返してもUFWルールが増殖しない(冪等性)ことをテストで担保する。

---

## 実装の進め方(AIエージェント向け運用ルール)

1. **1タスク=1コミット単位**で、上から着手(Phase 1が最優先)。
2. 各タスクは必ず**受け入れ条件のテストを先に用意**し、`python3 -m pytest tests/ -v`が
   通過した出力を証拠として添える(`CLAUDE.md`のループ開発ルールに従う)。
3. **アサーションを弱めてテストを通さない。** 直すのはコードであり評価基準ではない。
4. 挙動を変えたら**README.mdを同じ変更で必ず更新**(`CLAUDE.md`)。
5. UFWを実際に操作する変更は、**必ず`--dry-run`で動作確認してから実機で試す**。
   実機確認自体もセルフロックアウトのリスクがあるため、可能な限りローカルの
   ループバック通信やSSH以外の経路で検証し、SSHセッション中に不用意に
   `run`(dry-runなし)を叩かない。
6. Phase 2のsystemdサービス化より前に、Phase 1のCLI(`disarm`/`restore-firewall`)を
   必ず先に用意する(常駐化してから「解除する手段が無い」事故を防ぐため)。
