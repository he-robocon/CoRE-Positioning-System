/* dw3k: DW3000系の最小ドライバ（実装）。dw3k.h の説明を参照。 */
#include "dw3k.h"

#include <math.h>
#include <string.h>

#include "dw3k_regs.h"

/* ---------------------------------------------------------------------------
 * SPI のヘッダ（フルアドレス、2バイト）
 *   1バイト目: [7] 1=書き込み [6] 1=2バイトヘッダ [5:1] レジスタファイルID [0] サブアドレスのbit6
 *   2バイト目: [7:2] サブアドレスの bit5..0  [1:0] モード（00=通常）
 * 高速コマンド（1バイト）: [7]=1 [6]=0 [5:1] コマンド [0]=1
 * ------------------------------------------------------------------------- */
static void make_hdr(uint16_t reg, bool write, uint8_t hdr[2])
{
    uint8_t file = DW3K_FILE(reg), sub = DW3K_SUB(reg);
    hdr[0] = (uint8_t)((write ? 0x80 : 0x00) | 0x40 | ((file << 1) & 0x3E) | ((sub >> 6) & 0x01));
    hdr[1] = (uint8_t)(sub << 2);
}

int dw3k_read(dw3k_t *d, uint16_t reg, uint8_t *buf, size_t len)
{
    uint8_t h[2];
    make_hdr(reg, false, h);
    return d->hal.xfer(d->hal.ctx, h, 2, buf, len, false) < 0 ? DW3K_ERR_SPI : DW3K_OK;
}

int dw3k_write(dw3k_t *d, uint16_t reg, const uint8_t *buf, size_t len)
{
    uint8_t h[2];
    make_hdr(reg, true, h);
    return d->hal.xfer(d->hal.ctx, h, 2, (uint8_t *)buf, len, true) < 0 ? DW3K_ERR_SPI : DW3K_OK;
}

void dw3k_fast_cmd(dw3k_t *d, uint8_t cmd)
{
    uint8_t h = (uint8_t)(0x80 | ((cmd << 1) & 0x3E) | 0x01);
    d->hal.xfer(d->hal.ctx, &h, 1, NULL, 0, true);
}

static uint64_t le_get(const uint8_t *b, size_t n)
{
    uint64_t v = 0;
    for (size_t i = 0; i < n; i++)
        v |= (uint64_t)b[i] << (8 * i);
    return v;
}
static void le_put(uint8_t *b, uint64_t v, size_t n)
{
    for (size_t i = 0; i < n; i++)
        b[i] = (uint8_t)(v >> (8 * i));
}

uint32_t dw3k_read32(dw3k_t *d, uint16_t reg) { uint8_t b[4] = {0}; dw3k_read(d, reg, b, 4); return (uint32_t)le_get(b, 4); }
uint16_t dw3k_read16(dw3k_t *d, uint16_t reg) { uint8_t b[2] = {0}; dw3k_read(d, reg, b, 2); return (uint16_t)le_get(b, 2); }
uint8_t  dw3k_read8(dw3k_t *d, uint16_t reg)  { uint8_t b = 0; dw3k_read(d, reg, &b, 1); return b; }
void dw3k_write32(dw3k_t *d, uint16_t reg, uint32_t v) { uint8_t b[4]; le_put(b, v, 4); dw3k_write(d, reg, b, 4); }
void dw3k_write16(dw3k_t *d, uint16_t reg, uint16_t v) { uint8_t b[2]; le_put(b, v, 2); dw3k_write(d, reg, b, 2); }
void dw3k_write8(dw3k_t *d, uint16_t reg, uint8_t v)   { dw3k_write(d, reg, &v, 1); }

void dw3k_modify32(dw3k_t *d, uint16_t reg, uint32_t clear, uint32_t set)
{
    dw3k_write32(d, reg, (dw3k_read32(d, reg) & ~clear) | set);
}
void dw3k_modify16(dw3k_t *d, uint16_t reg, uint16_t clear, uint16_t set)
{
    dw3k_write16(d, reg, (uint16_t)((dw3k_read16(d, reg) & ~clear) | set));
}

static void delay_us(dw3k_t *d, uint32_t us) { d->hal.delay_us(d->hal.ctx, us); }

bool dw3k_is_qm33(uint32_t dev_id) { return dev_id == 0xDECA0304u || dev_id == 0xDECA0314u; }

