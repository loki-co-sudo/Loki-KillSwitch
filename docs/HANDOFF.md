# 引き継ぎメモ

このファイルは、次のセッション/エージェントが作業を続けるための一時的な引き継ぎメモです。
恒久的な仕様は README.md、将来の機能開発計画は ROADMAP.md を参照してください。

## 状況(2026-08-04時点)

- リポジトリの土台(README/CLAUDE.md/ROADMAP.md/ディレクトリ構成/最小限のスケルトンコード)
  のみが存在する状態。**実際の検知・遮断ロジックは未実装。**
- 次にやること: `docs/ROADMAP.md` の **Phase 1 T1-1(VPNインターフェースの死活監視)** から着手する。
- このマシンには姉妹プロジェクト `~/projects/Loki-Protection-for-Kali-Linux` がある。
  UFW操作・systemdハードニング・デスクトップ通知・ログ形式の実装パターンはそちらを
  参考にしてよい(コードの直接流用は不可、ライセンス・依存関係が別なので実装は独立させる)。

## 決定事項(2026-08-07)

### Phase 0: Loki ProtectionとのUFWルール衝突回避方針

ROADMAP.mdが挙げた2案のうち、「タグ付きルールだけ触る」方式(案1)は
**キルスイッチ本体の遮断機構だけでは不十分**と判断した。理由: 全遮断には
`ufw default deny outgoing` というグローバルなデフォルトポリシーの切り替えが
必要で、これはタグ付けできる個別ルールではない。Loki Protectionの
`default_deny.py`も同じUFW設定ファイル(`/etc/ufw/user.rules`等)を
バックアップ/復元しており、二重に触ると片方の原状復帰が壊れる
(後から適用した側が「既に変更済みのファイル」をバックアップとして
保存してしまうため)。

そのため、以下のハイブリッド方針を採用する:

1. **許可(allow)側は案1(タグ付けして自分の分だけ操作)。**
   `loopback`・VPNインターフェース・`allowed_exceptions`それぞれに
   `comment loki-killswitch` を付与し、削除時もこのタグが付いたルールだけを対象にする。
2. **デフォルトポリシーの切り替え(全遮断/解除)は、Loki Protectionの
   `default_deny.py`と同じ設計(`_backup_current_rules`/`_write_marker`/
   `_restore_backup`)を踏襲し、`/etc/ufw/user.rules`・`user6.rules`・
   `/etc/default/ufw`をバックアップしてから切り替え、markerファイルで
   適用済み状態を管理する。
3. **Loki Protectionが既にdefault-deny-egressを適用済み
   (`/etc/loki-protection/default-deny-backup/.applied.json`が存在する)場合、
   Loki KillSwitchは武装(lockdown)をスキップし、警告ログを出すだけにする**
   (案2をこの一点だけに適用)。二重にデフォルトポリシーを切り替えると
   どちらの原状復帰も信用できなくなるため。

### markerファイルの設計方針(GUI連携のため追加決定)

ユーザー要望により今回GUI(トレイアプリ)も実装する。GUIはrootではなく
デスクトップユーザー権限で動くため、デーモンの状態を直接読めるように、
`apply_lockdown`が書き出すmarkerファイルは**世界読み取り可能(0644)**にする。
そのためmarkerには機密情報(IP以外の秘密情報等)を含めない。GUIはこの
markerファイルと`vpn_monitor.get_interface_state()`だけを読んで状態表示する
(専用のIPCソケットや別ステータスファイルは作らない)。デーモンはGUIの
有無に一切依存しない(GUIが無くても全機能が動く)。

### VPNエンドポイント到達性

`allowed_exceptions`にVPNサーバのエンドポイント(IP:ポート)を含めないまま
武装すると、VPNの再接続自体がブロックされ、T1-3の自動解除が永久に
発火しなくなる(手動`disarm`が必須になってしまう)。README/config.example.jsonに
「`allowed_exceptions`にはDNSだけでなくVPNサーバのエンドポイントも
含めること」を明記する(T1-2で対応)。

### GUIの形態・権限(ユーザー確認済み、2026-08-07)

- 形態: システムトレイの常駐アイコン(GTK3 + AyatanaAppIndicator3。Kali/Xfceに
  標準搭載、pipの追加依存なし)。
- 権限: 「操作可能にする」を選択。強制解除(`disarm`)・
  `restore-firewall`はGUIから直接ufwを操作せず、`pkexec`経由でCLI本体
  (`loki-killswitch disarm`等)をroot権限で呼び出す(polkitの認証ダイアログを
  経由。sudoパスワードキャッシュに依存しない標準的なデスクトップ作法)。

### GUIの色分けは「安全/武装/不明」の3状態ではなく4状態で設計する(2026-08-07訂正)

