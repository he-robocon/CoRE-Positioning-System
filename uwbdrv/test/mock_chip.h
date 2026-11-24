#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef struct mock_chip {
    uint8_t  mem[32][512];      /* レジスタファイル × サブアドレス（バッファは先頭から127B） */
    uint32_t otp[128];
    uint64_t sys_time;
    uint8_t  rxq_frame[128];
    int      rxq_len;
    uint64_t rxq_ts;
    int      tx_len;
    uint8_t  fast_cmds[64];
    int      n_fast, n_xfer, errors, pll_cal_runs, pgf_cal_runs;
    uint16_t last_write_reg;
    bool     spi_fast;
    uint64_t elapsed_us;
    /* 時間・電波のシミュレーション用フック（NULLなら使わない） */
    void *user;
    void (*hook_before_read)(struct mock_chip *m, uint16_t reg);
    void (*hook_fast)(struct mock_chip *m, uint8_t cmd);
    bool external_air;          /* true: 高速コマンドRXで rxq を使わない */
    /* チップの種類で場所が違うレジスタ（mock_init は DW3000、mock_init_qm33 は QM33） */
    bool qm33;
    uint16_t otp_cfg_written;   /* OTP_CFG に書いた値の OR（kick は一度で消えるので書いた記録で確かめる） */
    uint16_t r_tx_fctrl, r_dx_time, r_rx_time, r_tx_time, r_tx_antd;
} mock_chip_t;

void mock_init(mock_chip_t *m);
void mock_init_qm33(mock_chip_t *m);   /* QM33120（DEV_ID 0xDECA0314、DW3720 のレジスタ配置） */
void mock_queue_rx(mock_chip_t *m, const uint8_t *frame, int len, uint64_t ts);
int  mock_xfer(void *ctx, const uint8_t *hdr, size_t hlen, uint8_t *data, size_t len, bool write);
void mock_set_fast(void *ctx, bool fast);
void mock_delay_us(void *ctx, uint32_t us);
uint64_t mock_get(mock_chip_t *m, uint16_t reg, int n);