static const dw3k_regmap_t map_dw3000 = {
    .tx_fctrl = DW3K_TX_FCTRL, .dx_time = DW3K_DX_TIME, .rx_time = DW3K_RX_TIME, .tx_time = DW3K_TX_TIME,
    .tx_antd = DW3K_TX_ANTD, .chan_ctrl = DW3K_CHAN_CTRL, .dgc_lut_0 = DW3K_DGC_LUT_0, .dgc_dbg = DW3K_DGC_DBG,
};
static const dw3k_regmap_t map_qm33 = {
    .tx_fctrl = DW3K_Q_TX_FCTRL, .dx_time = DW3K_Q_DX_TIME, .rx_time = DW3K_Q_RX_TIME, .tx_time = DW3K_Q_TX_TIME,
    .tx_antd = DW3K_Q_TX_ANTD, .chan_ctrl = DW3K_Q_CHAN_CTRL, .dgc_lut_0 = DW3K_Q_DGC_LUT_0, .dgc_dbg = DW3K_Q_DGC_DBG,
};

/* ---------------------------------------------------------------------------
 * OTP
 * ------------------------------------------------------------------------- */
uint32_t dw3k_read_otp(dw3k_t *d, uint16_t addr)
{
    dw3k_write16(d, DW3K_OTP_CFG, DW3K_OTP_MAN);
    dw3k_modify32(d, DW3K_OTP_ADDR, 0x7FF, addr & 0x7FF);
    dw3k_write16(d, DW3K_OTP_CFG, DW3K_OTP_READ);
    uint32_t v = dw3k_read32(d, DW3K_OTP_RDATA);
    dw3k_write16(d, DW3K_OTP_CFG, 0);
    return v;
}

/* ---------------------------------------------------------------------------
 * 状態
 * ------------------------------------------------------------------------- */
uint64_t dw3k_status(dw3k_t *d)
{
    uint8_t b[6] = {0};
    dw3k_read(d, DW3K_SYS_STATUS, b, 6);
    return le_get(b, 6);
}

void dw3k_clear_status(dw3k_t *d, uint64_t mask)
{
    uint8_t b[6];
    le_put(b, mask, 6);
    dw3k_write(d, DW3K_SYS_STATUS, b, (mask >> 32) ? 6 : 4);
}

uint32_t dw3k_sys_state(dw3k_t *d) { return dw3k_read32(d, DW3K_SYS_STATE); }
uint32_t dw3k_sys_time_hi(dw3k_t *d) { return dw3k_read32(d, DW3K_SYS_TIME); }
void dw3k_trx_off(dw3k_t *d) { dw3k_fast_cmd(d, DW3K_CMD_TXRXOFF); }

void dw3k_set_irq_mask(dw3k_t *d, uint64_t mask)
{
    uint8_t b[6];
    le_put(b, mask, 6);
    dw3k_write(d, DW3K_SYS_ENABLE, b, 6);
}

void dw3k_set_antenna_delay(dw3k_t *d, uint16_t rx, uint16_t tx)
{
    dw3k_modify32(d, DW3K_CIA_CONF, 0xFFFF, rx);
    dw3k_write16(d, d->r.tx_antd, tx);
}

const char *dw3k_strerror(int err)
{
    switch (err) {
    case DW3K_OK: return "OK";
    case DW3K_ERR_SPI: return "SPI transfer error";
    case DW3K_ERR_NO_DEVICE: return "DEV_ID is not 0xDECAxxxx (check wiring, power, SPI)";
    case DW3K_ERR_RCINIT: return "chip did not reach IDLE_RC (check reset, power)";
    case DW3K_ERR_PLL: return "PLL did not lock";
    case DW3K_ERR_PGF_CAL: return "RX front-end (PGF) calibration failed";
    case DW3K_ERR_TX_LATE: return "delayed TX was too late";
    case DW3K_ERR_PARAM: return "invalid setting";
    default: return "unknown error";
    }
}

/* ---------------------------------------------------------------------------
 * 初期化（dw3000-ng の init() に相当）
 * ------------------------------------------------------------------------- */
