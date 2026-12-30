# Loki KillSwitch

VPN の切断を検知して、通信を全て遮断するツール。このリポジトリは**公開**なので、秘密情報、実機の設定値、
未修正の弱点の具体的な突き方を、コード・文書・コミット文に書かない。

## 作業場所

`/usr/local/bin/loki-killswitch` は editable install で、`~/projects/Loki-KillSwitch` のコードを直接読む。
その作業ツリーでは、編集もファイルを変える git 操作もしない。開発は `~/projects/.worktrees/` の git worktree で行う
（worktree で `python3 -m pytest` を実行すれば、worktree 側のコードが読まれる）。

サービスの有効化・起動・停止、実機の UFW と設定の変更、インストールは、Hiro の明示的な承認を得てから行う
（設定を誤ると、この PC の通信が全て止まる。実機の現在の扱いは `~/projects/PROJECT_STATUS.md`）。

## 検証

```bash
python3 -m pytest tests/ -v
```

UFW を操作する変更は、先に `--dry-run` で確かめる。実機で確かめていない範囲は「未検証」と書く。

## 守ること

- UFW では、`comment loki-killswitch` の付いた自分のルールだけを操作する。常時の default-deny は Loki Protection の担当。
  Protection が default-deny-egress を適用済みのときは、武装しない（理由は `docs/HANDOFF.md`「Phase 0」）。
- 機能や挙動を変えたら、同じコミットで `README.md` を日本語で更新する。
- 検証が通ったら、commit と push まで行ってよい（止められた場合と、元に戻せない操作を含む場合を除く）。

## 記事化

機能が一区切りしたら、`~/projects/Loki-Saga` への記事化を提案してよい。このリポジトリは公開だが、記事には実装コードを載せず、
設計判断と学びに絞る。公開の可否は記事ごとにチャットで確認する（`Loki-Saga/AGENTS.md`）。
