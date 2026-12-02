/* 設定ファイルの読み込みと検査。
 *
 * 誤りは起動時に全部まとめて「ファイル:行: キー: 何が悪いか（使える範囲）」で出して止める
 * （1つ直すたびに次の誤りが出る、を避ける）。ハードには触らないので、実機なしでテストできる
 * （test/test_config.c）。ハードを使う確認（spidev・GPIO が使えるか）は uwb_hw_precheck()。 */
#include "config.h"

#include "log.h"

#include <arpa/inet.h>
#include <ctype.h>
#include <errno.h>
#include <stddef.h>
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
    /* HAT の回路図（J2）から読んだ値。記号のピン番号は奇数・偶数が実機と入れ替わっている
     * （裏から見た向き）と読んだ。実物でテスターの確認が必要（README の配線の表） */
    c->pin_irq = 7;      /* ヘッダ26番。SPI0 の CE1 なので config.txt に dtoverlay=spi0-1cs が必要 */
    c->pin_rst = 25;     /* ヘッダ22番 */
    c->pin_wakeup = 1;   /* ヘッダ28番（ID_SC。HAT の EEPROM は載せない前提） */
    /* HAT の他の信号: UART4（12, 13）、UART0（14, 15）、DOWN（23）、HALT（24） */
    static const int hat_reserved[] = { 12, 13, 14, 15, 23, 24 };
    c->n_reserved = (int)(sizeof hat_reserved / sizeof hat_reserved[0]);
    memcpy(c->reserved_pins, hat_reserved, sizeof hat_reserved);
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

/* 整数として最後まで読めたときだけ 0。"25a"・"abc"・空は -1。
 * 先頭が 0x なら16進、それ以外は10進（"08" を8進として誤読しない） */
static int parse_long(const char *v, long *out)
{
    if (!*v)
        return -1;
    int base = (v[0] == '0' && (v[1] == 'x' || v[1] == 'X')) ? 16 : 10;
    char *end;
    errno = 0;
    long x = strtol(v, &end, base);
    if (errno || *end || end == v)
        return -1;
    *out = x;
    return 0;
}

/* ---- キーの表 ------------------------------------------------------------ */
enum kt { K_INT, K_U16, K_U32, K_STR, K_NODE_TYPE, K_RADIO, K_PINLIST };

typedef struct {
    const char *name;
    enum kt type;
    size_t off;
    size_t size;      /* K_STR: バッファの大きさ */
    long min, max;    /* 数値の範囲 */
    const char *hint; /* 範囲の説明（誤りのときに出す） */
} key_t_;

#define F(name) offsetof(cfg_t, name)
static const key_t_ KEYS[] = {
    { "node_type", K_NODE_TYPE, F(node_type), 0, 0, 0, "tag or ref" },
    { "node_id", K_INT, F(node_id), 0, 0, 255, "0-255 (tags: 1-10, reference: 100)" },
    { "server_host", K_STR, F(server_host), sizeof(((cfg_t *)0)->server_host), 0, 0, NULL },
    { "server_port", K_INT, F(server_port), 0, 1, 65535, "1-65535" },
    { "radio", K_RADIO, F(radio), 0, 0, 0, "dw3k or fake" },
    { "fake_listen_port", K_INT, F(fake_listen_port), 0, 1, 65535, "1-65535" },
    { "spi_dev", K_STR, F(spi_dev), sizeof(((cfg_t *)0)->spi_dev), 0, 0, NULL },
    { "spi_slow_hz", K_U32, F(spi_slow_hz), 0, 100000, 7000000, "100000-7000000 (7 MHz or less before the PLL locks)" },
    { "spi_fast_hz", K_U32, F(spi_fast_hz), 0, 100000, 38000000, "100000-38000000 (chip limit: 38 MHz)" },
    { "gpio_chip", K_STR, F(gpio_chip), sizeof(((cfg_t *)0)->gpio_chip), 0, 0, NULL },
    { "pin_irq", K_INT, F(pin_irq), 0, 0, CFG_GPIO_MAX, "BCM number 0-27" },
    { "pin_rst", K_INT, F(pin_rst), 0, 0, CFG_GPIO_MAX, "BCM number 0-27" },
    { "pin_wakeup", K_INT, F(pin_wakeup), 0, 0, CFG_GPIO_MAX, "BCM number 0-27" },
    { "reserved_pins", K_PINLIST, F(reserved_pins), 0, 0, CFG_GPIO_MAX, "BCM numbers 0-27 separated by spaces or commas (up to 16)" },
    { "channel", K_INT, F(channel), 0, 5, 9, "5 or 9" },
    { "preamble_code", K_INT, F(preamble_code), 0, 9, 12, "9-12 (64 MHz PRF codes)" },
    { "rx_ant_delay", K_U16, F(rx_ant_delay), 0, 0, 65535, "0-65535 [tick]" },
    { "tx_ant_delay", K_U16, F(tx_ant_delay), 0, 0, 65535, "0-65535 [tick]" },
    { "flush_timeout_ms", K_INT, F(flush_timeout_ms), 0, 5, 1000, "5-1000 [ms]" },
    { "stats_interval_s", K_INT, F(stats_interval_s), 0, 0, 3600, "0-3600 [s] (0 disables)" },
    { "verbose", K_INT, F(verbose), 0, 0, 3, "0-3" },
};
#undef F
#define NKEYS ((int)(sizeof KEYS / sizeof KEYS[0]))