int dw3k_init(dw3k_t *d, const dw3k_hal_t *hal)
{
    memset(d, 0, sizeof *d);
    d->hal = *hal;
    d->hal.set_fast(d->hal.ctx, false);

    /* IDLE_RC（RCINIT）を待つ */
    int ok = 0;
    for (int i = 0; i < 1000; i++) {
        if (dw3k_status(d) & DW3K_ST_RCINIT) { ok = 1; break; }
        delay_us(d, 10);
    }
    d->dev_id = dw3k_read32(d, DW3K_DEV_ID);
    if ((d->dev_id >> 16) != 0xDECA)
        return DW3K_ERR_NO_DEVICE;
    if (!ok)
        return DW3K_ERR_RCINIT;
    /* チップの種類（DW3000 か QM33 か）でレジスタの場所と一部の値が変わる。
     * どちらでもない DEV_ID は、これまでどおり DW3000 として扱う */
    d->qm33 = dw3k_is_qm33(d->dev_id);
    d->r = d->qm33 ? map_qm33 : map_dw3000;

    /* LDO・バイアスの校正値（OTP に値があるときだけ「キック」で読み込ませる） */
    d->otp_ldo_lo = dw3k_read_otp(d, DW3K_OTPA_LDOTUNE_LO);
    d->otp_ldo_hi = dw3k_read_otp(d, DW3K_OTPA_LDOTUNE_HI);
    if (d->qm33) {
        /* QM33（SDK の dw3720 の初期化）: OTP の下位16bitで有無を見て、kick するだけ（BIAS_CTRL は書かない） */
        d->otp_bias = dw3k_read_otp(d, DW3K_OTPA_BIASTUNE) & 0xFFFF;
        if (d->otp_ldo_lo && d->otp_ldo_hi && d->otp_bias)
            dw3k_modify16(d, DW3K_OTP_CFG, 0, DW3K_Q_OTP_LDO_KICK | DW3K_Q_OTP_BIAS_KICK);
    } else {
        d->otp_bias = (dw3k_read_otp(d, DW3K_OTPA_BIASTUNE) >> 16) & 0x1F;
        if (d->otp_ldo_lo && d->otp_ldo_hi && d->otp_bias) {
            dw3k_write16(d, DW3K_OTP_CFG, DW3K_OTP_LDO_KICK | DW3K_OTP_BIAS_KICK);
            dw3k_modify16(d, DW3K_BIAS_CTRL, 0x1F, (uint16_t)d->otp_bias);
        }
    }

    /* 水晶のトリム */
    d->otp_xtal = dw3k_read_otp(d, DW3K_OTPA_XTAL_TRIM) & 0x3F;
    dw3k_write8(d, DW3K_XTAL, d->otp_xtal ? (uint8_t)d->otp_xtal : 0x2E);

    /* PLL の初期コード */
    d->otp_pll_lock = dw3k_read_otp(d, DW3K_OTPA_PLL_LOCK);
    if (d->otp_pll_lock)
        dw3k_write32(d, DW3K_PLL_CC, d->otp_pll_lock);
    if (d->qm33)
        dw3k_write32(d, DW3K_Q_TX_CTRL_LO, DW3K_Q_TX_CTRL_LO_DEF);   /* SDK の初期化と同じ */
    return DW3K_OK;
}

/* ---------------------------------------------------------------------------
 * PHY 設定（dw3000-ng の config() に相当）
 * ------------------------------------------------------------------------- */
static int psr_code(uint16_t plen)
{
    switch (plen) {
    case 64: return 0x1;
    case 128: return 0x5;
    case 256: return 0x9;
    case 512: return 0xD;
    case 1024: return 0x2;
    default: return -1;
    }
}
static int pac_code(uint8_t pac)
{
    switch (pac) {
    case 8: return 0;
    case 16: return 1;
    case 32: return 2;
    case 4: return 3;
    default: return -1;
    }
}

static const uint32_t dgc_lut_ch9[7] = { 0x0002A8FE, 0x0002AC36, 0x0002A5FE, 0x0002AF3E,
                                         0x0002AF7D, 0x0002AFB5, 0x0002AFB5 };
static const uint32_t dgc_lut_ch5[7] = { 0x0001C0FD, 0x0001C43E, 0x0001C6BE, 0x0001C77E,
                                         0x0001CF36, 0x0001CFB5, 0x0001CFF5 };
/* QM33（SDK の dw3720_deca_vals.h の E0_CH9 / E0_CH5） */
static const uint32_t q_dgc_lut_ch9[7] = { 0x0005407E, 0x000547BE, 0x00054D36, 0x00055E36,
                                           0x00055F36, 0x00055DF6, 0x00055FFE };
