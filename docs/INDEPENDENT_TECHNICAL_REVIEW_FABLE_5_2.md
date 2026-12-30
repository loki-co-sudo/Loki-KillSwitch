# Loki KillSwitch 独立技術レビュー（Fable 5.2）

> **この文書の位置づけ**: 独立レビュアーによる**改善提案**であり、確定した実装指示ではない。
> 採否・優先順位はオーナーが決める。採用する項目は「実装手順」を 1 項目 = 1 タスクとして切り出せる粒度で書いてある。
> 今回のレビューではコード・設定・テスト・実機の状態を一切変更していない（追加したのは本書のみ）。
>
> **実装する人への前提（必読）**: `~/projects/Loki-KillSwitch` は editable install で root の常駐サービスが直接読む
> **稼働側の作業ツリー**である。ここでブランチ切替・コミット・pull などファイルを変える操作をしない。
> 開発は別の `git worktree`（例: `~/projects/.worktrees/`）で行い、テストは dry-run またはモックで実行する。
> 実機への反映（サービス再起動、UFW 変更）はオーナーの明示的な承認を得てから行う。

## 1. レビュー概要

- レビュー日: 2026-11-10
- レビュアー: Claude Fable 5.2（独立技術レビュー。コード変更なし、実機の UFW・systemd には触れていない）
- 結論の要約:
  - UFW 状態の所有範囲を明確にした設計（自分のルールだけをタグと仕様で管理、ポリシーは変更前の値を記録して戻す、Protection の default-deny と競合するときは武装しない）は、同種の自作ツールとして手堅い。テスト 109 件 pass。
  - **武装に失敗・スキップしても「遮断しました」と通知し、内部フラグも武装済みになる**。利用者が保護されていると誤認する。
  - VPN インターフェースの判定が `operstate == "up"` の完全一致で、`unknown` を切断扱いにする。tun / WireGuard 系のインターフェースは `unknown` を返すことがあり、**常時遮断になる可能性**がある（実機の VPN 接続中の値は未確認）。
  - サービス停止（SIGTERM）で遮断を解除する設計になっている。意図した挙動かどうかを文書に明記する必要がある。

## 2. 対象ブランチ・コミット・確認範囲

| 項目 | 値 |
|---|---|
| リモート | `https://github.com/loki-co-sudo/Loki-KillSwitch.git`（PRIVATE） |
| デフォルトブランチ | `master` |
| レビュー対象コミット | `b17fc3fc9b7cc1babc56fdab963d3c8875a1dd27`（2026-08-12、`origin/master` の先頭） |
| ローカルとの差分 | ローカル `master` は 2 コミット先行（`CLAUDE.md` → `AGENTS.md` の名称変更と参照修正のみ、未 push）。実装コードに差は無い |

- 精読: `loki_killswitch/daemon.py`（全体）、`firewall.py`（1〜260 行）、`vpn_monitor.py`（1〜80 行と状態遷移部分）
- 構造確認: `tests/test_daemon.py`（テスト名と対象）、`systemd/loki-killswitch.service`（再起動設定）、ファイル構成
- 実行した検証: `python3 -m pytest -q` → **109 passed**（稼働側ツリーで読み取りのみ実行。`-p no:cacheprovider` でキャッシュを書かない）
- 環境の事実確認: このマシンの `/sys/class/net/*/operstate` に `unknown` を返すインターフェースが 1 つある（`lo`）。VPN インターフェースはレビュー時点で存在しなかった
- 実行していない検証: root での実行、実機 UFW への適用、VPN 接続・切断時の動作、`firewall.py` 260 行以降・`tray_app.py`・`notify.py`・`config.py` の精読

## 3. プロジェクトの目的と現状

VPN インターフェースの死活を監視し、切断を検知したら UFW で VPN 以外の outbound を遮断する（武装）、復旧したら解除するデーモン。
CLI（`status` / `disarm` / `restore-firewall`）、トレイアプリ、イベント出力（既定 OFF）を持つ。

