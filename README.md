# Loki KillSwitch

> **現在の状態: ROADMAP.mdのPhase 1〜4を全て実装済み(GUIトレイアプリ含む)。**
> 「実機での本番運用・継続的な検証」自体は今後の課題(まだ本番のVPN環境で
> 動かし込んではいない)。詳細は下記「実装状況」と`docs/ROADMAP.md`・
> `docs/HANDOFF.md`を参照してください。

## これは何のためのツールか(パソコン操作に詳しくない方向けの説明)

**一言でいうと、VPNが切れた瞬間に自動でネットをすべて止める「命綱」です。**

VPN経由で作業しているとき、VPN接続が何らかの理由で突然切れると、それまでVPN越しに
守られていた通信が、一瞬で「VPN無しの生の回線」に切り替わってしまうことがあります。
気づかないうちに、本来隠したかった通信(自分のIPアドレス等)が外部に漏れてしまう
リスクがあります。

このツールは、VPNの接続状態を常に見張り、**VPNが切れたと分かった瞬間に、
ネットワーク通信そのものを強制的に止めます。** VPNが復旧するか、自分で
明示的に解除するまで、その状態を保ちます。

- **何をしてくれるの?**
  - 指定したVPN(WireGuard/OpenVPN等のインターフェース)を常時監視します。
  - VPNが切断されたら、即座に(VPN経由以外の)ネットワーク通信を遮断します
    (いわゆる「キルスイッチ」)。
  - VPNが復旧すれば自動的に、または手動コマンドで通信を再開できます。
  - 何が起きたかはログと(可能であれば)デスクトップ通知に残ります。

- **なぜ必要なの?**
  - ペネトレーションテストや調査等、身元(IPアドレス)を隠す必要がある作業中に、
    VPN切断に気づかないまま通信を続けてしまう事故を防ぐためです。

より技術的な内容は以下を参照してください。

## 位置づけ: Loki Protectionとの役割分担

このマシンには既に [Loki Protection](../Loki-Protection-for-Kali-Linux/) という
ネットワーク境界防御ツールがある。Loki Protectionは`network.egress.default_deny_egress`
という「許可した宛先以外への外向き通信を全て遮断する」機能を既に持っているが、
これは**常時有効な予防策**であり、「VPN接続時だけ許可し、VPN切断を検知したら
遮断する」という**VPN状態に連動した動的な制御**は担当していない。

Loki KillSwitchは、この「VPN状態に連動する」部分に特化する。両者は同じUFWを
操作するため、**ルールの衝突を避ける設計が必須**(詳細は`docs/ROADMAP.md`の
Phase 0を参照)。

| 領域 | 担当 |
|---|---|
| 常時の許可リスト方式の出口制御 | Loki Protection (`network.egress.default_deny_egress`) |
| VPN接続状態に連動した動的な全遮断/解除 | **Loki KillSwitch** |

## 実装状況

- [x] T1-1 VPNインターフェースの死活監視(`loki_killswitch/vpn_monitor.py`)
  - `VpnMonitor` が `/sys/class/net/<iface>/operstate` を既定1秒間隔でポーリングする。
  - **非対称デバウンス**を採用: 切断は既定1回のサンプルで即座に確定(見逃しを防ぐことを最優先)、
    復旧は既定3回連続でUPを確認してから確定(VPNが不安定な瞬間のフラッピングで
    遮断/解除を繰り返さないため)。起動直後の最初のサンプルはデバウンスを待たず即座に確定する。
- [x] T1-2 切断検知時の全遮断(キルスイッチ本体、`loki_killswitch/firewall.py`)
  - `FirewallController` が `ufw default deny outgoing` でoutboundを全遮断する。
  - ループバック・VPNインターフェース・`allowed_exceptions` は `comment loki-killswitch`
    タグ付きの `allow` ルールで明示的に許可する(Loki Protectionのルールと区別するため)。
  - 解除時は、適用時に使った正確なルール仕様とデフォルトポリシーの元の値をmarker
    ファイルに記録しておき、それを使ってピンポイントに復元する(ファイル全体の
    バックアップ/復元ではない。他ツールが同じ期間に加えた変更を巻き戻さないため)。
  - **Loki Protectionが`default_deny_egress`を既に適用済みの環境では武装をスキップし、
    警告ログのみ出す**(両ツールが同時にデフォルトoutboundポリシーを取り合うと
    どちらも原状復帰できなくなるため)。
  - markerファイル(`/etc/loki-killswitch/lockdown-state/armed.json`)は世界読み取り
    可能(0644)。GUIトレイアプリがroot権限無しで武装状態を確認するために使う
    (機密情報は含めない)。
  - `--dry-run` では実際にはufwコマンドを一切実行せず、実行予定のコマンド列だけを返す。
  - `allowed_exceptions` の書式: `IP`、`CIDR`、`IP:ポート`(tcp/udp両方を許可)、
    `IP:ポート/プロトコル`、IPv6は`[アドレス]:ポート`。
    **VPNサーバのエンドポイント(IP:ポート)を必ず含めること。** 含めないまま武装すると
    VPN自体の再接続がブロックされ、T1-3の自動解除が発火しなくなる。