static const uint32_t q_dgc_lut_ch5[7] = { 0x0003803E, 0x0003876E, 0x000397FE, 0x00038EFE,
                                           0x00039C7E, 0x00039DFE, 0x00039FF6 };

static int run_pgf_cal(dw3k_t *d)
{
    /* RX_CAL: COMP_DLY=2, CAL_MODE=1 → CAL_EN=1 */
    dw3k_modify32(d, DW3K_RX_CAL, (0xFu << 16) | 0x3u, (0x2u << 16) | 0x1u);
    dw3k_modify32(d, DW3K_RX_CAL, 0xFu << 4, 0x1u << 4);
    delay_us(d, 20);
    int done = 0;
    for (int i = 0; i < 100; i++) {
        if (dw3k_read8(d, DW3K_RX_CAL_STS) & 1) { done = 1; break; }
        delay_us(d, 20);
    }
    /* CAL_MODE=0, CAL_EN=0、状態をクリア、COMP_DLY の bit0 を立てる（マニュアルに無い手順） */
    dw3k_modify32(d, DW3K_RX_CAL, (0xFu << 4) | 0x3u, 0);
    dw3k_write8(d, DW3K_RX_CAL_STS, 1);
    dw3k_modify32(d, DW3K_RX_CAL, 0, 0x1u << 16);
    d->pgf_resi = dw3k_read32(d, DW3K_RX_CAL_RESI);
    d->pgf_resq = dw3k_read32(d, DW3K_RX_CAL_RESQ);
    if (!done || d->pgf_resi == 0x1FFFFFFF || d->pgf_resq == 0x1FFFFFFF)
        return DW3K_ERR_PGF_CAL;
    return DW3K_OK;
}

