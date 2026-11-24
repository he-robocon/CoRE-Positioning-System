# 作業の仕様書（Claude Code 向け）

1ファイル = 1作業。Claude Code にはこう頼む:

```
docs/tasks/T01-rpi-setup.md を読んで実装して。終わったら ./scripts/test_all.sh を通してコミットして。
```

共通のルールは `CLAUDE.md`。各仕様書の「完了条件」をすべて満たしたら完了。
仕様にない判断が必要になったら、勝手に決めずに質問する（特に「決まっていること」に関わる変更）。

| # | 作業 | 実機 | 大きさ | 優先 |
|---|---|---|---|---|
| T01 | [RPi のセットアップスクリプト](T01-rpi-setup.md) | 不要 | 小 | ★★★ |
| T02 | [10台・20Hz の負荷試験とサーバの高速化](T02-load-test.md) | 不要 | 中 | ★★★ |
| T03 | [測位計算の調整（Anchor 4台で RMS 10cm 未満）](T03-solver-tuning.md) | 不要 | 中〜大 | ★★ |
| T04 | [動いている Tag の評価ツール](T04-dynamic-eval.md) | 不要 | 中 | ★★ |
| T05 | [コンソール・ログの英語化](T05-english-console.md) | 不要 | 小 | ★ |
| T06 | [CI（GitHub Actions）](T06-ci.md) | 不要 | 小 | ★ |
| T07 | [外部ツール向け API 仕様書とサンプル](T07-api-doc.md) | 不要 | 小 | ★ |
| T08 | [実機の確認結果をドライバ・ファームに反映](T08-hw-feedback.md) | **必要** | 不明 | 実機のあと |

おすすめの順番: T01 → T02 → T05 → T06 → T03 → T04 → T07。T08 は実機の確認（`fieldtest/BRINGUP_CHECKLIST.md`）のあと。