| 区分 | 内容 |
|---|---|
| 実装済み | 非対称デバウンス付き VPN 監視、複数インターフェースとフェイルオーバーポリシー、武装/解除、marker による状態保持、marker 無しからのタグ基準の復旧、Protection の default-deny 検出時のスキップ、通知、イベント出力 |
| 未実装 | systemd watchdog（`Type=notify` への移行。ユニットファイルに「保留」と記載）、Protection との統合テスト、CI |
| 2026-08-12 以降 | 機能コミットなし |

## 4. 技術的な強み（変更不要と判断した部分）

1. **UFW 状態の所有範囲が明確**。許可ルールは `comment loki-killswitch` でタグ付けし、削除は適用時の正確な仕様で行う。default ポリシーは変更前の値を marker に記録して戻す。ファイル全体のバックアップ/復元を避けた理由が docstring に書かれている。**Loki Protection の default-deny 復元（ファイル全体の書き戻し）より安全な方式**であり、Protection 側をこちらに揃えることを別途提案している。
2. **Protection の default-deny が適用済みなら武装しない**。ポリシーの奪い合いを避ける判断として妥当。
3. **非対称デバウンス**（切断は即時、復旧は 3 回連続確認）。フラッピングでルールが増殖する事故を防ぐ。
4. **シグナルハンドラはフラグを立てるだけ**で、UFW 操作はメインスレッドの `stop()` が行う。`stop()` は `_stopped` フラグで多重実行を防ぐ（Loki Protection の `master` にある「シグナル経由だと後始末が飛ぶ」不具合は、こちらには無い）。
5. **停止後の遅延コールバックで再武装しない**（`_on_vpn_change` 冒頭の `_stop_event` 確認）。
6. **`_armed_by_me` による解除範囲の限定**。他インスタンスや過去の実行が残した marker を、停止時に勝手に解除しない。
7. **marker 無しの復旧で、タグ付きルールが 1 つも無ければポリシーを変えない**。健全な状態での `restore-firewall` が他ツールの設定を緩めない。

## 5. 重大な懸念事項

| ID | 重要度 | 要約 | 根拠の種類 |
|---|---|---|---|
| K1 | High | 武装に失敗・スキップしても「遮断しました」と通知し、武装済みとして扱う | コード読解 |
| K2 | Medium（要実機確認） | `operstate` が `unknown` の VPN インターフェースを切断扱いにする | コード読解 + 環境の事実 |
| K3 | Medium | 停止（SIGTERM）で遮断を解除する。意図の明記が無い | コード読解 |
| K4 | Medium | CI が無い。Protection との統合テストが無い | 事実 |

## 6. 改善推奨事項

共通の完了条件: worktree で `python3 -m pytest -q` が全件 pass。テストは `dry_run=True`、一時ディレクトリの `backup_dir` と `sys_class_net`、`subprocess.run` のモックのいずれかで行い、**実機の `ufw` を呼ばない**。挙動を変えたら同じコミットで `README.md` を更新する。

### K1（High）武装の成否を確認してから通知・状態更新する

- **指摘内容**: `KillSwitchDaemon._on_vpn_change`（`loki_killswitch/daemon.py`）の切断分岐は、`self._firewall.apply_lockdown()` の結果を見ずに、`self._armed_by_me = True`、Critical 通知「VPN切断を検知したため、VPN以外の通信を遮断しました」、`lockdown_applied` イベント出力を行う。
- **根拠**: `apply_lockdown()`（`firewall.py`）は次の場合に**武装せず**空リストまたはコマンド列を返す。
  - Protection の default-deny marker が存在する → 警告ログのみで `return []`
  - UFW が有効化されていない → 警告ログのみで `return []`
  - default outbound ポリシーを取得できない → `return []`
  - UFW コマンドの一部が失敗 → ロールバックして `return cmds`（marker は書かれない）
  いずれの場合も、呼び出し元は区別できない。