int dw3k_configure(dw3k_t *d, const dw3k_config_t *cfg)
{
    int psr = psr_code(cfg->preamble_len), pac = pac_code(cfg->pac);
    if ((cfg->channel != 5 && cfg->channel != 9) || psr < 0 || pac < 0 ||
        cfg->preamble_code < 9 || cfg->preamble_code > 24)
        return DW3K_ERR_PARAM;
    d->cfg = *cfg;
    if (!d->cfg.sfd_timeout)
        d->cfg.sfd_timeout = (uint16_t)(cfg->preamble_len + 1 + 8 - cfg->pac);
    const bool ch9 = cfg->channel == 9;

    /* ---- 基本設定: 標準PHR、STSなし、PDoAなし ---- */
    dw3k_modify32(d, DW3K_SYS_CFG,
                  DW3K_SYS_CFG_PHR_MODE | DW3K_SYS_CFG_PHR_6M8 | DW3K_SYS_CFG_CP_SPC_MASK |
                      DW3K_SYS_CFG_CP_SDC | DW3K_SYS_CFG_PDOA_MASK,
                  0);
    /* 動作パラメータセット: プリアンブル256以下は SHORT(2) */
    uint16_t ops = cfg->preamble_len > 256 ? 0 : 2;
    if (d->qm33)
        dw3k_modify16(d, DW3K_OTP_CFG, 0x3u << DW3K_Q_OTP_OPS_SEL_SHIFT,
                      (uint16_t)((ops << DW3K_Q_OTP_OPS_SEL_SHIFT) | DW3K_Q_OTP_OPS_KICK));
    else
        dw3k_modify16(d, DW3K_OTP_CFG, 0x3u << DW3K_OTP_OPS_SEL_SHIFT,
                      (uint16_t)((ops << DW3K_OTP_OPS_SEL_SHIFT) | DW3K_OTP_OPS_KICK));

    /* ---- 送受信パラメータ ---- */
    dw3k_modify16(d, DW3K_DTUNE0, 0x3 | (1u << 4), (uint16_t)(pac | (1u << 4)));   /* PAC, DT0B4=1 */
    dw3k_modify16(d, DW3K_STS_CFG, 0xFF, 7);                                           /* STS長64（未使用） */
    uint8_t txf[6];
    dw3k_read(d, d->r.tx_fctrl, txf, 6);
    uint64_t tf = le_get(txf, 6);
    tf &= ~((1ull << 10) | (0xFull << 12) | (0xFFull << 40));
    tf |= ((uint64_t)(cfg->data_rate_6m8 ? 1 : 0) << 10) | ((uint64_t)psr << 12);     /* TXBR, TXPSR, FINE_PLEN=0 */
    le_put(txf, tf, 6);
    dw3k_write(d, d->r.tx_fctrl, txf, 6);
    d->tx_fctrl_lo = (uint16_t)(tf & 0xFC00);
    dw3k_write32(d, DW3K_DTUNE3, d->qm33 ? DW3K_Q_PD_THRESH : 0xAF5F35CC);
    dw3k_write16(d, d->r.chan_ctrl,
                 (uint16_t)((ch9 ? 1 : 0) | (3u << 1) /* SFD: IEEE 4z 8シンボル */ |
                            ((cfg->preamble_code & 0x1F) << 3) | ((cfg->preamble_code & 0x1F) << 8)));
    dw3k_write16(d, DW3K_RX_SFD_TOC, d->cfg.sfd_timeout);

    /* ---- PLL 校正 ---- */
    if (((dw3k_sys_state(d) >> 16) & 0xFF) == 0x3) {      /* すでにロックしていたら一度外す */
        dw3k_modify32(d, DW3K_CLK_CTRL, 0x3, 0x3);
        dw3k_modify32(d, DW3K_SEQ_CTRL, 0, 1u << 23);
        dw3k_modify32(d, DW3K_SEQ_CTRL, 1u << 23, 0);
        dw3k_modify32(d, DW3K_CLK_CTRL, DW3K_CLK_CTRL_AUTO_MASK, 0);
    }
    if (d->qm33)
        dw3k_write32(d, DW3K_RF_TX_CTRL_2, ch9 ? DW3K_Q_CH9_RF_TX_CTRL_2 : DW3K_Q_CH5_RF_TX_CTRL_2);
    else
        dw3k_write32(d, DW3K_RF_TX_CTRL_2, ch9 ? DW3K_CH9_RF_TX_CTRL_2 : DW3K_CH5_RF_TX_CTRL_2);
    dw3k_write16(d, DW3K_PLL_CFG, ch9 ? DW3K_CH9_PLL_CFG : DW3K_CH5_PLL_CFG);
    dw3k_write8(d, DW3K_LDO_RLOAD, 0x14);
    dw3k_write8(d, DW3K_RF_TX_CTRL_1, 0x0E);
    dw3k_modify16(d, DW3K_PLL_CAL, 1u << 1, 0);                 /* USE_OLD=0 */
    dw3k_modify16(d, DW3K_PLL_CAL, 0xFu << 4, 0x8u << 4);       /* PLL_CFG_LD=8 */
    dw3k_clear_status(d, DW3K_ST_CPLOCK);
    dw3k_modify32(d, DW3K_CLK_CTRL, DW3K_CLK_CTRL_AUTO_MASK, 0);   /* クロックを自動に */
    dw3k_modify16(d, DW3K_PLL_CAL, 0, (1u << 1) | (1u << 8));   /* USE_OLD=1, CAL_EN=1 */
    dw3k_modify32(d, DW3K_SEQ_CTRL, 0, 1u << 8);                /* AINIT2IDLE: IDLE_RC → IDLE_PLL */
    dw3k_modify32(d, DW3K_CLK_CTRL, 0x3, 0);
    dw3k_modify32(d, DW3K_SEQ_CTRL, 0, 1u << 8);

    int locked = 0;
    for (int i = 0; i < 1000; i++) {
        delay_us(d, 20);
        if (dw3k_status(d) & DW3K_ST_CPLOCK) { locked = 1; break; }
    }
    if (!locked)
        return DW3K_ERR_PLL;
    d->hal.set_fast(d->hal.ctx, true);   /* PLLロック後は高速SPIでよい */

    /* ---- DGC（受信の自動利得）と DTUNE4 ---- */
    d->otp_dgc = dw3k_read_otp(d, DW3K_OTPA_DGC_CFG);
    if (d->qm33) {
        /* SDK の dw3720（ull_update_dgc_config / ull_configmrxlut） */
        if (d->otp_dgc == DW3K_Q_DGC_CFG0) {
            dw3k_modify16(d, DW3K_OTP_CFG, 0, DW3K_Q_OTP_DGC_KICK);
            dw3k_write8(d, (uint16_t)(DW3K_DGC_CFG1 + 1), (uint8_t)(DW3K_Q_DGC_CFG1 >> 8));
        } else {
            const uint32_t *lut = ch9 ? q_dgc_lut_ch9 : q_dgc_lut_ch5;
            dw3k_write32(d, DW3K_DGC_CFG0, DW3K_Q_DGC_CFG0);
            dw3k_write32(d, DW3K_DGC_CFG1, DW3K_Q_DGC_CFG1);
            dw3k_write32(d, DW3K_Q_DGC_CFG2, DW3K_Q_DGC_CFG2_VAL);
            for (int i = 0; i < 7; i++)
                dw3k_write32(d, (uint16_t)(d->r.dgc_lut_0 + 4 * i), lut[i]);
        }
    } else if (d->otp_dgc == 0x10000240) {
        /* キックとチャネル選択を同時に書く（公式ドライバと同じ） */
        dw3k_modify16(d, DW3K_OTP_CFG, DW3K_OTP_DGC_SEL,
                      (uint16_t)(DW3K_OTP_DGC_KICK | (ch9 ? DW3K_OTP_DGC_SEL : 0)));
    } else {
        const uint32_t *lut = ch9 ? dgc_lut_ch9 : dgc_lut_ch5;
        for (int i = 0; i < 7; i++)
            dw3k_write32(d, (uint16_t)(d->r.dgc_lut_0 + 4 * i), lut[i]);
        dw3k_write32(d, DW3K_DGC_CFG0, 0x10000240);
        dw3k_write32(d, DW3K_DGC_CFG1, 0x1B6DA489);
    }
    dw3k_modify16(d, DW3K_DGC_CFG, 0x3Fu << 9, 0x32u << 9);      /* THR_64 = 0x32 */
    dw3k_modify32(d, DW3K_DTUNE4, 0xFFu << 24, (cfg->preamble_len > 64 ? 0x20u : 0x14u) << 24);

    if (d->qm33)
        dw3k_write32(d, DW3K_Q_TX_CTRL_LO, DW3K_Q_TX_CTRL_LO_DEF);   /* SDK の設定（ull_configure）と同じ */

    /* ---- 受信機（PGF）の校正。LDO を一時的に有効にする ---- */
    uint32_t ldo = dw3k_read32(d, DW3K_LDO_CTRL);
    dw3k_write32(d, DW3K_LDO_CTRL, (ldo & 0xFFFF0000u) | 0x105);
    delay_us(d, 20);
    int r = run_pgf_cal(d);
    dw3k_write32(d, DW3K_LDO_CTRL, ldo);
    if (r != DW3K_OK)
        return r;

    /* ---- このプロジェクト用の動作設定 ---- */
    /* シングルバッファ、受信エラー後は自動で受信再開、受信待ちタイムアウトなし、プリアンブルでCIA */
    dw3k_modify32(d, DW3K_SYS_CFG, DW3K_SYS_CFG_RXWTOE,
                  DW3K_SYS_CFG_DIS_DRXB | DW3K_SYS_CFG_RXAUTR | DW3K_SYS_CFG_CIA_IPATOV);
    dw3k_modify32(d, DW3K_CIA_CONF, 1u << 20, 0);                 /* MINDIAG=0: 全診断を記録 */
    dw3k_write8(d, DW3K_EVC_CTRL, 0x1);                           /* イベントカウンタ有効 */
    dw3k_set_irq_mask(d, 0);
    dw3k_clear_status(d, 0xFFFFFFFFFFFFull);
    return DW3K_OK;
}