static int set_key(cfg_t *c, const key_t_ *k, const char *v, const char **why)
{
    char *p = (char *)c + k->off;
    long x;
    switch (k->type) {
    case K_NODE_TYPE:
        if (!strcmp(v, "tag")) *(int *)p = NODE_TAG;
        else if (!strcmp(v, "ref")) *(int *)p = NODE_REF;
        else return -1;
        return 0;
    case K_RADIO:
        if (!strcmp(v, "dw3k") || !strcmp(v, "qorvo")) *(int *)p = RADIO_DW3K;
        else if (!strcmp(v, "fake")) *(int *)p = RADIO_FAKE;
        else return -1;
        return 0;
    case K_STR:
        if (!*v) { *why = "empty"; return -1; }
        if (strlen(v) >= k->size) { *why = "too long"; return -1; }
        memcpy(p, v, strlen(v) + 1);
        return 0;
    case K_PINLIST: {
        int pins[CFG_MAX_RESERVED], n = 0;
        char buf[256];
        snprintf(buf, sizeof buf, "%s", v);
        for (char *save = NULL, *t = strtok_r(buf, " \t,", &save); t; t = strtok_r(NULL, " \t,", &save)) {
            if (n >= CFG_MAX_RESERVED || parse_long(t, &x) < 0 || x < k->min || x > k->max)
                return -1;
            pins[n++] = (int)x;
        }
        memcpy(c->reserved_pins, pins, sizeof pins);
        c->n_reserved = n;
        return 0;
    }
    default:
        if (parse_long(v, &x) < 0) { *why = "not an integer"; return -1; }
        if (x < k->min || x > k->max) { *why = "out of range"; return -1; }
        if (k->type == K_INT) *(int *)p = (int)x;
        else if (k->type == K_U16) *(uint16_t *)p = (uint16_t)x;
        else *(uint32_t *)p = (uint32_t)x;
        return 0;
    }
}

int cfg_load(cfg_t *c, const char *path, FILE *err)
{
    FILE *f = fopen(path, "r");
    if (!f) {
        fprintf(err, "%s: cannot open: %s\n", path, strerror(errno));
        return 1;
    }
    char line[256];
    int ln = 0, nerr = 0, seen_at[NKEYS];
    memset(seen_at, 0, sizeof seen_at);
#define ERR(...) do { fprintf(err, "%s:%d: ", path, ln); fprintf(err, __VA_ARGS__); fputc('\n', err); nerr++; } while (0)
    while (fgets(line, sizeof line, f)) {
        ln++;
        size_t L = strlen(line);
        if (L == sizeof line - 1 && line[L - 1] != '\n' && !feof(f)) {
            /* 長すぎる行は残りを読み捨てて、次の行として誤読しない */
            int ch;
            while ((ch = fgetc(f)) != EOF && ch != '\n')
                ;
            if (*trim(line) == '#')
                continue;   /* 長いコメントは問題なし */
            ERR("line too long (max %zu characters)", sizeof line - 2);
            continue;
        }
        char *h = strchr(line, '#');
        if (h)
            *h = 0;
        char *eq = strchr(line, '=');
        if (!eq) {
            if (*trim(line))
                ERR("missing '=' (format: key = value)");
            continue;
        }
        *eq = 0;
        char *k = trim(line), *v = trim(eq + 1);
        int i;
        for (i = 0; i < NKEYS && strcmp(KEYS[i].name, k); i++)
            ;
        if (i == NKEYS) {
            ERR("unknown key '%s'", k);
            continue;
        }
        if (seen_at[i]) {
            ERR("%s: also on line %d (each key only once)", k, seen_at[i]);
            continue;
        }
        seen_at[i] = ln;
        const char *why = "invalid value";
        if (set_key(c, &KEYS[i], v, &why) < 0)
            ERR("%s = '%s': %s%s%s%s", k, v, why, KEYS[i].hint ? " (" : "", KEYS[i].hint ? KEYS[i].hint : "",
                KEYS[i].hint ? ")" : "");
    }
#undef ERR
    fclose(f);
    return nerr;
}

/* ---- 組み合わせの検査 ------------------------------------------------------ */

/* "192.168.10.2"・"fe80::1" か、ホスト名として正しい書式か。名前が引けるかはここでは見ない
 * （起動時に DNS がまだ使えないことがあるので、設定の誤りとは分ける） */
