/* dw3k ドライバのホスト上のテスト（モックチップを使う）
 *   make -C uwbdrv test
 */
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "../dw3k.h"
#include "../dw3k_regs.h"
#include "mock_chip.h"

static int fails = 0;
#define CHECK(cond, ...)                                    \
    do {                                                    \
        if (cond) { printf("  ok   "); }                    \
        else { printf("  FAIL "); fails++; }                \
        printf(__VA_ARGS__);                                \
        printf("\n");                                       \
    } while (0)

/* dw3000-ng の init_header と同じ式で作ったヘッダと一致するか */
static void test_header(void)
{
    printf("[SPIヘッダ]\n");
    struct { uint8_t file, sub, w, h0, h1; } cases[] = {
        { 0x00, 0x44, 0, 0x41, 0x10 },   /* SYS_STATUS 読み */
        { 0x00, 0x10, 1, 0xC0, 0x40 },   /* SYS_CFG 書き */
        { 0x0B, 0x08, 1, 0xD6, 0x20 },   /* OTP_CFG 書き */
        { 0x11, 0x1F, 0, 0x62, 0x7C },   /* BIAS_CTRL 読み */
        { 0x0E, 0x00, 0, 0x5C, 0x00 },   /* CIA_CONF 読み */
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        uint8_t h0 = (uint8_t)(((cases[i].w << 7) & 0x80) | 0x40 | ((cases[i].file << 1) & 0x3E) | ((cases[i].sub >> 6) & 1));
        uint8_t h1 = (uint8_t)(cases[i].sub << 2);
        CHECK(h0 == cases[i].h0 && h1 == cases[i].h1, "0x%02X:0x%02X %s -> %02X %02X", cases[i].file, cases[i].sub,
              cases[i].w ? "W" : "R", h0, h1);
    }
}

/* QM33120（DEV_ID 0xDECA0314）: DW3720 のレジスタ配置で読み書きすること。
 * 2026-11-24 の実機で、DW3000 の配置のまま DX_TIME を書いて遅延送信が半分の時間 late になった */
