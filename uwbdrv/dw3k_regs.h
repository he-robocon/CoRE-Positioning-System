/* DW3000系（QM33120W を含む）のレジスタ定義：このドライバで使うものだけ。
 *
 * アドレスは「レジスタファイルID（5bit）: サブアドレス（7bit）」。
 * 値は DW3000 User Manual と、オープンソースの Rust ドライバ dw3000-ng
 * （BSD-3-Clause, (c) 2023 Fan Jiang、NOTICE 参照）を突き合わせたもの。
 */
#pragma once

#define DW3K_REG(file, sub) ((uint16_t)(((file) << 8) | (sub)))
#define DW3K_FILE(reg)      ((uint8_t)((reg) >> 8))
#define DW3K_SUB(reg)       ((uint8_t)((reg) & 0x7F))

/* ---- 0x00: 一般設定・状態 -------------------------------------------- */
#define DW3K_DEV_ID       DW3K_REG(0x00, 0x00)  /* 4B: [31:16] RIDTAG=0xDECA, [15:8] MODEL, [7:4] VER, [3:0] REV */
#define DW3K_SYS_CFG      DW3K_REG(0x00, 0x10)  /* 4B */
#define DW3K_SYS_TIME     DW3K_REG(0x00, 0x1C)  /* 4B: システム時刻の上位32bit（[39:8]） */
#define DW3K_TX_FCTRL     DW3K_REG(0x00, 0x24)  /* 6B */
#define DW3K_DX_TIME      DW3K_REG(0x00, 0x2C)  /* 4B: 遅延送受信の時刻 [39:8]（最下位bitは無視される） */
#define DW3K_RX_FWTO      DW3K_REG(0x00, 0x34)  /* 3B */
#define DW3K_SYS_ENABLE   DW3K_REG(0x00, 0x3C)  /* 6B: IRQピンに出す要因のマスク */
#define DW3K_SYS_STATUS   DW3K_REG(0x00, 0x44)  /* 6B: 1を書くとクリア */
#define DW3K_RX_FINFO     DW3K_REG(0x00, 0x4C)  /* 4B: [9:0] RXFLEN（FCS込み） */
#define DW3K_RX_TIME      DW3K_REG(0x00, 0x64)  /* 5B: 受信タイムスタンプ（アンテナ遅延補正済み） */
#define DW3K_TX_TIME      DW3K_REG(0x00, 0x74)  /* 5B: 送信タイムスタンプ */

/* ---- QM33（DW3720 系、DEV_ID 0xDECA0304 / 0xDECA0314）で場所が違うレジスタ ----------------
 * Qorvo の DW3_QM33 SDK（dw3720_deca_regs.h / dw3720_deca_vals.h）と照合（2026-11-24）。
 * 上の DW3K_TX_FCTRL などは DW3000 の場所。ドライバはチップに合わせて d->r（dw3k_regmap_t）を使う */
#define DW3K_Q_TX_FCTRL   DW3K_REG(0x00, 0x20)
#define DW3K_Q_DX_TIME    DW3K_REG(0x00, 0x28)
#define DW3K_Q_RX_TIME    DW3K_REG(0x00, 0x60)
#define DW3K_Q_TX_TIME    DW3K_REG(0x00, 0x70)
#define DW3K_Q_TX_ANTD    DW3K_REG(0x00, 0x7C)  /* DW3000 の TX_ANTD（0x01:0x04）は QM33 では TX_POWER */
#define DW3K_Q_CHAN_CTRL  DW3K_REG(0x01, 0x08)
#define DW3K_Q_DGC_CFG2   DW3K_REG(0x03, 0x24)
#define DW3K_Q_DGC_LUT_0  DW3K_REG(0x03, 0x2C)
#define DW3K_Q_DGC_DBG    DW3K_REG(0x03, 0x54)
#define DW3K_Q_TX_CTRL_LO DW3K_REG(0x07, 0x18)