- **想定される影響**: VPN が切れて通信が素通しになっているのに、「遮断しました」という通知が出る。キルスイッチとして最も避けるべき誤認である。UFW が無効な環境、Protection の default-deny を併用している環境、UFW コマンドが失敗した場合に成立する。加えて、`_armed_by_me` が実態と食い違う（停止時に `release_lockdown()` を呼ぶが、marker が無いため何も起きず、実害は無い）。
- **変更対象**: `loki_killswitch/daemon.py`、`tests/test_daemon.py`、`README.md`
- **実装手順**:
  1. `_on_vpn_change` の切断分岐を次の順に変える。
     ```python
     self._firewall.apply_lockdown()
     armed = self._dry_run or self._firewall.is_armed()
     self._armed_by_me = armed
     if armed:
         # 既存の「作動」通知と lockdown_applied イベント
     else:
         self._log_warning("VPN切断を検知しましたが、ロックダウンを適用できませんでした。")
         self._notifier.notify(
             "⚠ Loki KillSwitch 武装失敗",
             "VPN切断を検知しましたが、通信を遮断できませんでした。ログを確認してください。",
             urgency="critical",
         )
         self._export_event("lockdown_failed", "critical", raw_state)
     ```
  2. `dry_run` では marker を書かないため `is_armed()` は常に `False` になる。上記のとおり `dry_run` のときは成功扱いにする（現行の dry-run 表示を変えないため）。
  3. 武装済みの状態で再度切断を検知した場合（`apply_lockdown` が「既に武装済み」で `[]` を返す）は、`is_armed()` が `True` のため成功扱いになる。既存テスト（再適用されないことの確認）と整合する。
  4. `event_export.py` が受け付けるイベント種別に制限がある場合は `lockdown_failed` を追加する（未確認。制限が無ければ変更不要）。
  5. README の状態一覧表に「武装失敗」の行を追加し、原因ごとの対処（UFW を有効化する、Protection の default-deny と併用している、`journalctl -u loki-killswitch` で UFW のエラーを見る）を書く。
- **追加するテスト**（`tests/test_daemon.py`）:
  - `FirewallController.is_active` が `False` を返すようモックした状態で切断を通知 → `_armed_by_me` が `False`、通知のタイトルに「武装失敗」を含む、`lockdown_applied` が出力されない。
  - Protection の marker パスに一時ファイルを置いた状態で切断 → 同上。
  - `_run` が `False` を返す（UFW コマンド失敗）状態で切断 → 同上。
  - 正常に武装できた場合 → 従来どおり「作動」通知（既存テストが維持されること）。
  - `dry_run=True` → 「作動」通知（現行どおり）。
- **受入条件**: 上記テスト pass、既存 109 件 pass。
- **追加検証の必要性**: トレイアプリ（`tray_app.py`）の表示。`get_status()` は marker の有無で `armed` を返すため、武装失敗時は既に「未武装 + VPN 未接続」（最も危険な組み合わせ）として表示されるはずだが、未確認。

### K2（Medium、要実機確認）`operstate` が `unknown` の場合の扱いを決める

- **指摘内容**: `get_interface_state`（`loki_killswitch/vpn_monitor.py`）は `operstate` の内容が `"up"` のときだけ `UP`、それ以外はすべて `DOWN` を返す。
- **背景**: Linux の仮想インターフェースには、リンク状態を報告せず `operstate` が `unknown` になるものがある（このマシンでも `lo` が `unknown`）。OpenVPN の `tun0` や WireGuard の `wg0` も、ドライバとカーネルの版によって `unknown` を返すことがある。
- **想定される影響**: VPN 接続中の `operstate` が `unknown` の環境では、デーモンは「常に切断」と判断し、起動直後から遮断したままになる（allow ルールに VPN インターフェースが含まれるため VPN 経由の通信は通るが、「解除」は永久に起きず、状態表示も常に武装中になる）。**オーナーの環境で実際にどうなっているかは未確認**。INC-20260919-001 の記録では VPN 切断時に武装が起きているため、少なくとも当時の環境では `up` と `unknown` 以外の遷移が観測できていたと推測されるが、推測である。
- **最初に行う確認（コード変更の前に。オーナーまたは承認を得たエージェントが実行）**:
  ```bash
  # VPN 接続中と切断後のそれぞれで実行し、値を記録する
  cat /sys/class/net/tun0/operstate    # インターフェース名は config の vpn.interfaces に合わせる
  cat /sys/class/net/tun0/carrier
  ip -o link show tun0
  ```
- **確認結果ごとの方針**:
  - 接続中が `up` → 変更不要。README の「前提」に「`operstate` が `up` になるインターフェースが対象」と 1 行書き、本項目を閉じる。
  - 接続中が `unknown` → 次の実装を行う。