static void test_qm33(void)
{
    printf("[QM33120（DW3720 のレジスタ配置）]\n");
    mock_chip_t m;
    mock_init_qm33(&m);
    dw3k_hal_t hal = { .ctx = &m, .xfer = mock_xfer, .set_fast = mock_set_fast, .delay_us = mock_delay_us };
    dw3k_t d;
    int r = dw3k_init(&d, &hal);
    CHECK(r == DW3K_OK && d.dev_id == 0xDECA0314, "dw3k_init: %s (DEV_ID 0x%08x)", dw3k_strerror(r), d.dev_id);
    CHECK(dw3k_is_qm33(d.dev_id) && !dw3k_is_qm33(0xDECA0302) && !dw3k_is_qm33(0xDECA0312) && dw3k_is_qm33(0xDECA0304),
          "DEV_ID でチップを見分ける（0x0304 / 0x0314 は QM33）");
    CHECK((m.otp_cfg_written & (DW3K_Q_OTP_LDO_KICK | DW3K_Q_OTP_BIAS_KICK)) ==
              (DW3K_Q_OTP_LDO_KICK | DW3K_Q_OTP_BIAS_KICK),
          "OTP の LDO・BIAS の kick は QM33 のビット（9, 10）");
    CHECK(mock_get(&m, DW3K_Q_TX_CTRL_LO, 4) == DW3K_Q_TX_CTRL_LO_DEF, "TX_CTRL_LO = 0x040E0763（SDK の初期化と同じ）");

    dw3k_config_t cfg = DW3K_CONFIG_DEFAULT;
    r = dw3k_configure(&d, &cfg);
    CHECK(r == DW3K_OK, "dw3k_configure: %s", dw3k_strerror(r));
    uint64_t chan = mock_get(&m, DW3K_Q_CHAN_CTRL, 2);
    CHECK(chan == (1 | (3 << 1) | (9 << 3) | (9 << 8)), "CHAN_CTRL は 0x01:0x08（0x%04llx）", (unsigned long long)chan);
    uint64_t tf = mock_get(&m, DW3K_Q_TX_FCTRL, 4);
    CHECK(((tf >> 10) & 1) == 1 && ((tf >> 12) & 0xF) == 0x5, "TX_FCTRL は 0x00:0x20（6.8Mbps, PSR=128）");
    CHECK(mock_get(&m, DW3K_RF_TX_CTRL_2, 4) == DW3K_Q_CH9_RF_TX_CTRL_2, "RF_TX_CTRL_2 = 0x1C020034（QM33 の ch9）");
    CHECK(mock_get(&m, DW3K_DTUNE3, 4) == DW3K_Q_PD_THRESH, "DTUNE3 = 0xAF5F584C");
    CHECK(mock_get(&m, DW3K_Q_DGC_LUT_0, 4) == 0x5407E && mock_get(&m, DW3K_Q_DGC_LUT_0 + 24, 4) == 0x55FFE,
          "DGC_LUT_0..6 は 0x03:0x2C から（QM33 の ch9 の値）");
    CHECK(mock_get(&m, DW3K_DGC_CFG0, 4) == DW3K_Q_DGC_CFG0 && mock_get(&m, DW3K_DGC_CFG1, 4) == DW3K_Q_DGC_CFG1 &&
              mock_get(&m, DW3K_Q_DGC_CFG2, 4) == DW3K_Q_DGC_CFG2_VAL,
          "DGC_CFG0/1/2 = QM33 の値");
    CHECK(((m.otp_cfg_written >> DW3K_Q_OTP_OPS_SEL_SHIFT) & 3) == 2 && (m.otp_cfg_written & DW3K_Q_OTP_OPS_KICK),
          "OPS は SHORT を kick（QM33 は bit11 と bit12〜13）");
    CHECK(!(m.otp_cfg_written & (DW3K_OTP_LDO_KICK | DW3K_OTP_BIAS_KICK)),
          "DW3000 の LDO・BIAS の kick ビット（7, 8）は書かない（QM33 では DGC_SEL・DGC_KICK）");

    dw3k_set_antenna_delay(&d, 16400, 16401);
    CHECK(mock_get(&m, DW3K_Q_TX_ANTD, 2) == 16401, "TX アンテナ遅延は 0x00:0x7C");
    CHECK(mock_get(&m, DW3K_TX_POWER, 4) == 0, "0x01:0x04（QM33 の TX_POWER）を書き換えない");

    uint8_t buf[128];
    uint64_t ts = 0;
    dw3k_diag_t dg;
    uint8_t fr[20] = { 0x41, 0x88, 7, 0xE2, 0xC0, 0xFF, 0xFF, 0x00, 0x10, 0x01, 1, 2, 3, 4, 5, 6, 7, 8, 0xAA, 0xBB };
    mock_queue_rx(&m, fr, 20, 0x123456789Aull);
    dw3k_rx_enable(&d);
    int n = dw3k_rx_read(&d, buf, sizeof buf, &ts, &dg);
    CHECK(n == 20 && ts == 0x123456789Aull, "受信タイムスタンプは 0x00:0x60（0x%010llx）", (unsigned long long)ts);

    uint8_t pl[46] = { 0x01 };
    dw3k_tx_prepare(&d, pl, 46);
    uint64_t at = 0x9000001234ull;   /* チップの時刻の後半（bit39=1）: 実機で「正常に見えた」側 */
    r = dw3k_tx_delayed(&d, at);
    uint64_t txts = 0;
    CHECK(r == DW3K_OK && dw3k_tx_done(&d, &txts) == 1, "遅延送信");
    CHECK(mock_get(&m, DW3K_Q_DX_TIME, 4) == (uint32_t)(at >> 8), "DX_TIME は 0x00:0x28 に書く");
    CHECK(txts == ((at & ~0x1FFull) + 16401), "送信タイムスタンプ（0x00:0x70）= (at & ~0x1FF) + TXアンテナ遅延");
    CHECK(m.tx_len == 48, "TXFLEN = 48（%d）", m.tx_len);
    CHECK(m.errors == 0, "SPIヘッダの形式エラーなし");
}

