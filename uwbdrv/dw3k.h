/* dw3k: DW3000系（M5Stack Stamp UWB / QM33120W）の最小ドライバ
 *
 * このプロジェクトで必要な機能だけを実装する:
 *   初期化（OTP読み出し・PLL校正・DGC・PGF校正）、PHY設定、常時受信、
 *   受信タイムスタンプ・受信電力、遅延送信、送信タイムスタンプ
 *
 * プラットフォーム依存の部分（SPI・待ち時間）は dw3k_hal_t のコールバックで渡す。
 * Raspberry Pi（spidev）と ESP-IDF（Tab5）の両方で同じコードを使う。
 *
 * 初期化手順は DW3000 User Manual と dw3000-ng（BSD-3-Clause、NOTICE 参照）に基づく。
 */
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define DW3K_TS_MASK   0xFFFFFFFFFFull     /* 40bit タイムスタンプ */
#define DW3K_TICK_HZ   63897600000.0       /* 128 × 499.2 MHz（1tick ≒ 15.65ps） */
#define DW3K_DX_RES    512u                /* 遅延送信の分解能 [tick] */

typedef struct {
    void *ctx;
    /* hdr（1〜2B）を送ったあと、data を len バイト書く（write=true）か読む（false）。CSは全体で1回 */
    int  (*xfer)(void *ctx, const uint8_t *hdr, size_t hlen, uint8_t *data, size_t len, bool write);
    /* SPIクロック。初期化中（PLLロック前）は slow（≦7MHz）、以降は fast（≦38MHz） */
    void (*set_fast)(void *ctx, bool fast);
    void (*delay_us)(void *ctx, uint32_t us);
} dw3k_hal_t;

typedef enum {
    DW3K_OK = 0,
    DW3K_ERR_SPI = -1,
    DW3K_ERR_NO_DEVICE = -2,    /* DEV_ID が 0xDECA でない */
    DW3K_ERR_RCINIT = -3,       /* IDLE_RC にならない */
    DW3K_ERR_PLL = -4,          /* PLL がロックしない */
    DW3K_ERR_PGF_CAL = -5,      /* 受信機（PGF）の校正に失敗 */
    DW3K_ERR_TX_LATE = -6,      /* 遅延送信の時刻に間に合わなかった */
    DW3K_ERR_PARAM = -7,
} dw3k_err_t;

typedef struct {
    uint8_t  channel;         /* 5 または 9 */
    uint8_t  preamble_code;   /* 64MHz PRF: 9〜12 */
    uint16_t preamble_len;    /* 64, 128, 256, ...（現状 64/128/256/512/1024 に対応） */
    uint8_t  pac;             /* 4, 8, 16, 32 */
    bool     data_rate_6m8;   /* true: 6.8Mbps, false: 850kbps */
    uint16_t sfd_timeout;     /* 0 なら preamble_len + 1 + 8 - pac */
} dw3k_config_t;

/* packet-spec v0.2.1 の PHY 設定（Ch9, code 9, 128, PAC8, 6.8Mbps, SFD 4z） */
#define DW3K_CONFIG_DEFAULT { .channel = 9, .preamble_code = 9, .preamble_len = 128, .pac = 8, \
                              .data_rate_6m8 = true, .sfd_timeout = 0 }

/* チップの種類で場所が違うレジスタ（DW3000 と QM33） */
typedef struct {
    uint16_t tx_fctrl, dx_time, rx_time, tx_time, tx_antd, chan_ctrl, dgc_lut_0, dgc_dbg;
} dw3k_regmap_t;

typedef struct {
    dw3k_hal_t hal;
    bool qm33;                /* QM33（DW3720 系）なら true。dw3k_init で DEV_ID から決める */
    dw3k_regmap_t r;
    dw3k_config_t cfg;
    uint32_t dev_id;
    /* 初期化で読んだ値（診断用） */
    uint32_t otp_ldo_lo, otp_ldo_hi, otp_bias, otp_xtal, otp_pll_lock, otp_dgc;
    uint32_t pgf_resi, pgf_resq;
    uint16_t tx_fctrl_lo;     /* TX_FCTRL の [15:10]（ビットレート・PSR） */
} dw3k_t;