- [x] T1-3 VPN復旧時の自動解除・手動解除コマンド(`loki_killswitch/daemon.py`)
  - `KillSwitchDaemon` が `VpnMonitor` と `FirewallController` を統合し、VPN切断/復旧の
    確定イベントに応じて自動で武装/解除する。
  - 起動直後の初回サンプルは即座に確定するため、**起動時に必ずVPN状態を再評価**する
    (前回異常終了で武装したまま残ったmarkerも、VPNが既に復旧していれば起動直後に自動解除される)。
  - `SIGTERM`/`SIGINT`受信時はシグナルハンドラでは停止フラグを立てるだけにし、
    実際の解除処理(`release_lockdown`)はメインループ側の`stop()`で行う
    (シグナルハンドラ内でufwコマンドを含む重い処理をしない設計)。
  - VPN監視スレッドのコールバックとシグナル経由の`stop()`が同時にufw操作を行わないよう、
    `threading.Lock`で排他制御する。`stop()`後に遅延して届いたコールバックが
    再武装しないよう停止フラグをロック内でも確認し、`stop()`自体も
    **自分のインスタンスが実際に武装した場合にだけ**解除する
    (他インスタンスや手動操作が作ったmarkerを誤って解除しないため)。
  - CLI: `loki-killswitch status`(root権限不要。markerファイルと`/sys/class/net`の
    読み取りだけで完結し、GUIトレイも同じ情報源を使う)、`loki-killswitch disarm`
    (強制解除)、`loki-killswitch restore-firewall`(異常終了後の手動復旧。
    markerが残っていればdisarmと同じ経路、markerが無い場合は`ufw status
    numbered`の実ルールを直接数え上げ、`loki-killswitch`タグが付いたものを
    番号ベースで削除するベストエフォート復旧を行う。以前はconfigの現在値から
    逆算した仕様を削除していたが、武装した時点と復旧を実行する時点で
    `vpn.interfaces`の設定が変わっているとルールを消し漏らす欠陥があったため、
    2026-08-07に実ルール数え上げ方式へ修正した。またタグ付きルールが1つも
    見つからない場合(=復旧すべき武装痕跡が無い健全な状態)は、デフォルト
    outboundポリシーも変更しない(念のためrestore-firewallを実行しただけで
    Loki Protection等が設定した既存のポリシーを緩めてしまわないため))を実装。
  - **既知の限界**: 武装は新規のoutbound接続を遮断するが、武装前から確立済みの
    接続(ESTABLISHED)そのものを強制切断するわけではない。切断すべき既存接続を
    能動的に殺す機能は現時点では実装していない。
- [x] T2-1 設定ファイル・`init-config`コマンド(`loki_killswitch/config.py`)
  - `loki-killswitch init-config` が `config/config.example.json`
    (コメント付きテンプレート)を `/etc/loki-killswitch/config.json` へコピーする。
    既存ファイルがあれば保持し(`--force`で上書き可能)、テンプレートが
    見つからない環境ではコード内蔵の既定値をJSONとして書き出す。
  - `scripts/install.sh` は個別にファイルをコピーするのをやめ、
    `loki-killswitch init-config` を呼ぶ1つの経路に統一した。
