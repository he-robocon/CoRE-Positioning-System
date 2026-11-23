/* 無線の抽象化。実機（自作ドライバ dw3k）と疑似（UDPで流し込み）の2つのバックエンドがある。 */
#pragma once
#include <stdint.h>

#include "config.h"

#define RADIO_MAX_FRAME 127

typedef struct {
    uint64_t rx_ts;        /* 受信タイムスタンプ（40bit、15.65ps/tick） */
    float    fp_pwr;       /* 第1到来波の電力 [dBm] */
    float    rx_pwr;       /* 受信電力の合計 [dBm] */
    uint8_t  cir_q;        /* 品質指標（暫定: 255 - 12*(rx_pwr - fp_pwr)） */
    uint16_t len;          /* フレーム長（FCSを含む） */
    uint8_t  frame[RADIO_MAX_FRAME + 1];
} radio_rx_t;

typedef struct {
    uint32_t rx_ok, rx_err, rx_timeout, reenable;
} radio_stats_t;

typedef struct radio radio_t;

struct radio_ops {
    int  (*fd)(radio_t *r);                       /* poll() で待つ fd */
    int  (*poll_rx)(radio_t *r, radio_rx_t *out); /* 1: 受信あり, 0: なし, <0: エラー */
    void (*close)(radio_t *r);
};

struct radio {
    const struct radio_ops *ops;
    radio_stats_t stats;
};

radio_t *radio_dw3k_open(const cfg_t *cfg);
radio_t *radio_fake_open(const cfg_t *cfg);

static inline uint8_t radio_cir_q(float fp, float rx)
{
    float q = 255.0f - 12.0f * (rx - fp);
    return q < 0 ? 0 : (q > 255 ? 255 : (uint8_t)q);
}
