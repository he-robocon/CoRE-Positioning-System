#include "report.h"

#include <math.h>
#include <string.h>

uint16_t crc16_kermit(const uint8_t *d, size_t n)
{
    uint16_t crc = 0;
    for (size_t i = 0; i < n; i++) {
        crc ^= d[i];
        for (int b = 0; b < 8; b++)
            crc = (crc & 1) ? (crc >> 1) ^ 0x8408 : crc >> 1;
    }
    return crc;
}

int frame_payload(const radio_rx_t *rx, int check_fcs, const uint8_t **payload, size_t *plen,
                  int *anchor_id, int *is_master)
{
    if (rx->len < MAC_HDR_LEN + FCS_LEN + 1)
        return -1;
    if (check_fcs) {
        uint16_t fcs = (uint16_t)(rx->frame[rx->len - 2] | rx->frame[rx->len - 1] << 8);
        if (crc16_kermit(rx->frame, rx->len - FCS_LEN) != fcs)
            return -1;
    }
    *payload = rx->frame + MAC_HDR_LEN;
    *plen = rx->len - MAC_HDR_LEN - FCS_LEN;
    if ((*payload)[0] != TYPE_ANCHOR || *plen < 11)
        return 0;
    *anchor_id = (*payload)[2];
    *is_master = ((*payload)[9] & ANCHOR_FLAG_MASTER) != 0;
    return 1;
}

void report_reset(report_t *r) { r->n = 0; }

static int16_t to_cdbm(float dbm)
{
    float v = roundf(dbm * 100.0f);
    return v > 32767 ? 32767 : (v < -32768 ? -32768 : (int16_t)v);
}

int report_add(report_t *r, const radio_rx_t *rx, const uint8_t *payload, size_t plen)
{
    if (r->n >= REPORT_MAX_RECS || plen > RADIO_MAX_FRAME)
        return -1;
    typeof(r->rec[0]) *e = &r->rec[r->n++];
    e->rx_ts = rx->rx_ts & 0xFFFFFFFFFFULL;
    e->fp = to_cdbm(rx->fp_pwr);
    e->rp = to_cdbm(rx->rx_pwr);
    e->cir_q = rx->cir_q;
    e->flags = 0;
    e->len = (uint8_t)plen;
    memcpy(e->payload, payload, plen);
    return 0;
}

static uint8_t *put16(uint8_t *p, uint16_t v) { p[0] = v & 0xFF; p[1] = v >> 8; return p + 2; }

size_t report_encode(const report_t *r, uint32_t host_ms, uint8_t *out, size_t cap)
{
    if (cap < 12)
        return 0;
    uint8_t *p = out;
    *p++ = 'U'; *p++ = 'W';
    *p++ = 1;                    /* ver */
    *p++ = r->node_type;
    *p++ = r->node_id;
    p = put16(p, r->udp_seq);
    for (int i = 0; i < 4; i++)
        *p++ = (uint8_t)(host_ms >> (8 * i));
    *p++ = (uint8_t)r->n;
    for (int k = 0; k < r->n; k++) {
        const typeof(r->rec[0]) *e = &r->rec[k];
        if ((size_t)(p - out) + 12 + e->len > cap)
            return 0;
        for (int i = 0; i < 5; i++)
            *p++ = (uint8_t)(e->rx_ts >> (8 * i));
        p = put16(p, (uint16_t)e->fp);
        p = put16(p, (uint16_t)e->rp);
        *p++ = e->cir_q;
        *p++ = e->flags;
        *p++ = e->len;
        memcpy(p, e->payload, e->len);
        p += e->len;
    }
    return (size_t)(p - out);
}