/* SYS_CFG のビット */
#define DW3K_SYS_CFG_DIS_DRXB    (1u << 3)   /* ダブルバッファ無効 */
#define DW3K_SYS_CFG_PHR_MODE    (1u << 4)
#define DW3K_SYS_CFG_PHR_6M8     (1u << 5)
#define DW3K_SYS_CFG_CIA_IPATOV  (1u << 7)
#define DW3K_SYS_CFG_RXWTOE      (1u << 9)
#define DW3K_SYS_CFG_RXAUTR      (1u << 10)  /* 受信エラー後に自動で受信を再開 */
#define DW3K_SYS_CFG_CP_SPC_MASK (3u << 12)
#define DW3K_SYS_CFG_CP_SDC      (1u << 15)
#define DW3K_SYS_CFG_PDOA_MASK   (3u << 16)

/* SYS_STATUS / SYS_ENABLE のビット（共通） */
#define DW3K_ST_CPLOCK   (1ull << 1)
#define DW3K_ST_TXFRB    (1ull << 4)
#define DW3K_ST_TXPRS    (1ull << 5)
#define DW3K_ST_TXPHS    (1ull << 6)
#define DW3K_ST_TXFRS    (1ull << 7)
#define DW3K_ST_RXPRD    (1ull << 8)
#define DW3K_ST_RXSFDD   (1ull << 9)
#define DW3K_ST_CIADONE  (1ull << 10)
#define DW3K_ST_RXPHD    (1ull << 11)
#define DW3K_ST_RXPHE    (1ull << 12)
#define DW3K_ST_RXFR     (1ull << 13)
#define DW3K_ST_RXFCG    (1ull << 14)
#define DW3K_ST_RXFCE    (1ull << 15)
#define DW3K_ST_RXFSL    (1ull << 16)
#define DW3K_ST_RXFTO    (1ull << 17)
#define DW3K_ST_CIAERR   (1ull << 18)
#define DW3K_ST_VWARN    (1ull << 19)
#define DW3K_ST_RXOVRR   (1ull << 20)
#define DW3K_ST_RXPTO    (1ull << 21)
#define DW3K_ST_SPIRDY   (1ull << 23)
#define DW3K_ST_RCINIT   (1ull << 24)
#define DW3K_ST_PLL_HILO (1ull << 25)
#define DW3K_ST_RXSTO    (1ull << 26)
#define DW3K_ST_HPDWARN  (1ull << 27)
#define DW3K_ST_ARFE     (1ull << 29)

#define DW3K_ST_ALL_TX  (DW3K_ST_TXFRB | DW3K_ST_TXPRS | DW3K_ST_TXPHS | DW3K_ST_TXFRS)
#define DW3K_ST_RX_ERR  (DW3K_ST_RXPHE | DW3K_ST_RXFCE | DW3K_ST_RXFSL | DW3K_ST_CIAERR | \
                         DW3K_ST_RXOVRR | DW3K_ST_RXSTO | DW3K_ST_ARFE)
#define DW3K_ST_RX_TO   (DW3K_ST_RXFTO | DW3K_ST_RXPTO)
#define DW3K_ST_ALL_RX  (DW3K_ST_RXPRD | DW3K_ST_RXSFDD | DW3K_ST_CIADONE | DW3K_ST_RXPHD | \
                         DW3K_ST_RXFR | DW3K_ST_RXFCG | DW3K_ST_RX_ERR | DW3K_ST_RX_TO)

/* ---- 0x01 ------------------------------------------------------------- */
#define DW3K_TX_ANTD      DW3K_REG(0x01, 0x04)  /* 2B: 送信アンテナ遅延 */
#define DW3K_TX_POWER     DW3K_REG(0x01, 0x0C)  /* 4B */
#define DW3K_CHAN_CTRL    DW3K_REG(0x01, 0x14)  /* 2B: [0] ch(0=5,1=9) [2:1] SFD [7:3] TX code [12:8] RX code */