- **実装手順**（`unknown` だった場合）:
  1. 設定キー `vpn.treat_unknown_as_up`（既定 `false`）を `config.py` の既定値と `config/` の例に追加する。既定を `false` にするのは、fail-closed（不明なら遮断）を維持するため。
  2. `get_interface_state` に `treat_unknown_as_up: bool = False` を追加し、`state == "unknown"` かつこの値が真のとき、`carrier` ファイルを読み、内容が `"1"` なら `UP`、それ以外（読めない場合を含む）は `DOWN` を返す。
  3. `InterfaceState` に `UNKNOWN = "unknown"` を追加し、ログと `status` の生状態表示では `unknown` をそのまま見せる（`down` と区別できるようにする）。接続判定（`evaluate_connected`）は上記 2 の結果で行う。
  4. `VpnMonitor` と `get_status` の両方に設定値を渡す（片方だけだとデーモンと CLI / トレイの表示が食い違う）。
- **追加するテスト**: 一時ディレクトリの `sys_class_net` に `operstate` = `unknown`、`carrier` = `1` を置く → 設定 `true` で `UP`、`false` で `DOWN`。`carrier` = `0` → 設定に関わらず `DOWN`。`carrier` ファイルなし → `DOWN`。`get_status` と `VpnMonitor` が同じ判定になること。
- **受入条件**: テスト pass。README に確認コマンドと設定の説明がある。

### K3（Medium）停止時に遮断を解除する挙動を明記し、選べるようにする

- **指摘内容**: `stop()` は、このインスタンスが武装した場合に `release_lockdown()` を呼ぶ。`systemctl stop` / `restart`、シャットダウン、パッケージ更新に伴う再起動のいずれでも、VPN が切れたまま遮断が解除される。一方、SIGKILL やクラッシュでは解除されず、遮断が残る（fail-closed）。
- **想定される影響**: 「VPN が切れている間は絶対に通信させない」ことを期待する利用者にとって、サービス再起動の数秒間が素通しになる。逆に、停止しても遮断が残る設計だと「止めたのにネットが繋がらない」ことになる。どちらを取るかは利用目的次第で、現状はコード上のコメントにも README にも理由の記載を確認できなかった（README 全文は未読のため、記載済みであれば本項目は文書の所在確認だけでよい）。
- **推奨する改善方針**: 既定は現行どおり（停止時に解除）とし、設定で選べるようにする。
- **実装手順**:
  1. 設定キー `release_on_stop`（既定 `true`）を追加する。
  2. `stop()` の解除部分を `if self._armed_by_me and self._config.get("release_on_stop", True):` にする。`false` の場合は「武装状態を維持したまま停止します。解除するには `loki-killswitch disarm`」とログに出す。
  3. README に「停止時の挙動」の節を作り、2 つのモードの違い、クラッシュ時は常に遮断が残ること、復旧コマンドを書く。
- **追加するテスト**: `release_on_stop=false` で武装後に `stop()` → marker が残る。`true`（既定）→ 従来どおり解除（既存テスト）。
- **受入条件**: テスト pass。README に節がある。

### K4（Medium）CI と、Protection との統合テスト

- **CI**: `.github/workflows/ci.yml` を追加（`ubuntu-latest`、`pip install -r requirements.txt pytest`、`python -m pytest -q`）。テストは UFW を呼ばないため、ランナー上で動く想定（本レビューでは非 root で 109 件 pass を確認済み）。Actions の利用枠はオーナー判断。
- **統合テスト**（INC-20260919-001 の恒久対策の未完了分）: UFW の偽実装（ルール一覧と default ポリシーをメモリに持ち、`ufw` の引数列を解釈するクラス）を `tests/` に作り、`FirewallController._run` と状態取得をそれに向ける。次の順序で最終状態が初期状態と一致することを確認する。
  1. KillSwitch 武装 → KillSwitch 解除
  2. KillSwitch 武装 → （他ツール役が allow ルールを 1 つ追加）→ KillSwitch 解除 → 他ツールのルールが残っている
  3. 武装 → marker を削除 → `force_release_without_marker` → タグ付きルールが消え、他ツールのルールが残る
  Protection 側のコードは import しない（リポジトリ間の結合を避ける）。Protection の動作は「コマンド列」として手で書いて再現する。