- [x] T2-2 systemdサービス化(`systemd/loki-killswitch.service`, `loki_killswitch/systemd_service.py`)
  - `loki-killswitch install-service`/`uninstall-service`(要root、`--dry-run`対応)で
    ユニットファイルの配置・`systemctl daemon-reload`/`enable`/`disable`/`stop`を行う。
    `scripts/install.sh`/`scripts/uninstall.sh`もこれを呼ぶ1つの経路に統一した。
  - ユニットはLoki Protectionのハードニング方針を踏襲(`ProtectSystem=full`・
    `ProtectHome=read-only`・`UMask=0077`等)。`ProtectSystem=full`で`/etc`が
    読み取り専用になる(子プロセスにも継承される)ため、`ReadWritePaths`で
    marker/設定/pid_fileの書き込み先(`/etc/loki-killswitch`)に加え、
    **武装/解除の実体であるufwコマンド自身が書き込むファイル**
    (`/etc/ufw/user.rules`・`user6.rules`・`/etc/default/ufw`)も明示的に
    許可している。ここを漏らすと、ハードニングを追加しただけでキルスイッチの
    武装コマンドが全てEROFSで失敗し、本体が機能しなくなる。
  - `Restart=always`・`RestartSec=5`。**`Type=notify`+`WatchdogSec`によるsd_notify統合は
    見送った**(デーモンは起動直後に必ずVPN状態を再評価するため、単純な再起動だけでも
    「遮断状態のままプロセスが死んで再起動までネット全断が続く」事故は起きないため)。
- [x] T2-3 デスクトップ通知(`loki_killswitch/notify.py`)
  - Loki Protectionの`alerting.py`と同じ経路(`loginctl`でアクティブなグラフィカル
    セッションを見つけ、`runuser`経由で`notify-send`を実行)を移植した。
  - 通知するのは「実際に何かが起きたとき」だけ: VPN切断を検知して武装した時
    (critical)、武装を試みたが適用できなかった時(critical、「武装失敗」)、
    および(武装されていた状態から)VPN復旧を検知して解除した時(normal)。
    平常時の起動(元々未武装)では通知しない。
  - `config.json`の`notification.enabled`で無効化できる。
  - systemdユニットに`runuser`実行に必要な`CAP_SETUID`/`CAP_SETGID`/
    `CAP_AUDIT_WRITE`(`AmbientCapabilities`含む)と`ReadWritePaths=-/run/user`
    (`ProtectHome=read-only`下でもDBusソケットへ接続できるようにする)を追加した。
  - **既知の挙動**: デーモン稼働中にVPNが切断されたままの状態で`disarm`
    (CLIまたは将来のGUI)を実行すると、そのVPN切断状態が続く限り自動での
    再武装は発生しない(次にVPN状態が変化する、またはデーモンを再起動するまで)。
    これは意図的な仕様(手動解除は明示的な意思表示として扱う)だが、
    `disarm`実行後は`status`で状態を確認する運用を推奨する。
  - `get_status()`(=`loki-killswitch status`、将来のGUIトレイの情報源でもある)に
    `daemon_running`(pid_fileが指すプロセスが実際に生きているか)を追加した。
    `armed`と`vpn_connected`は独立した値なので、組み合わせて解釈する必要がある:

    | VPN | armed | 意味 | 危険度 |
    |---|---|---|---|
    | 接続中 | 解除済み | 正常に保護されている | 安全 |
    | 切断 | 武装中 | 切断を検知して通信を遮断した(正常動作) | 想定内 |
    | 切断 | 解除済み | **VPNが切れているのに通信も遮断されていない** | **最も危険**(手動disarm後にVPNが復旧していない、または監視デーモン自体が動いていない) |
    | (`daemon_running`が偽) | - | 監視デーモンが動いていない(何も守られていない) | 危険 |

    `loki-killswitch status`は上記「最も危険」のケースを検知すると警告を表示する。
  - **「武装失敗」と通知されたとき**: VPNは切れているが、ロックダウンは適用されていない。
    デーモンは同じ切断中に自動で再試行しないため、原因を直したあとデーモンを再起動する。
    理由は `journalctl -u loki-killswitch` で確認できる。

    | 原因 | 対処 |
    |---|---|
    | UFWが無効 | `sudo ufw enable` で有効化する |
    | Loki Protectionの`default_deny_egress`が適用済み | 競合を避けるための仕様。外向き通信はProtection側のルールで制御されている |
    | `ufw`コマンドの失敗 | 適用途中のルールはロールバックを試みる。ログのエラーを確認する |
    | markerファイルの書き込み失敗 | 遮断ルールだけが残っている場合がある。`sudo loki-killswitch restore-firewall` で復旧する |
