/* DW3000 の SPI レジスタ空間を真似る簡易モック（ホストPCでのテスト用）
 *
 * - SPIヘッダ（フルアドレス・高速コマンド）を解釈し、レジスタファイルごとのバイト配列に読み書きする
 * - SYS_STATUS は 1 を書くとクリア
 * - PLL校正（PLL_CAL.CAL_EN）で CPLOCK、PGF校正（RX_CAL.CAL_EN）で RX_CAL_STS を立てる
 * - OTP は OTP_READ で OTP_RDATA に値を出す
 * - 高速コマンド RX で、積んであるフレームを受信したことにする
 * - 高速コマンド DTX で、送信タイムスタンプ = (DX_TIME<<8 & ~0x1FF) + TX_ANTD にする
 * - mock_init_qm33 では QM33（DW3720 系）の配置で TX_FCTRL・DX_TIME・RX_TIME・TX_TIME・TX_ANTD を扱う
 * 実チップの動作の正しさは保証しない。ドライバのSPI符号化と手順が破綻していないかを見るためのもの。
 */
#include "mock_chip.h"

#include <stdio.h>
#include <string.h>

#include "../dw3k_regs.h"

static uint8_t *regp(mock_chip_t *m, uint8_t file, uint16_t sub) { return &m->mem[file][sub]; }

static uint64_t get(mock_chip_t *m, uint16_t reg, int n)
{
    uint64_t v = 0;
    for (int i = 0; i < n; i++)
        v |= (uint64_t)m->mem[DW3K_FILE(reg)][DW3K_SUB(reg) + i] << (8 * i);
    return v;
}
static void put(mock_chip_t *m, uint16_t reg, uint64_t v, int n)
{
    for (int i = 0; i < n; i++)
        m->mem[DW3K_FILE(reg)][DW3K_SUB(reg) + i] = (uint8_t)(v >> (8 * i));
}

void mock_init(mock_chip_t *m)
{
    memset(m, 0, sizeof *m);
    put(m, DW3K_DEV_ID, 0xDECA0302, 4);
    put(m, DW3K_SYS_STATUS, DW3K_ST_RCINIT | DW3K_ST_SPIRDY, 6);
    put(m, DW3K_SYS_CFG, 0x00000188, 4);      /* 仮の初期値 */
    put(m, DW3K_CIA_CONF, 0x00104000, 4);     /* MINDIAG=1 */
    put(m, DW3K_LDO_CTRL, 0x00000000, 4);
    m->otp[DW3K_OTPA_LDOTUNE_LO] = 0x14141414;
    m->otp[DW3K_OTPA_LDOTUNE_HI] = 0x14141414;
    m->otp[DW3K_OTPA_BIASTUNE] = 0x0011 << 16;
    m->otp[DW3K_OTPA_XTAL_TRIM] = 0x2A;
    m->otp[DW3K_OTPA_PLL_LOCK] = 0x12345678;
    m->otp[DW3K_OTPA_DGC_CFG] = 0;            /* DGC はハードコード値を使う経路 */
    m->sys_time = 0x1000000000ull;
    m->r_tx_fctrl = DW3K_TX_FCTRL;
    m->r_dx_time = DW3K_DX_TIME;
    m->r_rx_time = DW3K_RX_TIME;
    m->r_tx_time = DW3K_TX_TIME;
    m->r_tx_antd = DW3K_TX_ANTD;
}

void mock_init_qm33(mock_chip_t *m)
{
    mock_init(m);
    m->qm33 = true;
    put(m, DW3K_DEV_ID, 0xDECA0314, 4);
    m->otp[DW3K_OTPA_BIASTUNE] = 0x0011;      /* QM33 の SDK は下位16bitを見る */
    m->r_tx_fctrl = DW3K_Q_TX_FCTRL;
    m->r_dx_time = DW3K_Q_DX_TIME;
    m->r_rx_time = DW3K_Q_RX_TIME;
    m->r_tx_time = DW3K_Q_TX_TIME;
    m->r_tx_antd = DW3K_Q_TX_ANTD;
}

void mock_queue_rx(mock_chip_t *m, const uint8_t *frame, int len, uint64_t ts)
{
    memcpy(m->rxq_frame, frame, (size_t)len);
    m->rxq_len = len;
    m->rxq_ts = ts;
}

