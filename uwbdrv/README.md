# uwbdrv — Stamp UWB（QM33120W / DW3000系）の自作ドライバ

このプロジェクトで必要な機能だけを持つ、小さな C のドライバです（`dw3k.c` 約400行）。
プラットフォーム依存の部分（SPI・待ち時間）はコールバックで渡すので、
Raspberry Pi（spidev）と Tab5（ESP-IDF）で同じコードを使えます。

## できること
| 機能 | 関数 |
|---|---|
| 初期化（OTPからLDO・バイアス・水晶トリム・PLLコードを読み込む） | `dw3k_init` |
| PHY設定（PLL校正・DGC・受信機（PGF）校正を含む） | `dw3k_configure` |
| アンテナ遅延 | `dw3k_set_antenna_delay` |
| 常時受信、フレーム・受信タイムスタンプ・受信電力の読み出し | `dw3k_rx_enable`, `dw3k_rx_read` |
| 遅延送信（Anchor用）、送信タイムスタンプ | `dw3k_tx_prepare`, `dw3k_tx_delayed`, `dw3k_tx_done` |
| IRQピンに出す要因、状態の読み書き | `dw3k_set_irq_mask`, `dw3k_status`, `dw3k_clear_status` |

既定の PHY 設定（`DW3K_CONFIG_DEFAULT`）は packet-spec の 1章と同じです：
Ch9、プリアンブルコード9、プリアンブル長128、PAC8、6.8Mbps、SFD 4z（8シンボル）、STSなし。

## 使い方（概略）
```c
dw3k_hal_t hal = { .ctx = my, .xfer = my_xfer, .set_fast = my_set_fast, .delay_us = my_delay };
dw3k_t dw;
/* RSTn を Low → 解放 してから */
dw3k_init(&dw, &hal);
dw3k_config_t cfg = DW3K_CONFIG_DEFAULT;
dw3k_configure(&dw, &cfg);
dw3k_set_antenna_delay(&dw, 16385, 16385);
dw3k_set_irq_mask(&dw, DW3K_ST_RXFCG | DW3K_ST_RX_ERR);
dw3k_rx_enable(&dw);
/* IRQ が来たら */
int n = dw3k_rx_read(&dw, buf, sizeof buf, &rx_ts, &diag);
if (n > 0) dw3k_rx_enable(&dw);
```
`xfer` は「ヘッダ（1〜2B）を送ってから、データを len バイト書く／読む」を1回のCSで行う関数です。

## テスト（実機なし）
```bash
make test
```
SPIレジスタ空間を真似るモック（`test/mock_chip.c`）に対して、SPIヘッダの形式、初期化・設定の手順、
設定されるレジスタ値、受信・遅延送信の流れを確認します（38項目）。
**モックは実チップの動作を再現するものではない**ので、実機での確認は別途必要です。

## 根拠と注意
- 初期化手順・レジスタ定義・推奨値は、DW3000 User Manual と、実機で動作実績のある
  オープンソースの Rust ドライバ dw3000-ng（BSD-3-Clause、`NOTICE` 参照）を突き合わせて C で書き直したものです。
- **QM33120W での実機確認はまだです。** 特に次の点は実機で確かめる必要があります。
  - DEV_ID の MODEL（DW3000 は 0x03。QM33 で違う値でも初期化は続ける）
  - OTP に校正値が書かれているか（`uwb-probe init` で表示される）
  - 受信電力の式（DW3000 の A=121.7 をそのまま使っている）
  - 送信電力は電源投入時の既定値のまま（約15mの距離なら足りる見込み）
- 遅延送信の分解能は 512tick（約8ns）。`dw3k_tx_delayed()` に渡した時刻の下位9bitは切り捨てられ、
  実際の送信タイムスタンプは `(at & ~0x1FF) + 送信アンテナ遅延` になります。
