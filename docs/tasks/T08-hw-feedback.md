# T08 実機の確認結果をドライバ・ファームに反映（実機が必要）

## 目的
`fieldtest/BRINGUP_CHECKLIST.md` の記録表と、そのとき出たログを使って、実機で未確認だった値を直す。

## 入力（ユーザーが用意する）
- 記録表を埋めたもの（DEV_ID、OTP、PGF、クロックのずれ、距離ごとの受信電力、rx−fp）
- `uwb-probe check` の出力全文、Tab5 の起動ログ（`idf.py monitor`）
- 問題があった場合は、その現象と再現手順

## 直す可能性がある所
| 確認したこと | 直す所 |
|---|---|
| DEV_ID の model が 0x03 以外 | `uwbdrv/dw3k.c` の型番チェック、`rpi-tagd/src/check_eval.c` / `probe.c` の判定 |
| OTP が空 | `dw3k_init()` の既定値（LDO / BIAS / XTAL） |
| 受信電力が距離と合わない | `dw3k_rx_read()` の電力の式（A=121.7、DGC の扱い）。1/3/10m の値から係数を決める |
| rx−fp が見通しでも大きい | 電力の式、またはサーバの `nlos_db_threshold` |
| クロックのずれが大きい | XTAL トリムの既定値 |
| 実際の配線 | Tab5 の Kconfig 既定値、`uwb-tagd.conf.example`、README の配線表 |
| 送信電力 | `dw3k_configure()` の TX_POWER（法令の範囲で。値の根拠をコメントに書く） |

## 進め方
1. 記録表とログから、直す点を一覧にして **ユーザーに確認してから** 直す
2. モックテスト（`uwbdrv/test/`）に、実機で得た値を使うテストを追加する
3. `CLAUDE.md` の「実機の状況」と `fieldtest/BRINGUP_CHECKLIST.md` の合格の目安を更新する

## 完了条件
- 実機で `uwb-probe check 30 4` が FAIL 0
- `./scripts/test_all.sh` が通る
