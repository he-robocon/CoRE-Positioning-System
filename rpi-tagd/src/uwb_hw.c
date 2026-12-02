#include "uwb_hw.h"

#include "log.h"

#include <errno.h>
#include <stdio.h>
#include <string.h>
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

static uint64_t now_us(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000u + (uint64_t)ts.tv_nsec / 1000u;
}

int uwb_reset_pulse(gpio_line_t *rst, const cfg_t *cfg, const char *consumer)
{
    /* RSTn は Low に引くだけ。解放は入力に戻す（Highを出力しない）。
     * 出力のまま解放すると、Pi 5 では Low が残ることがあるので、必ず入力として開き直す */
    gpio_close(rst);
    if (gpio_open_output(rst, cfg->gpio_chip, (unsigned)cfg->pin_rst, 0, consumer) < 0)
        return -1;
    usleep(2000);
    gpio_close(rst);
    return gpio_open_input(rst, cfg->gpio_chip, (unsigned)cfg->pin_rst, consumer);
}

int uwb_wait_dev_id(spi_dev_t *spi, int timeout_ms, uint32_t *dev_id)
{
    const uint8_t hdr[1] = { 0x00 };   /* 短いヘッダで DEV_ID（レジスタ 0x00:0x00） */
    uint64_t t0 = now_us(), limit = t0 + (uint64_t)timeout_ms * 1000u;
    uint32_t v = 0;
    for (;;) {
        uint8_t b[4] = { 0 };
        spi_read(spi, hdr, 1, b, 4);
        v = (uint32_t)b[0] | (uint32_t)b[1] << 8 | (uint32_t)b[2] << 16 | (uint32_t)b[3] << 24;
        uint64_t t = now_us();
        if ((v >> 16) == 0xDECA) {
            if (dev_id)
                *dev_id = v;
            return (int)(t - t0);
        }
        if (t >= limit)
            break;
        usleep(200);
    }
    if (dev_id)
        *dev_id = v;
    return -1;
}

static int hw_reset(uwb_hw_t *h)
{
    if (uwb_reset_pulse(&h->rst, h->cfg, "uwb-rst") < 0)
        return -1;
    /* 起動を待つ。読めなくても続け、dw3k_init() の DEV_ID の確認で分かりやすく止める */
    uint32_t id;
    h->reset_wait_us = uwb_wait_dev_id(&h->spi, 100, &id);
    if (h->reset_wait_us < 0)
        log_warn("uwb: DEV_ID not readable 100 ms after reset (0x%08x)", id);
    return 0;
}

int uwb_hw_open(uwb_hw_t *h, const cfg_t *cfg)
{
    /* 途中で失敗しても uwb_hw_close() を安全に呼べるよう、先に全部「未使用」にしておく */
    memset(h, 0, sizeof *h);
    h->cfg = cfg;
    h->spi.fd = h->irq.fd = h->rst.fd = h->wakeup.fd = -1;
    if (spi_open(&h->spi, cfg->spi_dev, cfg->spi_slow_hz) < 0)
        return -1;
    if (gpio_open_input(&h->rst, cfg->gpio_chip, (unsigned)cfg->pin_rst, "uwb-rst") < 0 ||
        gpio_open_output(&h->wakeup, cfg->gpio_chip, (unsigned)cfg->pin_wakeup, 0, "uwb-wakeup") < 0 ||
        gpio_open_rising_edge(&h->irq, cfg->gpio_chip, (unsigned)cfg->pin_irq, "uwb-irq") < 0)
        return -1;
    if (hw_reset(h) < 0)
        return -1;
    dw3k_hal_t hal = { .ctx = h, .xfer = hal_xfer, .set_fast = hal_set_fast, .delay_us = hal_delay_us };
    int r = dw3k_init(&h->dw, &hal);
    if (r != DW3K_OK) {
        log_err("dw3k_init: %s (DEV_ID=0x%08x)", dw3k_strerror(r), h->dw.dev_id);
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
        log_err("dw3k_configure: %s", dw3k_strerror(r));
        return -1;
    }
    dw3k_set_antenna_delay(&h->dw, h->cfg->rx_ant_delay, h->cfg->tx_ant_delay);
    return 0;
}