- **受入条件**: 3 シナリオのテストが pass。

### K5（Low）systemd watchdog

- **根拠**: `systemd/loki-killswitch.service` は `Type=simple` + `Restart=always`。ユニットファイルのコメントで `Type=notify` + `WatchdogSec` への移行は「保留」とされている。
- **判断**: 監視スレッドがハングした場合（プロセスは生きているが切断を検知しない）を検出できない。Loki Protection には `sd_watchdog.py` の実装がある。**同じ仕組みを移植する価値はあるが、優先度は K1〜K3 の後**。移植する場合は、メインループではなく**監視スレッドが最後にサンプルした時刻**を見て `WATCHDOG=1` を送ること（メインループだけ生きていても意味が無いため）。

### K6（Low）marker と PID ファイルの権限

- **根拠**: marker と PID ファイルは `0644`（非 root のトレイから読むため。理由コメントあり）。内容は武装時刻・ルール仕様・元のポリシー・PID で、秘密情報は含まない。
- **判断**: **このままでよい**。`allowed_exceptions` に内部ネットワークの IP を書いた場合、それがローカルの他ユーザーに読める点だけ README に 1 行あれば十分。

## 7. 優先順位付きの改善ロードマップ

| 順 | 項目 | 規模 | 備考 |
|---|---|---|---|
| 1 | K1 武装成否の確認 | 小（1 関数 + テスト） | 最優先。誤った安心を与えない |
| 2 | K2 の実機確認（コマンド 3 つ） | 極小 | 結果次第で実装の要否が決まる |
| 3 | K3 停止時の挙動の明記 | 小 | 文書だけでも先に行う |
| 4 | K4 CI + 統合テスト | 中 | |
| 5 | K5 watchdog | 中 | |

## 8. 推奨するテスト・検証方法

- 単体: 各項目の「追加するテスト」。**通知の文面と、出力されたイベント種別を直接 assert する**（「例外が出ない」だけの確認にしない）。
- 実機（オーナー承認のうえ）: (a) UFW を無効にした状態で VPN を切り、「武装失敗」通知が出ること（K1）。(b) VPN 接続中・切断後の `operstate`（K2）。(c) 武装中に `systemctl restart loki-killswitch` を行い、解除・再武装の間隔をログで確認する（K3）。

## 9. 未確認・未検証の事項

- オーナー環境の VPN インターフェースの `operstate`（K2）。
- `firewall.py` 260 行以降（`_delete_by_tag` の後半、`_get_default_outgoing_policy`、marker の読み書き、`_rollback_partial`）、`tray_app.py`、`notify.py`、`config.py`、`cli.py`、`event_export.py` の精読。
- README 全文（K3 の記載有無）。
- 実機での武装・解除、Protection との同時稼働。INC-20260919-001 の根本原因は仮説のままであり、本レビューで新しい証拠は得ていない。
- IPv6 の扱い（UFW の IPv6 設定が無効な環境で、IPv6 の outbound が遮断対象になるか）。**キルスイッチとして重要な確認点**だが、今回は検証していない。`/etc/default/ufw` の `IPV6=yes` を前提にしているかを README で明示することを推奨する。
- DNS 漏れ（VPN 切断〜武装までの間、および `allowed_exceptions` に DNS を入れた場合）。設計上の「正直な前提」が ROADMAP にあるとのことだが、未読。

## 10. 総合評価

| 観点 | 評価 | 根拠 |
|---|---|---|
| アーキテクチャ | 良 | 監視・FW 制御・デーモンの分離、状態の所有範囲が明確 |
| 信頼性 | 可 | 停止・再入・遅延コールバックへの配慮は良い。武装失敗の扱い（K1）、ハング検出なし（K5） |
| セキュリティ | 良 | 入力はリスト引数、最小限の情報だけを世界読み取り可に |
| 利用者への伝達 | 要改善 | 失敗時に成功の通知が出る（K1） |
| テスト・CI | 可 | 109 件。CI なし、ツール間統合なし |

設計の質は高く、直すべき点は少ない。**K1 は 1 関数の修正で、効果が最も大きい**。