- [x] GUI トレイアプリ(`loki_killswitch/tray_app.py`, `icons/`, `loki-killswitch-tray.desktop`)
  - `loki-killswitch-tray`(GTK3 + AyatanaAppIndicator3)がタスクトレイに常駐し、
    `get_status()`(CLIの`status`と全く同じ情報源)を2秒間隔でポーリングして
    アイコン・ラベルを更新する。専用のIPCソケットは作らない。
  - **状態→表示のマッピングは4パターン**(安全/武装/不明の3状態案は危険信号が
    逆転するため訂正した。docs/HANDOFF.md参照): 監視デーモン未実行または
    「VPN切断中なのに武装もされていない」が最も危険(赤)、武装中(VPN切断を
    検知して遮断中、またはVPN復旧直後で解除待ちの一瞬)は黄、それ以外
    (VPN接続中で未武装)が安全(緑)。
  - この純粋なマッピング関数(`status_to_display`)はGTKに依存しないため、
    PyGObjectが入っていない環境でもユニットテストできる
    (`gi`のimportは`main()`の内部でのみ行う設計)。
  - メニューから「詳しい状態を見る」(平易な日本語のダイアログ)、
    「強制解除」「ファイアウォール復旧」を実行できる。後者2つは`pkexec`経由で
    CLI本体を呼び出す(GUI自身はroot操作を一切行わない)。ユーザーが認証を
    キャンセルした場合(pkexecの終了コード126/127)はエラー扱いにしない。
  - トレイが「危険」状態への遷移を検知したら、デーモンとは独立してデスクトップ
    通知を1回だけ出す(ラッチで抑制)。外部からの`disarm`等、デーモンの
    通知(VPN状態の変化にのみ反応)では気付けないケースを補うため。
  - アイコンはSVGのみを`icons/`に同梱し、`scripts/install.sh`が
    `/usr/share/icons/hicolor/scalable/apps/`へコピーして`gtk-update-icon-cache`を
    実行する(PNG変換等のビルド手順は不要。AppIndicatorがアイコン名から
    テーマ経由で解決しlibrsvgが実行時にラスタライズする)。
  - `.desktop`ファイルは`/usr/share/applications/`(アプリ一覧から手動起動)と
    `/etc/xdg/autostart/`(次回ログインから自動起動)の両方に配置する。
  - GUI関連の依存(PyGObject)は`pyproject.toml`の`[project.optional-dependencies] gui`に
    分離し、デーモン本体・CLIには一切影響しない。
- [x] Phase 4 T4-1 誤検知・誤動作の回帰スイート(`tests/test_firewall.py`, `tests/test_daemon.py`)
  - **ROADMAP原文からの解釈の記録**: ROADMAPは「瞬断でキルスイッチが誤って作動しない」
    ことを求めているが、T1-1で選んだ非対称デバウンス(`down_confirm_samples`既定1=
    即時武装)の下では、瞬断が実際にサンプルされた場合は一瞬武装しうる
    (切断の見逃しを最悪の事故とみなし優先する設計、docs/HANDOFF.md参照)。
    そのため本タスクでは、ROADMAPの実質的な意図である**「瞬断で武装しっぱなしに
    ならず自己回復する」こと**を固定化するテストとして実装した
    (`test_momentary_vpn_blip_arms_then_self_heals`)。down側の debounce を
    遅らせて瞬断自体を無視する方向の変更はしていない。
  - フラッピング中に既に武装済みの状態へ`apply_lockdown`を再実行しない
    (=UFWコマンドが増えない)ことを固定化(`test_rapid_flapping_does_not_reapply_or_duplicate_rules`)。
  - 武装→解除をN回繰り返しても、追加したallowルールと削除したallowルールの
    数・内容が一致する(=ルールが増殖しない)ことを固定化
    (`test_repeated_arm_disarm_cycles_do_not_leak_rules`)。
- [x] Phase 3 T3-1 複数VPN/フェイルオーバー対応(`vpn_monitor.py`, `config.py`, `firewall.py`)
  - `vpn.interfaces`(リスト)+ `vpn.policy`で複数インターフェースを監視できる。
    `vpn.interface`(単数、既定`"wg0"`)のみの旧形式は後方互換で動き続ける
    (`resolve_vpn_settings()`が両方を解決する。実機の`/etc/loki-killswitch/config.json`も
    この旧形式のまま動作する)。
  - ポリシーは2種類: `"any_up"`(既定。設定したインターフェースのいずれか1つでも
    生きていれば接続とみなす=フェイルオーバー)、`"required"`
    (`vpn.required_interface`で指定した1つが必須。未指定なら`interfaces`の先頭)。
  - 武装時のallowルールは**設定した全インターフェース**に対して発行する
    (`policy="required"`でrequired以外が生きていても、それは依然として暗号化された
    VPNトンネルであり遮断すべき「生の回線」ではないため。設計判断はdocs/HANDOFF.md参照)。
  - `get_status()`は後方互換のため`iface`/`vpn_state`(代表インターフェース)を
    維持しつつ、`interfaces`(全インターフェースの生状態の辞書)を追加した。
    `vpn_connected`は生の状態ではなくポリシー適用後の判定結果。
    `loki-killswitch status`・GUIトレイの詳細ダイアログは複数インターフェース
    設定時にそれぞれの状態を表示する。