当初「安全(緑)/武装中(赤)/不明(灰)」を想定していたが、これは**危険信号が
逆転する**設計ミスだった。武装中はキルスイッチが正常に機能している状態であり、
危険なのはむしろ「VPNが切れているのに武装もされていない」状態(このツールが
本来防ぐべきIP漏洩そのもの)。`armed`と`vpn_connected`は独立した値なので、
2状態ではなく以下の4パターンで表現する(README「実装状況」T2-3の表と同じ):

| VPN | armed | 意味 | 色 |
|---|---|---|---|
| 接続中 | 解除済み | 正常に保護されている | 緑 |
| 切断 | 武装中 | 切断を検知して通信を遮断した(正常動作) | 黄/amber |
| 切断 | 解除済み | **VPNが切れていて通信も止まっていない** | 赤(最も強く警告) |
| - | - | 監視デーモンが動いていない(`daemon_running`偽) | 赤 |

`daemon_running`は`get_status()`(T2-3で追加)から取得できるので、GUIは
CLIの`status`と全く同じ`get_status()`を情報源にすること(専用の判定ロジックを
GUI側に重複させない)。

### T2-2: /etc/loki-killswitchのパーミッションはinit-configの実行順序に依存する

systemdユニットに`UMask=0077`を設定したため、デーモン(systemd管理下)が新規に
作るディレクトリ/ファイルは既定で0700/0600相当になる。GUIトレイがmarkerを
読めるよう、`FirewallController._write_marker`はmarkerファイル(0644)と
`lockdown-state/`ディレクトリ(0755)を明示的にchmodしているが、**その親である
`/etc/loki-killswitch`自体は、`scripts/install.sh`が(通常のシェルumaskで)
`loki-killswitch init-config`を実行した時点で0755相当として作られる前提**になっている。
`install.sh`は必ず`init-config`→`install-service`の順で実行するため通常は問題ないが、
仮に将来誰かが`install-service`だけを先に叩いてサービスを起動し、その後で
`init-config`を実行するような順序変更をすると、`/etc/loki-killswitch`が
UMask=0077下で作られてしまいGUIトレイが読めなくなる。**この実行順序
(init-config→install-service)は変更しないこと。**

## 現在の到達点と積み残し(2026-08-07時点)

ROADMAP.mdのPhase 1〜4を全て実装済み(README「実装状況」参照、pytestは全106件通過)。
**コード上の未実装タスクは無い。** 残るのは「実機の本番VPN環境で実際に動かし込む」
という運用フェーズのみ(下記「武装/解除の実機検証は未実施」参照)。

- Phase 3 T3-1(複数VPN/フェイルオーバー対応): **実装済み。** `vpn.interfaces`
  (リスト)+`vpn.policy`(`any_up`/`required`)で複数インターフェースに対応した。
  `vpn.interface`(単数)のみの旧形式は`resolve_vpn_settings()`が後方互換で
  解決する。**実機の`/etc/loki-killswitch/config.json`は今もこの旧形式のまま**
  (このHANDOFFの上のセクション参照。deploy時に書き換えていない)。
- Phase 3 T3-2(Loki Protectionとのイベント連携): **実装済み。**
  `event_export.py`がLoki Protectionと同じJSON Lines形式で武装/解除イベントを
  出力する(既定off、`config.event_export.enabled`でopt-in)。取り込み側
  (Loki Watchtower)の対応は範囲外(Loki Protection自身のT4-2も同じ位置づけ)。
- Phase 4 T4-1(誤検知・誤動作の回帰スイート): **実装済み。** ROADMAP原文の
  「瞬断で誤って作動しない」は非対称デバウンス設計(down即時武装)と字面上
  矛盾するため、「瞬断で武装しっぱなしにならず自己回復する」ことを固定化する
  形で実装した(詳細はREADME「実装状況」Phase 4 T4-1参照)。停止→起動の
  冪等性(ルール増殖しないこと)も固定化済み。

T3-1の設計判断(advisor確認済み、2026-08-07):
- `VpnMonitor`のコールバック署名`on_change(connected: bool, raw_state: str)`は
  変更していない(複数インターフェースの状態は`raw_state`に
  `"wg0=up,tun0=absent"`のような文字列へ整形して詰める。単一インターフェースの
  場合は従来通り生の状態文字列そのままで、既存のログ・テストとの後方互換を保った)。
- `get_status()`の戻り値は既存キー(`iface`/`vpn_state`/`vpn_connected`)を
  維持したまま`interfaces: dict[str,str]`を追加した(削除・リネームすると
  `tray_app.TrayApp._on_show_detail`とCLIの`status`表示がKeyErrorで壊れるため。
  実際に`get_status()`の戻り値をそのまま両消費者へ通す統合テストを追加して
  固定化した — `tests/test_tray_app.py::ShowDetailIntegrationTest`、
  `tests/test_cli.py::test_status_command_shows_all_interfaces_when_multiple_configured`)。
