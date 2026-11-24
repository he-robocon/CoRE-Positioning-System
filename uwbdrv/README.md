# uwbdrv — Stamp UWB（QM33120W）・DW3000 の自作ドライバ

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
設定されるレジスタ値、受信・遅延送信の流れを確認します（DW3000 と QM33 の両方、60項目）。
**モックは実チップの動作を再現するものではない**ので、実機での確認は別途必要です。

## チップの種類（DW3000 と QM33）
Stamp UWB の QM33120W は **DEV_ID 0xDECA0314**（Qorvo の SDK では QM33120 = DW3720 系）。
DW3000（0xDECA0302 / 0xDECA0312）とはレジスタの場所と一部の設定値が違うので、`dw3k_init` が DEV_ID を見て
`d->qm33` と `d->r`（場所の表）を決める。どちらでもない DEV_ID は DW3000 として扱う。

| 違い | DW3000 | QM33（DW3720） |
|---|---|---|
| TX_FCTRL / DX_TIME | 0x00:0x24 / 0x00:0x2C | 0x00:0x20 / 0x00:0x28 |
| RX_TIME / TX_TIME | 0x00:0x64 / 0x00:0x74 | 0x00:0x60 / 0x00:0x70 |
| TX_ANTD | 0x01:0x04 | 0x00:0x7C（0x01:0x04 は TX_POWER） |
| CHAN_CTRL | 0x01:0x14 | 0x01:0x08 |
| DGC_LUT_0 / DGC_DBG | 0x03:0x38 / 0x03:0x60 | 0x03:0x2C / 0x03:0x54（DGC_CFG2 0x03:0x24 が増える） |
| OTP_CFG の kick | LDO 7・BIAS 8・DGC 6・OPS 10（選択 11〜） | LDO 9・BIAS 10・DGC 8・OPS 11（選択 12〜） |
| RF_TX_CTRL_2（ch9） | 0x1C010034 | 0x1C020034 |
| DTUNE3 | 0xAF5F35CC | 0xAF5F584C |
| DGC の表・DGC_CFG0/1 | 0x2A8FE… / 0x10000240・0x1B6DA489 | 0x5407E… / 0x240・0x1A491248（＋CFG2 0x2DB248DB） |
| 初期化 | OTP のバイアス値を BIAS_CTRL に書く | kick だけ。TX_CTRL_LO = 0x040E0763 を書く |
| IP_DIAG_1（受信電力） | 17bit | 20bit |

根拠は Qorvo の DW3_QM33 SDK のレジスタ定義（`dw3720_deca_regs.h` / `dw3720_deca_vals.h` /
`dw3720_device.c`、公開されているミラーで確認。リポジトリには含めない）。

**QM33 で SDK がしていて、このドライバがしていないこと**（「最小の修正」で見送った。今のところ PLL のロックと
受信機の校正は通り、送信もできている）: VDDDIG（内部電源）の設定、温度を使った PLL の校正、イコライザの有効化、
PLL_COMMON、AGC の停止、ADC オフセットの校正、FINE_PLEN の設定。受信の感度・距離の精度に影響する可能性があるので、
2台目以降で受信を確かめるときに比べる。

## 根拠と注意
- 初期化手順・レジスタ定義・推奨値は、DW3000 User Manual と、実機で動作実績のある
  オープンソースの Rust ドライバ dw3000-ng（BSD-3-Clause、`NOTICE` 参照）を突き合わせて C で書き直したものです。
- **QM33120W の実機（Tab5、2026-11-24）**: 初期化・PLL・受信機の校正・遅延送信（20Hz、late 0）を確認。
  Tab5 2台で、Anchor パケットの受信（約20Hz、エラー 0）も確認。距離・時刻の精度はまだ。次の点も実機で確かめる必要があります。
  - OTP に校正値が書かれているか（`uwb-probe init` で表示される。Tab5 では XTAL=0x00 で、既定値 0x2E を使っている）
  - 受信電力の式（DW3000 の A=121.7 をそのまま使っている）
  - 送信電力は電源投入時の既定値のまま（約15mの距離なら足りる見込み）
- 遅延送信の分解能は 512tick（約8ns）。`dw3k_tx_delayed()` に渡した時刻の下位9bitは切り捨てられ、
  実際の送信タイムスタンプは `(at & ~0x1FF) + 送信アンテナ遅延` になります。