static void on_write(mock_chip_t *m, uint8_t file, uint16_t sub, const uint8_t *data, size_t len, uint8_t old[16])
{
    uint16_t reg = DW3K_REG(file, sub);
    if (reg == DW3K_SYS_STATUS) {               /* 1を書いたビットをクリア */
        for (size_t i = 0; i < len; i++)
            m->mem[0][0x44 + i] = old[i] & (uint8_t)~data[i];
    }
    if (reg == DW3K_PLL_CAL && (get(m, DW3K_PLL_CAL, 2) & (1u << 8))) {
        m->pll_cal_runs++;
        put(m, DW3K_SYS_STATUS, get(m, DW3K_SYS_STATUS, 6) | DW3K_ST_CPLOCK, 6);
        put(m, DW3K_SYS_STATE, 0x00030000, 4);
    }
    if (reg == DW3K_RX_CAL && ((get(m, DW3K_RX_CAL, 4) >> 4) & 0xF)) {
        m->pgf_cal_runs++;
        put(m, DW3K_RX_CAL_STS, 1, 1);
        put(m, DW3K_RX_CAL_RESI, 0x00012345, 4);
        put(m, DW3K_RX_CAL_RESQ, 0x00023456, 4);
    }
    if (reg == DW3K_OTP_CFG)
        m->otp_cfg_written |= (uint16_t)get(m, DW3K_OTP_CFG, 2);
    if (reg == DW3K_OTP_CFG && (get(m, DW3K_OTP_CFG, 2) & DW3K_OTP_READ)) {
        uint32_t a = (uint32_t)get(m, DW3K_OTP_ADDR, 4) & 0x7FF;
        put(m, DW3K_OTP_RDATA, a < 128 ? m->otp[a] : 0, 4);
    }
}

static void fast_cmd(mock_chip_t *m, uint8_t cmd)
{
    m->fast_cmds[m->n_fast++ % 64] = cmd;
    if (cmd == DW3K_CMD_RX && m->rxq_len && !m->external_air) {
        memcpy(regp(m, 0x12, 0), m->rxq_frame, (size_t)m->rxq_len);
        put(m, DW3K_RX_FINFO, (uint32_t)m->rxq_len, 4);
        put(m, m->r_rx_time, m->rxq_ts, 5);
        put(m, DW3K_IP_DIAG_1, 30000, 4);
        put(m, DW3K_IP_DIAG_2, 9000, 4);
        put(m, DW3K_IP_DIAG_3, 8000, 4);
        put(m, DW3K_IP_DIAG_4, 7000, 4);
        put(m, DW3K_IP_DIAG_12, 120, 2);
        put(m, DW3K_SYS_STATUS, get(m, DW3K_SYS_STATUS, 6) | DW3K_ST_RXFCG | DW3K_ST_CIADONE | DW3K_ST_RXFR, 6);
        m->rxq_len = 0;
    }
    if (cmd == DW3K_CMD_DTX || cmd == DW3K_CMD_TX) {
        uint64_t t = cmd == DW3K_CMD_DTX ? ((get(m, m->r_dx_time, 4) << 8) & ~0x1FFull) : m->sys_time;
        t += get(m, m->r_tx_antd, 2);
        put(m, m->r_tx_time, t & 0xFFFFFFFFFFull, 5);
        put(m, DW3K_SYS_STATUS, get(m, DW3K_SYS_STATUS, 6) | DW3K_ST_ALL_TX, 6);
        m->tx_len = (int)(get(m, m->r_tx_fctrl, 2) & 0x3FF);
    }
    if (m->hook_fast)
        m->hook_fast(m, cmd);
}

int mock_xfer(void *ctx, const uint8_t *hdr, size_t hlen, uint8_t *data, size_t len, bool write)
{
    mock_chip_t *m = ctx;
    m->n_xfer++;
    if (hlen == 1) {
        if ((hdr[0] & 0xC1) == 0x81) {          /* 高速コマンド */
            fast_cmd(m, (hdr[0] >> 1) & 0x1F);
            return 0;
        }
        /* 短縮アドレス読み出し（uwb-probe 用） */
        uint8_t file = (hdr[0] >> 1) & 0x1F;
        if (!write)
            memcpy(data, regp(m, file, 0), len);
        return 0;
    }
    if (hlen != 2 || !(hdr[0] & 0x40)) {
        m->errors++;
        return -1;
    }
    int w = (hdr[0] & 0x80) != 0;
    if (w != (int)write) {
        m->errors++;
        return -1;
    }
    uint8_t file = (hdr[0] >> 1) & 0x1F;
    uint16_t sub = (uint16_t)(((hdr[0] & 1) << 6) | (hdr[1] >> 2));
    if ((hdr[1] & 3) != 0 || sub + len > sizeof m->mem[0]) {
        m->errors++;
        return -1;
    }
    if (!w && m->hook_before_read)
        m->hook_before_read(m, DW3K_REG(file, sub));
    if (w) {
        uint8_t old[16] = {0};
        memcpy(old, regp(m, file, sub), len < 16 ? len : 16);
        memcpy(regp(m, file, sub), data, len);
        m->last_write_reg = DW3K_REG(file, sub);
        on_write(m, file, sub, data, len, old);
    } else {
        memcpy(data, regp(m, file, sub), len);
    }
    return 0;
}

void mock_set_fast(void *ctx, bool fast) { ((mock_chip_t *)ctx)->spi_fast = fast; }
void mock_delay_us(void *ctx, uint32_t us) { ((mock_chip_t *)ctx)->elapsed_us += us; }

uint64_t mock_get(mock_chip_t *m, uint16_t reg, int n) { return get(m, reg, n); }