/* ---- 0x02 / 0x03 / 0x04: STS・DGC・RX校正 ------------------------------ */
#define DW3K_STS_CFG      DW3K_REG(0x02, 0x00)  /* 2B */
#define DW3K_DGC_CFG      DW3K_REG(0x03, 0x18)  /* 2B: [0] RX_TUNE_EN [14:9] THR_64 */
#define DW3K_DGC_CFG0     DW3K_REG(0x03, 0x1C)
#define DW3K_DGC_CFG1     DW3K_REG(0x03, 0x20)
#define DW3K_DGC_LUT_0    DW3K_REG(0x03, 0x38)  /* LUT_0..6 は 4B 間隔 */
#define DW3K_DGC_DBG      DW3K_REG(0x03, 0x60)  /* [30:28] DGC_DECISION */
#define DW3K_RX_CAL       DW3K_REG(0x04, 0x0C)  /* [1:0] CAL_MODE [7:4] CAL_EN [19:16] COMP_DLY */
#define DW3K_RX_CAL_RESI  DW3K_REG(0x04, 0x14)
#define DW3K_RX_CAL_RESQ  DW3K_REG(0x04, 0x1C)
#define DW3K_RX_CAL_STS   DW3K_REG(0x04, 0x20)  /* 1B */

/* ---- 0x06 / 0x07: 受信チューニング・RF ---------------------------------- */
#define DW3K_DTUNE0       DW3K_REG(0x06, 0x00)  /* 2B: [1:0] PAC (0=8,1=16,2=32,3=4) [4] DT0B4 */
#define DW3K_RX_SFD_TOC   DW3K_REG(0x06, 0x02)  /* 2B */
#define DW3K_DTUNE3       DW3K_REG(0x06, 0x0C)
#define DW3K_DTUNE4       DW3K_REG(0x06, 0x10)  /* [31:24] */
#define DW3K_RF_TX_CTRL_1 DW3K_REG(0x07, 0x1A)  /* 1B */
#define DW3K_RF_TX_CTRL_2 DW3K_REG(0x07, 0x1C)
#define DW3K_LDO_CTRL     DW3K_REG(0x07, 0x48)
#define DW3K_LDO_RLOAD    DW3K_REG(0x07, 0x51)  /* 1B */

/* ---- 0x09: PLL・水晶 ----------------------------------------------------- */
#define DW3K_PLL_CFG      DW3K_REG(0x09, 0x00)  /* 2B */
#define DW3K_PLL_CC       DW3K_REG(0x09, 0x04)  /* 4B */
#define DW3K_PLL_CAL      DW3K_REG(0x09, 0x08)  /* 2B: [1] USE_OLD [7:4] PLL_CFG_LD [8] CAL_EN */
#define DW3K_XTAL         DW3K_REG(0x09, 0x14)  /* 1B */

/* ---- 0x0B: OTP ----------------------------------------------------------- */
#define DW3K_OTP_ADDR     DW3K_REG(0x0B, 0x04)  /* [10:0] */
#define DW3K_OTP_CFG      DW3K_REG(0x0B, 0x08)  /* 2B */
#define DW3K_OTP_RDATA    DW3K_REG(0x0B, 0x10)
#define DW3K_OTP_MAN       (1u << 0)
#define DW3K_OTP_READ      (1u << 1)
#define DW3K_OTP_DGC_KICK  (1u << 6)
#define DW3K_OTP_LDO_KICK  (1u << 7)
#define DW3K_OTP_BIAS_KICK (1u << 8)
#define DW3K_OTP_OPS_KICK  (1u << 10)
#define DW3K_OTP_OPS_SEL_SHIFT 11
#define DW3K_OTP_DGC_SEL   (1u << 13)

/* OTPのアドレス */
#define DW3K_OTPA_LDOTUNE_LO 0x04
#define DW3K_OTPA_LDOTUNE_HI 0x05
#define DW3K_OTPA_BIASTUNE   0x0A
#define DW3K_OTPA_XTAL_TRIM  0x1E
#define DW3K_OTPA_DGC_CFG    0x20
#define DW3K_OTPA_PLL_LOCK   0x35