/* ---------------------------------------------------------------------------
 * 受信
 * ------------------------------------------------------------------------- */
void dw3k_rx_enable(dw3k_t *d) { dw3k_fast_cmd(d, DW3K_CMD_RX); }

static void read_diag(dw3k_t *d, dw3k_diag_t *g)
{
    /* DW3000 User Manual 4.7: 64MHz PRF・プリアンブルのCIRでは A = 121.7、DGC の判定1段あたり 6dB */
    uint32_t c = dw3k_read32(d, DW3K_IP_DIAG_1) & (d->qm33 ? 0xFFFFF : 0x1FFFF);   /* QM33 は 20bit */
    uint32_t f1 = dw3k_read32(d, DW3K_IP_DIAG_2) & 0x3FFFFF;
    uint32_t f2 = dw3k_read32(d, DW3K_IP_DIAG_3) & 0x3FFFFF;
    uint32_t f3 = dw3k_read32(d, DW3K_IP_DIAG_4) & 0x3FFFFF;
    uint16_t n = dw3k_read16(d, DW3K_IP_DIAG_12) & 0xFFF;
    uint8_t dgc = (uint8_t)((dw3k_read32(d, d->r.dgc_dbg) >> 28) & 0x7);
    double nn = n ? (double)n * n : 1.0;
    double fsum = (double)f1 * f1 + (double)f2 * f2 + (double)f3 * f3;
    const double A = 121.7;
    g->nacc = n;
    g->dgc = dgc;
    g->fp_pwr = (float)(10.0 * log10(fsum / nn + 1e-12) + 6.0 * dgc - A);
    g->rx_pwr = (float)(10.0 * log10((double)c * 2097152.0 / nn + 1e-12) + 6.0 * dgc - A);
}