/* 受信診断 */
typedef struct {
    float fp_pwr;    /* 第1到来波の電力 [dBm] */
    float rx_pwr;    /* 受信電力の合計 [dBm] */
    uint16_t nacc;   /* 累積したプリアンブルのシンボル数 */
    uint8_t dgc;     /* DGCの判定（0〜7） */
} dw3k_diag_t;

/* ---- 低レベル ---- */
int  dw3k_read(dw3k_t *d, uint16_t reg, uint8_t *buf, size_t len);
int  dw3k_write(dw3k_t *d, uint16_t reg, const uint8_t *buf, size_t len);
uint32_t dw3k_read32(dw3k_t *d, uint16_t reg);
uint16_t dw3k_read16(dw3k_t *d, uint16_t reg);
uint8_t  dw3k_read8(dw3k_t *d, uint16_t reg);
void dw3k_write32(dw3k_t *d, uint16_t reg, uint32_t v);
void dw3k_write16(dw3k_t *d, uint16_t reg, uint16_t v);
void dw3k_write8(dw3k_t *d, uint16_t reg, uint8_t v);
void dw3k_modify32(dw3k_t *d, uint16_t reg, uint32_t clear, uint32_t set);
void dw3k_modify16(dw3k_t *d, uint16_t reg, uint16_t clear, uint16_t set);
void dw3k_fast_cmd(dw3k_t *d, uint8_t cmd);
uint32_t dw3k_read_otp(dw3k_t *d, uint16_t addr);

/* QM33（DW3720 系）か。DEV_ID 0xDECA0304（QM33110）/ 0xDECA0314（QM33120）。
 * DW3000（0xDECA0302 / 0xDECA0312）とはレジスタの場所と一部の設定値が違う */
bool dw3k_is_qm33(uint32_t dev_id);

/* ---- 初期化・設定 ---- */
/* ハードリセット（RSTn）はホスト側で行ってから呼ぶ */
int  dw3k_init(dw3k_t *d, const dw3k_hal_t *hal);
int  dw3k_configure(dw3k_t *d, const dw3k_config_t *cfg);
void dw3k_set_antenna_delay(dw3k_t *d, uint16_t rx, uint16_t tx);
/* IRQピンに出す要因（DW3K_ST_* の OR）。0 で無効 */
void dw3k_set_irq_mask(dw3k_t *d, uint64_t mask);
const char *dw3k_strerror(int err);

/* ---- 状態 ---- */
uint64_t dw3k_status(dw3k_t *d);                    /* SYS_STATUS（48bit） */
void dw3k_clear_status(dw3k_t *d, uint64_t mask);
uint32_t dw3k_sys_state(dw3k_t *d);
uint32_t dw3k_sys_time_hi(dw3k_t *d);               /* システム時刻 [39:8] */
void dw3k_trx_off(dw3k_t *d);

/* ---- 受信 ---- */
void dw3k_rx_enable(dw3k_t *d);
/* 受信した1フレームを読む。戻り値: フレーム長（FCS込み）、受信なしで 0、エラーで <0。
 * 読んだあとは状態をクリアするが、受信の再開は呼び出し側で dw3k_rx_enable() する */
int  dw3k_rx_read(dw3k_t *d, uint8_t *buf, size_t cap, uint64_t *rx_ts, dw3k_diag_t *diag);

/* ---- 送信 ---- */
/* data は FCS を除いたフレーム（FCS 2B はチップが付ける） */
int  dw3k_tx_prepare(dw3k_t *d, const uint8_t *data, size_t len);
int  dw3k_tx_now(dw3k_t *d);
/* at: 送信時刻 [tick]（40bit、下位9bitは切り捨てられる）。実際の送信タイムスタンプは
 *     (at & ~0x1FF) + 送信アンテナ遅延 になる */
int  dw3k_tx_delayed(dw3k_t *d, uint64_t at);
/* 送信完了を確認（完了で 1、未完了 0）。完了なら *tx_ts に送信タイムスタンプ */
int  dw3k_tx_done(dw3k_t *d, uint64_t *tx_ts);

#ifdef __cplusplus
}
#endif