/* ---- 0x0C: 受信診断（CIA） ---------------------------------------------- */
#define DW3K_IP_DIAG_1    DW3K_REG(0x0C, 0x2C)  /* [16:0] チャネル面積 C */
#define DW3K_IP_DIAG_2    DW3K_REG(0x0C, 0x30)  /* [21:0] F1 */
#define DW3K_IP_DIAG_3    DW3K_REG(0x0C, 0x34)  /* [21:0] F2 */
#define DW3K_IP_DIAG_4    DW3K_REG(0x0C, 0x38)  /* [21:0] F3 */
#define DW3K_IP_DIAG_12   DW3K_REG(0x0C, 0x58)  /* [11:0] 累積シンボル数 N */
#define DW3K_CIA_CONF     DW3K_REG(0x0E, 0x00)  /* [15:0] 受信アンテナ遅延 [20] MINDIAG */

/* ---- 0x0F / 0x11: 状態・電源管理 ---------------------------------------- */
#define DW3K_EVC_CTRL     DW3K_REG(0x0F, 0x00)
#define DW3K_EVC_HPW      DW3K_REG(0x0F, 0x18)
#define DW3K_SYS_STATE    DW3K_REG(0x0F, 0x30)  /* [3:0] TX [11:8] RX [23:16] PMSC */
#define DW3K_CLK_CTRL     DW3K_REG(0x11, 0x04)
#define DW3K_SEQ_CTRL     DW3K_REG(0x11, 0x08)  /* [8] AINIT2IDLE [23] FORCE2INIT */
#define DW3K_BIAS_CTRL    DW3K_REG(0x11, 0x1F)  /* 2B */

/* ---- バッファ ------------------------------------------------------------ */
#define DW3K_RX_BUFFER_0  DW3K_REG(0x12, 0x00)
#define DW3K_TX_BUFFER    DW3K_REG(0x14, 0x00)

/* CLK_CTRL で PLL 校正前にクリアするビット（SYS/RX/TX_CLK, ACC/CIA/SAR/ACC_MCLK） */
#define DW3K_CLK_CTRL_AUTO_MASK 0x0000857Fu

/* ---- 高速コマンド -------------------------------------------------------- */
#define DW3K_CMD_TXRXOFF 0x00
#define DW3K_CMD_TX      0x01
#define DW3K_CMD_RX      0x02
#define DW3K_CMD_DTX     0x03
#define DW3K_CMD_DRX     0x04
#define DW3K_CMD_CLR_IRQS 0x12

/* ---- チャネル9の推奨値 --------------------------------------------------- */
#define DW3K_CH9_RF_TX_CTRL_2 0x1C010034u
#define DW3K_CH9_PLL_CFG      0x0F3Cu
#define DW3K_CH5_RF_TX_CTRL_2 0x1C071134u
#define DW3K_CH5_PLL_CFG      0x1F3Cu
/* QM33 で値が違うもの（SDK の dw3720_deca_vals.h） */
#define DW3K_Q_CH9_RF_TX_CTRL_2 0x1C020034u
#define DW3K_Q_CH5_RF_TX_CTRL_2 0x1C081134u
#define DW3K_Q_TX_CTRL_LO_DEF   0x040E0763u
#define DW3K_Q_PD_THRESH        0xAF5F584Cu   /* DTUNE3（STS のデータなしモード以外） */
#define DW3K_Q_DGC_CFG0         0x00000240u   /* OTP にこの値があれば DGC は OTP から読み込む */
#define DW3K_Q_DGC_CFG1         0x1A491248u
#define DW3K_Q_DGC_CFG2_VAL     0x2DB248DBu
/* QM33 の OTP_CFG のビット（DW3000 と位置が違う） */
#define DW3K_Q_OTP_DGC_SEL      (1u << 7)
#define DW3K_Q_OTP_DGC_KICK     (1u << 8)
#define DW3K_Q_OTP_LDO_KICK     (1u << 9)
#define DW3K_Q_OTP_BIAS_KICK    (1u << 10)
#define DW3K_Q_OTP_OPS_KICK     (1u << 11)
#define DW3K_Q_OTP_OPS_SEL_SHIFT 12
