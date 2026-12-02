/* 実機バックエンド：自作ドライバ dw3k（../uwbdrv）で Stamp UWB を動かす。
 *
 * 受信は「常時受信 → IRQ（受信成功・エラー）→ 読み出し → すぐ再受信」。
 * 受信エラーのときはチップが自動で受信を再開する（SYS_CFG.RXAUTR）。
 */
#include <stdio.h>
#include <stdlib.h>

#include "dw3k_regs.h"
#include "log.h"
#include "radio.h"
#include "uwb_hw.h"

typedef struct {
    radio_t base;
    uwb_hw_t hw;
} dw3k_radio_t;

static int r_fd(radio_t *r) { return ((dw3k_radio_t *)r)->hw.irq.fd; }

static int r_poll_rx(radio_t *r, radio_rx_t *out)
{
    dw3k_radio_t *q = (dw3k_radio_t *)r;
    gpio_drain_events(&q->hw.irq);
    uint64_t ts = 0;
    dw3k_diag_t dg;
    int n = dw3k_rx_read(&q->hw.dw, out->frame, sizeof out->frame, &ts, &dg);
    if (n > 0) {
        dw3k_rx_enable(&q->hw.dw);
        out->len = (uint16_t)n;
        out->rx_ts = ts;
        out->fp_pwr = dg.fp_pwr;
        out->rx_pwr = dg.rx_pwr;
        out->cir_q = radio_cir_q(dg.fp_pwr, dg.rx_pwr);
        r->stats.rx_ok++;
        return 1;
    }
    if (n < 0)
        r->stats.rx_err++;
    return 0;
}

static void r_close(radio_t *r)
{
    dw3k_radio_t *q = (dw3k_radio_t *)r;
    uwb_hw_close(&q->hw);
    free(q);
}

static const struct radio_ops ops = { r_fd, r_poll_rx, r_close };

radio_t *radio_dw3k_open(const cfg_t *cfg)
{
    dw3k_radio_t *q = calloc(1, sizeof *q);
    q->base.ops = &ops;
    if (uwb_hw_open(&q->hw, cfg) < 0 || uwb_hw_configure(&q->hw) < 0) {
        uwb_hw_close(&q->hw);
        free(q);
        return NULL;
    }
    uwb_hw_print_info(&q->hw);
    dw3k_set_irq_mask(&q->hw.dw, DW3K_ST_RXFCG | DW3K_ST_RX_ERR);
    dw3k_clear_status(&q->hw.dw, DW3K_ST_ALL_RX);
    dw3k_rx_enable(&q->hw.dw);
    log_notice("dw3k: receiving (ch%d, code %d)", cfg->channel, cfg->preamble_code);
    return &q->base;
}
