#include "config.h"

#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void cfg_defaults(cfg_t *c)
{
    memset(c, 0, sizeof *c);
    c->node_type = NODE_TAG;
    c->node_id = 1;
    snprintf(c->server_host, sizeof c->server_host, "192.168.10.2");
    c->server_port = 47100;
    c->radio = RADIO_DW3K;
    c->fake_listen_port = 47200;
    snprintf(c->spi_dev, sizeof c->spi_dev, "/dev/spidev0.0");
    c->spi_slow_hz = 2000000;
    c->spi_fast_hz = 16000000;
    snprintf(c->gpio_chip, sizeof c->gpio_chip, "/dev/gpiochip0");
    c->pin_irq = 25;
    c->pin_rst = 24;
    c->pin_wakeup = 23;
    c->channel = 9;
    c->preamble_code = 9;
    c->rx_ant_delay = 16385;
    c->tx_ant_delay = 16385;
    c->flush_timeout_ms = 60;
    c->stats_interval_s = 5;
    c->verbose = 0;
}

static char *trim(char *s)
{
    while (isspace((unsigned char)*s))
        s++;
    char *e = s + strlen(s);
    while (e > s && isspace((unsigned char)e[-1]))
        *--e = 0;
    return s;
}

int cfg_load(cfg_t *c, const char *path)
{
    FILE *f = fopen(path, "r");
    if (!f) {
        perror(path);
        return -1;
    }
    char line[256];
    int ln = 0, err = 0;
    while (fgets(line, sizeof line, f)) {
        ln++;
        char *h = strchr(line, '#');
        if (h)
            *h = 0;
        char *eq = strchr(line, '=');
        if (!eq) {
            if (*trim(line))
                fprintf(stderr, "%s:%d: '=' がありません\n", path, ln), err = 1;
            continue;
        }
        *eq = 0;
        char *k = trim(line), *v = trim(eq + 1);
#define S(name) else if (!strcmp(k, #name)) snprintf(c->name, sizeof c->name, "%s", v)
#define I(name) else if (!strcmp(k, #name)) c->name = (typeof(c->name))strtol(v, NULL, 0)
        if (!strcmp(k, "node_type")) {
            if (!strcmp(v, "tag")) c->node_type = NODE_TAG;
            else if (!strcmp(v, "ref")) c->node_type = NODE_REF;
            else fprintf(stderr, "%s:%d: node_type は tag か ref\n", path, ln), err = 1;
        } else if (!strcmp(k, "radio")) {
            if (!strcmp(v, "dw3k") || !strcmp(v, "qorvo")) c->radio = RADIO_DW3K;
            else if (!strcmp(v, "fake")) c->radio = RADIO_FAKE;
            else fprintf(stderr, "%s:%d: radio は dw3k か fake\n", path, ln), err = 1;
        }
        S(server_host); S(spi_dev); S(gpio_chip);
        I(node_id); I(server_port); I(fake_listen_port); I(spi_slow_hz); I(spi_fast_hz);
        I(pin_irq); I(pin_rst); I(pin_wakeup); I(channel); I(preamble_code);
        I(rx_ant_delay); I(tx_ant_delay); I(flush_timeout_ms); I(stats_interval_s); I(verbose);
        else {
            fprintf(stderr, "%s:%d: 不明なキー '%s'\n", path, ln, k);
            err = 1;
        }
#undef S
#undef I
    }
    fclose(f);
    return err ? -1 : 0;
}

void cfg_print(const cfg_t *c)
{
    fprintf(stderr,
            "config: node=%s/%d server=%s:%d radio=%s\n"
            "        spi=%s (%u/%u Hz) gpio=%s irq=%d rst=%d wakeup=%d\n"
            "        ch=%d code=%d rx_ant_delay=%u flush=%dms\n",
            c->node_type == NODE_REF ? "ref" : "tag", c->node_id, c->server_host, c->server_port,
            c->radio == RADIO_FAKE ? "fake" : "dw3k", c->spi_dev, c->spi_slow_hz, c->spi_fast_hz,
            c->gpio_chip, c->pin_irq, c->pin_rst, c->pin_wakeup, c->channel, c->preamble_code,
            c->rx_ant_delay, c->flush_timeout_ms);
}
