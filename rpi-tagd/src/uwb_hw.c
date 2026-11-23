#include "uwb_hw.h"

#include <stdio.h>
#include <time.h>
#include <unistd.h>

static int hal_xfer(void *ctx, const uint8_t *hdr, size_t hlen, uint8_t *data, size_t len, bool write)
{
    uwb_hw_t *h = ctx;
    if (write || len == 0)
        return spi_write(&h->spi, hdr, hlen, data, len);
    return spi_read(&h->spi, hdr, hlen, data, len);
}

static void hal_set_fast(void *ctx, bool fast)
{
    uwb_hw_t *h = ctx;
    spi_set_speed(&h->spi, fast ? h->cfg->spi_fast_hz : h->cfg->spi_slow_hz);
}

static void hal_delay_us(void *ctx, uint32_t us)
{
    (void)ctx;
    struct timespec ts = { .tv_sec = us / 1000000, .tv_nsec = (long)(us % 1000000) * 1000 };
    nanosleep(&ts, NULL);
}

static void hw_reset(uwb_hw_t *h)
{
    /* RSTn は Low に引くだけ。解放は入力に戻す（Highを出力しない） */
    gpio_close(&h->rst);
    gpio_open_output(&h->rst, h->cfg->gpio_chip, (unsigned)h->cfg->pin_rst, 0, "uwb-rst");
    usleep(2000);
    gpio_close(&h->rst);
    gpio_open_input(&h->rst, h->cfg->gpio_chip, (unsigned)h->cfg->pin_rst, "uwb-rst");
    usleep(5000);
}

int uwb_hw_open(uwb_hw_t *h, const cfg_t *cfg)
{
    h->cfg = cfg;
    h->irq.fd = h->rst.fd = h->wakeup.fd = -1;
    if (spi_open(&h->spi, cfg->spi_dev, cfg->spi_slow_hz) < 0)
        return -1;
    if (gpio_open_input(&h->rst, cfg->gpio_chip, (unsigned)cfg->pin_rst, "uwb-rst") < 0 ||
        gpio_open_output(&h->wakeup, cfg->gpio_chip, (unsigned)cfg->pin_wakeup, 0, "uwb-wakeup") < 0 ||
        gpio_open_rising_edge(&h->irq, cfg->gpio_chip, (unsigned)cfg->pin_irq, "uwb-irq") < 0)
        return -1;
    hw_reset(h);
    dw3k_hal_t hal = { .ctx = h, .xfer = hal_xfer, .set_fast = hal_set_fast, .delay_us = hal_delay_us };
    int r = dw3k_init(&h->dw, &hal);
    if (r != DW3K_OK) {
        fprintf(stderr, "dw3k_init: %s (DEV_ID=0x%08x)\n", dw3k_strerror(r), h->dw.dev_id);
        return -1;
    }
    return 0;
}

int uwb_hw_configure(uwb_hw_t *h)
{
    dw3k_config_t c = DW3K_CONFIG_DEFAULT;
    c.channel = (uint8_t)h->cfg->channel;
    c.preamble_code = (uint8_t)h->cfg->preamble_code;
    int r = dw3k_configure(&h->dw, &c);
    if (r != DW3K_OK) {
        fprintf(stderr, "dw3k_configure: %s\n", dw3k_strerror(r));
        return -1;
    }
    dw3k_set_antenna_delay(&h->dw, h->cfg->rx_ant_delay, h->cfg->tx_ant_delay);
    return 0;
}

void uwb_hw_close(uwb_hw_t *h)
{
    if (h->spi.fd > 0)
        dw3k_trx_off(&h->dw);
    gpio_close(&h->irq);
    gpio_close(&h->rst);
    gpio_close(&h->wakeup);
    spi_close(&h->spi);
}

void uwb_hw_print_info(const uwb_hw_t *h)
{
    const dw3k_t *d = &h->dw;
    fprintf(stderr,
            "DEV_ID=0x%08x (model 0x%02x)  OTP: LDO=%08x/%08x BIAS=0x%02x XTAL=0x%02x PLL_LOCK=0x%08x DGC=0x%08x\n"
            "PGF校正: RESI=0x%08x RESQ=0x%08x\n",
            d->dev_id, (d->dev_id >> 8) & 0xFF, d->otp_ldo_lo, d->otp_ldo_hi, d->otp_bias, d->otp_xtal,
            d->otp_pll_lock, d->otp_dgc, d->pgf_resi, d->pgf_resq);
}