int dw3k_rx_read(dw3k_t *d, uint8_t *buf, size_t cap, uint64_t *rx_ts, dw3k_diag_t *diag)
{
    uint64_t st = dw3k_status(d);
    if (!(st & DW3K_ST_RXFCG)) {
        if (st & (DW3K_ST_RX_ERR | DW3K_ST_RX_TO)) {
            dw3k_clear_status(d, DW3K_ST_ALL_RX);
            return -1;
        }
        return 0;
    }
    /* タイムスタンプは CIA の処理が終わってから有効 */
    for (int i = 0; i < 50 && !(st & DW3K_ST_CIADONE); i++) {
        delay_us(d, 5);
        st = dw3k_status(d);
    }
    uint8_t ts[5];
    dw3k_read(d, d->r.rx_time, ts, 5);
    if (rx_ts)
        *rx_ts = le_get(ts, 5);
    if (diag)
        read_diag(d, diag);
    size_t len = dw3k_read32(d, DW3K_RX_FINFO) & 0x3FF;
    int ret;
    if (len < 2 || len > cap) {
        ret = -1;
    } else {
        dw3k_read(d, DW3K_RX_BUFFER_0, buf, len);
        ret = (int)len;
    }
    dw3k_clear_status(d, DW3K_ST_ALL_RX);
    return ret;
}

/* ---------------------------------------------------------------------------
 * 送信
 * ------------------------------------------------------------------------- */
int dw3k_tx_prepare(dw3k_t *d, const uint8_t *data, size_t len)
{
    if (len + 2 > 127)
        return DW3K_ERR_PARAM;
    dw3k_write(d, DW3K_TX_BUFFER, data, len);
    /* TX_FCTRL の下位4バイト: TXFLEN（FCS込み）、TXBR・TXPSR は設定済みの値、TR=0、オフセット0 */
    uint32_t v = (uint32_t)((len + 2) & 0x3FF) | d->tx_fctrl_lo;
    dw3k_write32(d, d->r.tx_fctrl, v);
    dw3k_clear_status(d, DW3K_ST_ALL_TX | DW3K_ST_HPDWARN);
    return DW3K_OK;
}

int dw3k_tx_now(dw3k_t *d)
{
    dw3k_fast_cmd(d, DW3K_CMD_TX);
    return DW3K_OK;
}

int dw3k_tx_delayed(dw3k_t *d, uint64_t at)
{
    dw3k_write32(d, d->r.dx_time, (uint32_t)((at & DW3K_TS_MASK) >> 8) & ~1u);
    dw3k_fast_cmd(d, DW3K_CMD_DTX);
    /* 間に合わなかった場合: HPDWARN が立つか、PMSC が TX のまま TX がIDLE（エラッタ）。中止する */
    uint64_t st = dw3k_status(d);
    uint32_t ss = dw3k_sys_state(d);
    if ((st & DW3K_ST_HPDWARN) || ss == 0x000D0000u) {
        dw3k_trx_off(d);
        dw3k_clear_status(d, DW3K_ST_ALL_TX | DW3K_ST_HPDWARN);
        return DW3K_ERR_TX_LATE;
    }
    return DW3K_OK;
}

int dw3k_tx_done(dw3k_t *d, uint64_t *tx_ts)
{
    if (!(dw3k_status(d) & DW3K_ST_TXFRS))
        return 0;
    if (tx_ts) {
        uint8_t ts[5];
        dw3k_read(d, d->r.tx_time, ts, 5);
        *tx_ts = le_get(ts, 5);
    }
    dw3k_clear_status(d, DW3K_ST_ALL_TX);
    return 1;
}
