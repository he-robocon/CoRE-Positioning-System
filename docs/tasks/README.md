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

## 状況（2026-12-02）
| # | 状況 |
|---|---|
| T01 | **できた**: `rpi-tagd/setup/{setup.sh,set-role.sh}`（`test_setup.sh`）。実機の RPi での確認は未 |
| T02 | **できた**: `server/bench.py`。高速化は不要だった（実時間の 12 倍速。UDP 10 倍速で p99 4 ms）。`server/README.md` |
| T03 | **目標を満たしている**: `simulator/tune.py`（5 seed、`test_all.sh` で確認）。測位の計算は変えていない。`simulator/README.md` |
| T04 | **できた**: `fieldtest/evaluate_path.py` |
| T05 | **できた**: `scripts/check_english.py`（`test_all.sh` で確認）。校正ページに出す文は日本語のまま（`# ja:` の印） |
| T06 | **ファイルはできた**: `.github/workflows/`。GitHub に push して緑になるかは未確認 |
| T07 | **できた**（形は違う）: `docs/API.md`、`server/examples/robots_client.py`、`server/robots_frame.schema.json`。仕様書の `server/API.md` ではなく `docs/API.md` |
| T08 | **未**（実機が必要） |
| 全体 | **実機なしで全体が動く**: `scripts/run_system.py demo`、`server/test_system.py`。`docs/OPERATION.md` |

おすすめの順番: T01 → T02 → T05 → T06 → T03 → T04 → T07。T08 は実機の確認（`fieldtest/BRINGUP_CHECKLIST.md`）のあと。
