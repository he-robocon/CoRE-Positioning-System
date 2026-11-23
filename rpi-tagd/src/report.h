/* packet-spec v0.2.1 の UWBフレーム解析と、Tag→サーバのUDP報告の組み立て */
#pragma once
#include <stddef.h>
#include <stdint.h>

#include "radio.h"

#define MAC_HDR_LEN      9
#define FCS_LEN          2
#define TYPE_ANCHOR      0x01
#define ANCHOR_FLAG_MASTER 0x01
#define REPORT_MAX_RECS  16
#define REPORT_MAX_BYTES (12 + REPORT_MAX_RECS * (12 + RADIO_MAX_FRAME))

uint16_t crc16_kermit(const uint8_t *d, size_t n);

/* フレームを検証してペイロードを取り出す。Anchorパケットなら 1、それ以外 0、壊れていれば -1 */
int frame_payload(const radio_rx_t *rx, int check_fcs, const uint8_t **payload, size_t *plen,
                  int *anchor_id, int *is_master);

typedef struct {
    uint8_t  node_type, node_id;
    uint16_t udp_seq;
    int      n;
    struct {
        uint64_t rx_ts;
        int16_t  fp, rp;     /* 0.01 dBm */
        uint8_t  cir_q, flags, len;
        uint8_t  payload[RADIO_MAX_FRAME];
    } rec[REPORT_MAX_RECS];
} report_t;

void   report_reset(report_t *r);
int    report_add(report_t *r, const radio_rx_t *rx, const uint8_t *payload, size_t plen);
size_t report_encode(const report_t *r, uint32_t host_ms, uint8_t *out, size_t cap);