void uwb_hw_close(uwb_hw_t *h)
{
    /* dw3k_init() まで進んでいないとドライバの HAL が空（NULL）なので、チップには触らない */
    if (h->spi.fd >= 0 && h->dw.hal.xfer)
        dw3k_trx_off(&h->dw);
    gpio_close(&h->irq);
    gpio_close(&h->rst);
    gpio_close(&h->wakeup);
    spi_close(&h->spi);
}

void uwb_hw_print_info(const uwb_hw_t *h)
{
    const dw3k_t *d = &h->dw;
    log_info("DEV_ID=0x%08x (model 0x%02x)  OTP: LDO=%08x/%08x BIAS=0x%02x XTAL=0x%02x PLL_LOCK=0x%08x DGC=0x%08x",
             d->dev_id, (d->dev_id >> 8) & 0xFF, d->otp_ldo_lo, d->otp_ldo_hi, d->otp_bias, d->otp_xtal,
             d->otp_pll_lock, d->otp_dgc);
    log_info("PGF calibration: RESI=0x%08x RESQ=0x%08x  time from reset to ready %.1f ms", d->pgf_resi, d->pgf_resq,
             h->reset_wait_us / 1000.0);
}

/* ---- 起動前の確認 ----------------------------------------------------------- */
int uwb_hw_precheck(const cfg_t *cfg, FILE *err)
{
    int n = 0;
    if (access(cfg->spi_dev, R_OK | W_OK) < 0) {
        if (errno == ENOENT)
            fprintf(err, "config: spi_dev = %s: not found -> check that SPI is enabled (raspi-config) and the device number\n",
                    cfg->spi_dev);
        else
            fprintf(err, "config: spi_dev = %s: cannot use: %s -> run as root or in the spi group\n", cfg->spi_dev,
                    strerror(errno));
        n++;
    }
    char label[64] = "";
    int lines = gpio_chip_info(cfg->gpio_chip, label, sizeof label);
    if (lines < 0) {
        fprintf(err, "config: gpio_chip = %s: cannot open: %s -> the chip number of the 40-pin header depends on the OS (Pi 5 + Ubuntu 24.04: /dev/gpiochip4)\n",
                cfg->gpio_chip, strerror(errno));
        return n + 1;
    }
    if (strncmp(label, "pinctrl-", 8))
        fprintf(err, "warning: gpio_chip = %s is '%s' -> the 40-pin header chip is pinctrl-rp1 / pinctrl-bcm2711 etc.\n",
                cfg->gpio_chip, label);
    const struct { const char *name; int pin; } P[3] = {
        { "pin_irq", cfg->pin_irq }, { "pin_rst", cfg->pin_rst }, { "pin_wakeup", cfg->pin_wakeup } };
    for (int i = 0; i < 3; i++) {
        char who[64] = "";
        if (P[i].pin >= lines) {
            fprintf(err, "config: %s = %d: %s (%s) has only %d lines\n", P[i].name, P[i].pin,
                    cfg->gpio_chip, label, lines);
            n++;
            continue;
        }
        int u = gpio_line_user(cfg->gpio_chip, (unsigned)P[i].pin, who, sizeof who);
        if (u == 1) {
            fprintf(err, "config: %s = %d: GPIO%d is already used by '%s'", P[i].name, P[i].pin, P[i].pin,
                    who[0] ? who : "?");
            if (!strncmp(who, "uwb-", 4))
                fprintf(err, " -> uwb-tagd or uwb-probe is already running; stop it first: pkill -x uwb-tagd");
            else if (strstr(who, "spi") || strstr(who, "CS"))
                fprintf(err, " -> taken by an SPI chip select; add "
                             "dtoverlay=spi0-1cs to /boot/firmware/config.txt and reboot");
            fputc('\n', err);
            n++;
        } else if (u < 0) {
            fprintf(err, "config: %s = %d: cannot read the state of GPIO%d: %s\n", P[i].name, P[i].pin, P[i].pin,
                    strerror(errno));
            n++;
        }
    }
    return n;
}