int main(void)
{
    test_header();

    mock_chip_t m;
    mock_init(&m);
    dw3k_hal_t hal = { .ctx = &m, .xfer = mock_xfer, .set_fast = mock_set_fast, .delay_us = mock_delay_us };
    dw3k_t d;

    printf("[初期化]\n");
    int r = dw3k_init(&d, &hal);
    CHECK(r == DW3K_OK, "dw3k_init: %s", dw3k_strerror(r));
    CHECK(d.dev_id == 0xDECA0302, "DEV_ID = 0x%08x", d.dev_id);
    CHECK(mock_get(&m, DW3K_XTAL, 1) == 0x2A, "XTAL = OTPのトリム値 (0x%02x)", (unsigned)mock_get(&m, DW3K_XTAL, 1));
    CHECK(mock_get(&m, DW3K_PLL_CC, 4) == 0x12345678, "PLL_CC = OTPのロックコード");
    CHECK((mock_get(&m, DW3K_BIAS_CTRL, 2) & 0x1F) == 0x11, "BIAS_CTRL = OTPのバイアス値");

    printf("[PHY設定]\n");
    dw3k_config_t cfg = DW3K_CONFIG_DEFAULT;
    r = dw3k_configure(&d, &cfg);
    CHECK(r == DW3K_OK, "dw3k_configure: %s", dw3k_strerror(r));
    CHECK(m.pll_cal_runs >= 1 && m.pgf_cal_runs >= 1, "PLL校正・PGF校正を実行（%d, %d回）", m.pll_cal_runs, m.pgf_cal_runs);
    CHECK(m.spi_fast, "PLLロック後に高速SPIへ切り替え");
    uint64_t chan = mock_get(&m, DW3K_CHAN_CTRL, 2);
    CHECK(chan == (1 | (3 << 1) | (9 << 3) | (9 << 8)), "CHAN_CTRL = 0x%04llx（ch9, SFD 4z, code 9）", (unsigned long long)chan);
    CHECK(mock_get(&m, DW3K_PLL_CFG, 2) == 0x0F3C, "PLL_CFG = 0x0F3C（ch9）");
    CHECK(mock_get(&m, DW3K_RF_TX_CTRL_2, 4) == 0x1C010034, "RF_TX_CTRL_2 = 0x1C010034（ch9）");
    CHECK(mock_get(&m, DW3K_DTUNE3, 4) == 0xAF5F35CC, "DTUNE3 = 0xAF5F35CC");
    CHECK((mock_get(&m, DW3K_DTUNE0, 2) & 0x13) == 0x10, "DTUNE0: PAC8, DT0B4=1");
    uint64_t tf = mock_get(&m, DW3K_TX_FCTRL, 6);
    CHECK(((tf >> 10) & 1) == 1 && ((tf >> 12) & 0xF) == 0x5, "TX_FCTRL: 6.8Mbps, PSR=128");
    CHECK(mock_get(&m, DW3K_RX_SFD_TOC, 2) == 129, "SFDタイムアウト = 129");
    CHECK(((mock_get(&m, DW3K_DGC_CFG, 2) >> 9) & 0x3F) == 0x32, "DGC_CFG.THR_64 = 0x32");
    CHECK(mock_get(&m, DW3K_DGC_LUT_0, 4) == 0x0002A8FE, "DGC_LUT_0（ch9のハードコード値）");
    CHECK((mock_get(&m, DW3K_DTUNE4, 4) >> 24) == 0x20, "DTUNE4 = 0x20");
    uint32_t sc = (uint32_t)mock_get(&m, DW3K_SYS_CFG, 4);
    CHECK((sc & DW3K_SYS_CFG_DIS_DRXB) && (sc & DW3K_SYS_CFG_RXAUTR) && (sc & DW3K_SYS_CFG_CIA_IPATOV) &&
              !(sc & DW3K_SYS_CFG_RXWTOE),
          "SYS_CFG: シングルバッファ・自動再受信・タイムアウトなし (0x%08x)", sc);
    CHECK(!(mock_get(&m, DW3K_CIA_CONF, 4) & (1u << 20)), "CIA_CONF.MINDIAG=0（全診断）");
    CHECK(mock_get(&m, DW3K_LDO_CTRL, 4) == 0, "LDO_CTRL を校正後に元に戻す");

    printf("[アンテナ遅延・割り込み]\n");
    dw3k_set_antenna_delay(&d, 16400, 16401);
    CHECK((mock_get(&m, DW3K_CIA_CONF, 4) & 0xFFFF) == 16400 && mock_get(&m, DW3K_TX_ANTD, 2) == 16401, "RX/TXアンテナ遅延");
    dw3k_set_irq_mask(&d, DW3K_ST_RXFCG | DW3K_ST_RX_ERR);
    CHECK(mock_get(&m, DW3K_SYS_ENABLE, 6) == (DW3K_ST_RXFCG | DW3K_ST_RX_ERR), "SYS_ENABLE");

    printf("[受信]\n");
    uint8_t buf[128];
    uint64_t ts = 0;
    dw3k_diag_t dg;
    CHECK(dw3k_rx_read(&d, buf, sizeof buf, &ts, &dg) == 0, "受信なしで 0");
    uint8_t fr[20] = { 0x41, 0x88, 7, 0xE2, 0xC0, 0xFF, 0xFF, 0x00, 0x10, 0x01, 1, 2, 3, 4, 5, 6, 7, 8, 0xAA, 0xBB };
    mock_queue_rx(&m, fr, 20, 0x123456789Aull);
    dw3k_rx_enable(&d);
    int n = dw3k_rx_read(&d, buf, sizeof buf, &ts, &dg);
    CHECK(n == 20 && memcmp(buf, fr, 20) == 0, "フレームを読める（%d B）", n);
    CHECK(ts == 0x123456789Aull, "受信タイムスタンプ = 0x%010llx", (unsigned long long)ts);
    double fp = 10 * log10((9000.0 * 9000 + 8000.0 * 8000 + 7000.0 * 7000) / (120.0 * 120)) - 121.7;
    CHECK(fabs(dg.fp_pwr - fp) < 0.01, "第1到来波の電力 %.2f dBm（期待値 %.2f）", dg.fp_pwr, fp);
    CHECK(!(dw3k_status(&d) & DW3K_ST_RXFCG), "読んだ後に RXFCG がクリアされる");
    CHECK(dw3k_rx_read(&d, buf, sizeof buf, &ts, &dg) == 0, "次の受信はまだない");

    printf("[遅延送信]\n");
    uint8_t pl[46] = { 0x01 };
    dw3k_tx_prepare(&d, pl, 46);
    uint64_t at = 0x2000001234ull;
    r = dw3k_tx_delayed(&d, at);
    CHECK(r == DW3K_OK, "dw3k_tx_delayed: %s", dw3k_strerror(r));
    uint64_t txts = 0;
    CHECK(dw3k_tx_done(&d, &txts) == 1, "送信完了を検出");
    CHECK(txts == ((at & ~0x1FFull) + 16401), "送信タイムスタンプ = (at & ~0x1FF) + TXアンテナ遅延");
    CHECK(m.tx_len == 48, "TXFLEN = ペイロード + FCS2B（%d）", m.tx_len);

    CHECK(m.errors == 0, "SPIヘッダの形式エラーなし（%d回の転送）", m.n_xfer);

    test_qm33();
    printf("\n%s: %d 件失敗\n", fails ? "NG" : "OK", fails);
    return fails ? 1 : 0;
}