static const char *host_problem(const char *s)
{
    unsigned char a[16];
    if (inet_pton(AF_INET, s, a) == 1 || inet_pton(AF_INET6, s, a) == 1)
        return NULL;
    if (strspn(s, "0123456789.") == strlen(s))
        return "not a valid IPv4 address";
    if (strchr(s, ':'))
        return "not a valid IPv6 address";
    size_t n = strlen(s);
    if (n == 0 || n > 253)
        return "length must be 1-253 characters";
    for (const char *p = s; *p;) {
        const char *e = strchr(p, '.');
        size_t L = e ? (size_t)(e - p) : strlen(p);
        if (L == 0 || L > 63 || p[0] == '-' || p[L - 1] == '-')
            return "not a valid host name (label length, or '-' at the start or end of a label)";
        for (size_t i = 0; i < L; i++)
            if (!isalnum((unsigned char)p[i]) && p[i] != '-')
                return "host name has a character that is not allowed (letters, digits, '-' and '.' only)";
        p += L + (e ? 1 : 0);
        if (e && !*p)
            break;   /* 末尾の '.'（FQDN）は許す */
    }
    return NULL;
}

/* spidev の名前から SPI のピン（BCM）を求める。分からなければ 0 を返す */
static int spi_pins(const char *dev, int pins[4])
{
    int bus, cs;
    if (sscanf(dev, "/dev/spidev%d.%d", &bus, &cs) != 2)
        return 0;
    if (bus == 0 && (cs == 0 || cs == 1)) {
        pins[0] = 9; pins[1] = 10; pins[2] = 11; pins[3] = cs == 0 ? 8 : 7;   /* MISO MOSI SCLK CEx */
        return 4;
    }
    if (bus == 1 && cs >= 0 && cs <= 2) {
        static const int ce[3] = { 18, 17, 16 };
        pins[0] = 19; pins[1] = 20; pins[2] = 21; pins[3] = ce[cs];
        return 4;
    }
    return 0;
}

int cfg_validate(const cfg_t *c, FILE *err)
{
    int nerr = 0;
#define ERR(...) do { fprintf(err, "config: "); fprintf(err, __VA_ARGS__); fputc('\n', err); nerr++; } while (0)
    const char *hp = host_problem(c->server_host);
    if (hp)
        ERR("server_host = '%s': %s", c->server_host, hp);
    if (c->channel != 5 && c->channel != 9)
        ERR("channel = %d: 5 or 9", c->channel);

    if (c->radio == RADIO_DW3K) {
        if (strncmp(c->spi_dev, "/dev/", 5))
            ERR("spi_dev = '%s': write it as /dev/spidevB.C", c->spi_dev);
        if (strncmp(c->gpio_chip, "/dev/", 5))
            ERR("gpio_chip = '%s': write it as /dev/gpiochipN", c->gpio_chip);
        if (c->spi_slow_hz > c->spi_fast_hz)
            ERR("spi_slow_hz (%u) is larger than spi_fast_hz (%u)", c->spi_slow_hz, c->spi_fast_hz);

        const struct { const char *name; int pin; } P[3] = {
            { "pin_irq", c->pin_irq }, { "pin_rst", c->pin_rst }, { "pin_wakeup", c->pin_wakeup } };
        static const char *spi_name[4] = { "MISO", "MOSI", "SCLK", "CS" };
        int sp[4], nsp = spi_pins(c->spi_dev, sp);
        for (int i = 0; i < 3; i++) {
            for (int j = i + 1; j < 3; j++)
                if (P[i].pin == P[j].pin)
                    ERR("%s and %s are the same GPIO%d", P[i].name, P[j].name, P[i].pin);
            for (int j = 0; j < nsp; j++)
                if (P[i].pin == sp[j])
                    ERR("%s = %d: same pin as %s of %s", P[i].name, P[i].pin, spi_name[j], c->spi_dev);
            for (int j = 0; j < c->n_reserved; j++)
                if (P[i].pin == c->reserved_pins[j])
                    ERR("%s = %d: pin used by the HAT for something else (reserved_pins) -> check the wiring table", P[i].name,
                        P[i].pin);
        }
    }
#undef ERR
    return nerr;
}

void cfg_print(const cfg_t *c)
{
    char res[CFG_MAX_RESERVED * 4 + 1] = "";
    for (int i = 0; i < c->n_reserved; i++)
        snprintf(res + strlen(res), sizeof res - strlen(res), "%s%d", i ? "," : "", c->reserved_pins[i]);
    log_info("config: node=%s/%d server=%s:%d radio=%s", c->node_type == NODE_REF ? "ref" : "tag", c->node_id,
             c->server_host, c->server_port, c->radio == RADIO_FAKE ? "fake" : "dw3k");
    log_info("        spi=%s (%u/%u Hz) gpio=%s irq=%d rst=%d wakeup=%d reserved=%s", c->spi_dev, c->spi_slow_hz,
             c->spi_fast_hz, c->gpio_chip, c->pin_irq, c->pin_rst, c->pin_wakeup, res);
    log_info("        ch=%d code=%d rx_ant_delay=%u flush=%dms", c->channel, c->preamble_code, c->rx_ant_delay,
             c->flush_timeout_ms);
}
