/* 設定ファイルの検査のテスト（実機不要）
 *   ./test/test_config ../uwb-tagd.conf.example
 * 例の設定ファイルが通ること、よくある誤り（ピン番号の打ち間違い・重複・SPI や HAT の他の信号との重なり・
 * 範囲外・同じキー2回・宛先の書き間違い）を、行番号とキーの名前付きで止められることを確かめる */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "../src/config.h"

static int bad = 0;
#define CHECK(cond, msg) do { int ok_ = (cond); printf("  %s %s\n", ok_ ? "ok  " : "FAIL", msg); bad += !ok_; } while (0)

static char tmp_path[] = "/tmp/test_config_XXXXXX";

/* 設定の本文を一時ファイルに書いて読み込み・検査し、誤りの数と出力を返す */
static int run(const char *text, char **out)
{
    FILE *f = fopen(tmp_path, "w");
    fputs(text, f);
    fclose(f);
    cfg_t c;
    cfg_defaults(&c);
    size_t n;
    FILE *err = open_memstream(out, &n);
    int e = cfg_load(&c, tmp_path, err);
    if (!e)
        e = cfg_validate(&c, err);
    fclose(err);
    return e;
}

/* 誤りになり、出力に want が含まれること */
static void expect_err(const char *text, const char *want, const char *msg)
{
    char *out = NULL;
    int e = run(text, &out);
    int ok = e > 0 && strstr(out, want) != NULL;
    CHECK(ok, msg);
    if (!ok)
        printf("       errors=%d output:\n%s", e, out);
    free(out);
}

static void expect_ok(const char *text, const char *msg)
{
    char *out = NULL;
    int e = run(text, &out);
    CHECK(e == 0, msg);
    if (e)
        printf("       output:\n%s", out);
    free(out);
}

int main(int argc, char **argv)
{
    int fd = mkstemp(tmp_path);
    if (fd < 0) { perror("mkstemp"); return 2; }
    close(fd);

    if (argc > 1) {
        cfg_t c;
        cfg_defaults(&c);
        int e = cfg_load(&c, argv[1], stdout);
        e += cfg_validate(&c, stdout);
        CHECK(e == 0, "uwb-tagd.conf.example passes");
    }
    cfg_t d;
    cfg_defaults(&d);
    CHECK(cfg_validate(&d, stdout) == 0, "built-in defaults pass");

    expect_ok("", "empty file -> defaults");
    expect_ok("server_host = fe80::1\n", "IPv6 literal");
    expect_ok("server_host = pos-server.local\n", "host name");
    expect_ok("pin_irq = 0x07\n", "hex number");
    expect_ok("radio = fake\npin_irq = 24\n", "fake radio ignores pins");

    expect_err("\n\npin_irq = abc\n", ":3: pin_irq = 'abc': not an integer", "pin_irq not a number (line 3)");
    expect_err("pin_irq = 25a\n", "pin_irq = '25a'", "pin_irq with trailing garbage");
    expect_err("pin_irq = \n", "pin_irq = ''", "pin_irq empty");
    expect_err("pin_rst = 40\n", "out of range (BCM number 0-27)", "header pin number instead of BCM");
    expect_err("pin_rst = 08\n", "pin_rst", "08 is read as decimal 8 -> SPI CS clash");
    expect_err("pin_wakeup = 25\n", "pin_rst and pin_wakeup are the same GPIO25", "two signals on one pin");
    expect_err("pin_irq = 10\n", "MOSI of /dev/spidev0.0", "pin on SPI MOSI");
    expect_err("spi_dev = /dev/spidev0.1\n", "CS of /dev/spidev0.1", "IRQ on GPIO7 clashes with CE1 when using spidev0.1");
    expect_err("pin_rst = 24\n", "used by the HAT for something else", "old provisional RSTn=24 hits HALT");
    expect_err("pin_wakeup = 23\n", "used by the HAT for something else", "old provisional WAKEUP=23 hits DOWN");
    expect_ok("reserved_pins = \npin_rst = 24\n", "reserved_pins can be cleared");
    expect_err("reserved_pins = 5, x\n", "reserved_pins", "reserved_pins bad entry");
    expect_err("preamble_code = 20\n", "9-12", "preamble code for 16MHz PRF");
    expect_err("channel = 7\n", "5 or 9", "channel 7");
    expect_err("spi_fast_hz = 50000000\n", "38000000", "SPI too fast");
    expect_err("spi_slow_hz = 6000000\nspi_fast_hz = 4000000\n", "is larger than", "slow > fast");
    expect_err("server_port = 70000\n", "1-65535", "port out of range");
    expect_err("node_id = 300\n", "0-255", "node_id out of range");
    expect_err("node_type = anchor\n", "tag or ref", "bad node_type");
    expect_err("server_host = 192.168.10\n", "IPv4", "IPv4 with 3 parts");
    expect_err("server_host = 192.168.10.256\n", "IPv4", "IPv4 octet > 255");
    expect_err("server_host = my server\n", "not allowed", "space in host name");
    expect_err("server_host = 192.168.10.2:47100\n", "server_host", "port written into host");
    expect_err("node_id = 1\nnode_id = 2\n", ":2: node_id: also on line 1", "duplicate key");
    expect_err("pin_iqr = 7\n", "unknown key 'pin_iqr'", "typo in key");
    expect_err("pin_irq 7\n", "missing '='", "missing '='");
    {
        char longline[400];
        memset(longline, 'a', sizeof longline);
        memcpy(longline, "server_host = ", 14);
        strcpy(longline + 300, "\npin_irq = abc\n");
        expect_err(longline, ":1: line too long", "long line reported once");
        expect_err(longline, ":2: pin_irq", "line after long line keeps its number");
        memcpy(longline, "# ", 2);
        longline[300] = 0;
        expect_ok(longline, "long comment line is fine");
    }
    {
        char *out = NULL;
        int e = run("pin_irq = x\nchannel = 3\nfoo = 1\n", &out);
        CHECK(e == 3, "all errors are reported at once");
        free(out);
    }
    {
        cfg_t c;
        cfg_defaults(&c);
        size_t n;
        char *out = NULL;
        FILE *err = open_memstream(&out, &n);
        int e = cfg_load(&c, "/nonexistent/uwb-tagd.conf", err);
        fclose(err);
        CHECK(e > 0 && strstr(out, "cannot open"), "missing file");
        free(out);
    }
    unlink(tmp_path);
    printf("\n%s: %d failed\n", bad ? "NG" : "OK", bad);
    return bad ? 1 : 0;
}