- [x] Phase 3 T3-2 Loki Protectionとのイベント連携(`loki_killswitch/event_export.py`)
  - `config.event_export`(既定`enabled: false`)を有効化すると、武装
    (`lockdown_applied`, severity=`critical`)/武装失敗(`lockdown_failed`,
    severity=`critical`)/解除(`lockdown_released`, severity=`low`)イベントを、Loki Protectionの`event_export.py`と同じ
    JSON Lines形式(`{"timestamp", "event_type", "severity", "details"}`)で
    追加出力する。メインログ・デスクトップ通知には一切影響しない完全に
    独立した経路で、書き込み失敗もデーモンを落とさない。
  - **取り込み側(Loki Watchtower)の対応はこのツールの範囲外。** Watchtowerの
    `sources.py`は`source`名ごとに専用パーサーを持つ固定辞書で管理しており、
    "loki-killswitch"という新しいsourceを追加するにはWatchtower側の変更が
    必要(Loki Protection自身のT4-2も同じ理由でここまでしか実装していない、
    docs/HANDOFF.md参照)。

## 技術スタック(方針)

- **言語**: Python 3.9+ (Loki Protectionと共通。UFW操作・ネットワークインターフェース
  監視の実装パターンを流用しやすいため)
- **常駐方式**: systemd システムサービス(root権限、`systemd/`にテンプレート済み)
- **ファイアウォール操作**: `ufw` コマンド経由(Loki Protectionと同じ方式で統一)
- **設定**: JSON(`config/config.example.json`、Loki Protectionと同じ形式)
- **GUI**: GTK3 + AyatanaAppIndicator3によるトレイアプリ(`loki-killswitch-tray`、任意)。
  デーモン本体・CLIとは完全に分離されており(`[project.optional-dependencies] gui`)、
  GUI無しでもキルスイッチとしての機能はすべて動作する。

## セットアップ

```bash
sudo bash scripts/install.sh
```

`install.sh`は以下を行う: パッケージインストール、`init-config`による設定ファイル作成、
`install-service`によるsystemdサービス登録、GUIトレイのアイコン/ランチャー登録
(次回ログインから自動起動)。

```bash
# /etc/loki-killswitch/config.json を編集し、vpn.interfaceとvpn.allowed_exceptions
# (VPNサーバのエンドポイントを必ず含める)を設定してから:
loki-killswitch status                   # 現在のVPN/キルスイッチ状態を確認(root不要)
sudo loki-killswitch run --dry-run       # まずdry-runで動作を確認(実際にはufwを変更しない)
sudo systemctl start loki-killswitch     # 常駐起動(以降は自動再起動・自動復帰)
```

GUIトレイ(`loki-killswitch-tray`)は次回ログインから自動起動する
(手動で今すぐ試す場合は同名コマンドを実行)。root権限は不要(状態表示は
読み取り専用、強制解除/復旧操作だけ`pkexec`でその都度認証を求める)。
PyGObject/AyatanaAppIndicator3が入っていない環境では
`apt install python3-gi gir1.2-ayatanaappindicator3-0.1`が必要
(`install.sh`が不足時に警告する)。

## 開発を始める人へ

1. `docs/ROADMAP.md` を読み、Phase 1(MVP)から着手する。
2. 開発ルールは `AGENTS.md` に従う(作業場所・検証コマンド・README更新・commit/push の扱い)。
3. 実装中の判断や引き継ぎ事項は `docs/HANDOFF.md` に随時追記する。
4. Loki Protection(`~/projects/Loki-Protection-for-Kali-Linux`)のコードとREADMEは、
   同じ作者・同じ運用環境向けの姉妹プロジェクトなので、実装パターン(UFW操作、
   systemdハードニング、デスクトップ通知、ログ形式)を積極的に参考にしてよい。