- `policy="required"`時、requiredでないインターフェースが生きていても武装時に
  そのインターフェースへの`allow out`ルールは維持する(削除しない)。理由:
  それらも依然として暗号化されたVPNトンネルであり、このツールが遮断すべき
  「生の回線」ではないため。これは意図的な設計判断であり、バグではない。

**武装/解除の実機検証は未実施**(ROADMAP.mdのルール5により、実際に`ufw`を
実行する検証はこのセッションでは行っていない)。`ufw delete allow out on lo
comment loki-killswitch`が実際にルールへマッチして削除できることは、
`ufw.common.UFWRule.match()`(exact match時にcomment込みで比較しrc=0を返す)
と`ufw.backend_iptables`の`files`辞書(書き込み先パス)をソースコードレベルで
読んで確認した(このソースコード読解の詳細はコミット履歴のT1-2/T2-2参照)。
初めて実機(root権限・systemd経由)でインストールする際は、まず
`sudo loki-killswitch run --dry-run`で適用予定コマンドを確認し、
その後に実際の`sudo systemctl start loki-killswitch`を試すこと。

## バグ修正(2026-08-07、advisor指摘によるPhase3/4完了後レビュー)

### `restore-firewall`のmarker無し復旧が、config変更後に実ルールを消し漏らす欠陥

`FirewallController.force_release_without_marker()`は、以前は現在の
`config.json`から`_build_allow_rule_specs()`で逆算したルール仕様を`ufw
delete <仕様>`していた。これは「武装した時点のconfig」と「`restore-firewall`
を実行する時点のconfig」が同じであることが前提になっていた。

具体的な事故シナリオ: `vpn.interfaces: ["wg0", "tun0"]`で武装中にデーモンが
marker書き込み前にクラッシュし、その後ユーザーが(何らかの理由で)
configを`["wg0"]`に編集してから`restore-firewall`を実行すると、
`allow out on tun0 comment loki-killswitch`ルールが逆算対象から漏れ、
ufwに永久に残ってしまう(タグは付いているが、それを掃除する手段が
無くなる)。

修正: `_delete_by_tag()`を新設し、`ufw status numbered`の実ルールをそのまま
数え上げて`loki-killswitch`タグが付いた行を(configの内容に関係なく)
番号ベースで削除するようにした。番号は削除するたびに後続がズレるため、
必ず大きい番号から順に処理する。`ufw delete <番号>`は(仕様ベースの
`ufw delete <ルール仕様>`と異なり)デフォルトで確認プロンプトを出すため、
`--force`を付与する(`ufw.frontend.UFWFrontend.delete_rule`のソースコードで
確認済み)。

`status numbered`の問い合わせ自体は読み取り専用のため、`is_active()`と同様に
`dry_run=True`でも実行する(そうしないとプレビューが実態と無関係なconfig
逆算値になってしまうため)。実際に消えるのは`self._run()`が`dry_run=True`の
とき内部でスキップする`delete`コマンドのみで、問い合わせ自体は状態を変更しない。

**2件目の修正(同日、advisorの再レビューで追加指摘)**: 武装されていない
健全な状態で`restore-firewall`を念のため実行しただけのケースでも、旧実装は
`_delete_by_tag()`が0件しか消さなかった場合でも無条件で
`ufw default allow outgoing`を実行していた。これはLoki Protectionの
default-deny-egressやユーザー自身が設定した既存のポリシーを不必要に緩めて
しまう。修正: `_delete_by_tag()`が返した`cmds`が空(=タグ付きルールが
1つも無い=復旧すべき武装痕跡が無い)のときは、デフォルトポリシーの変更自体を
スキップするようにした。

回帰テスト: `tests/test_firewall.py::FirewallControllerTest::
test_force_release_deletes_by_tag_even_when_config_interfaces_changed`
(configからtun0が消えた状態でもwg0/tun0両方のタグ付きルールを削除できることを固定化)、
`test_force_release_dry_run_queries_status_but_never_deletes`
(dry_runでもstatus numberedは呼ぶが実削除コマンドは発行しないことを固定化)、
`test_force_release_does_not_touch_policy_when_no_tagged_rules_exist`
(タグ付きルールが0件のときデフォルトポリシーへ触らないことを固定化)。

**未検証の前提(次回実機検証時に確認すること)**: `ufw status numbered`の
出力パース(`_delete_by_tag`)は、タグ(コメント)が番号`[ N]`と同じ行に
乗っていることを前提にしている。非常に長いルール行でufwが折り返し表示する
ケースがあるかどうかはsudo権限が無い本セッションでは確認できていない。

## 未決定事項(実装前に判断が必要)

- 対応するVPN実装(WireGuard/OpenVPN)によってインターフェース名の慣習が異なる
  (`wg0`, `tun0`等)。**方針: 自動検出はせず、設定ファイルでの明示指定のみとする**
  (誤検出して「守られていないのに守られていると誤認する」方が、明示指定を
  要求するより危険なため)。T1-1で確定。
