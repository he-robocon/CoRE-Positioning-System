/* uwb_hw の「途中まで開いた状態で閉じる」テスト（実機不要）
 *   ./test/test_hw_close
 * 以前は、SPI は開けたが GPIO を開けない（ピン番号の誤り・他が使用中）と、uwb_hw_close() が
 * 初期化前のドライバ（HAL が NULL）でチップを止めようとして SEGV で落ちていた。
 * SPI はこのファイルのスタブ（/dev/null を開くだけ）に置き換え、GPIO は存在しないチップを指定する。
 * あわせて、リセットのあと DEV_ID が読めるまで待つ処理（uwb_wait_dev_id）も試す。
 * 実機（QM33120W、2026-11-24）では、RSTn を離してから読めるまで約 12〜13ms かかった。 */
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "../src/uwb_hw.h"

/* ---- spi.c のスタブ ---- */
int spi_open(spi_dev_t *s, const char *path, uint32_t speed_hz)
{
    (void)path;
    s->fd = open("/dev/null", O_RDWR | O_CLOEXEC);
    s->speed_hz = speed_hz;
    return s->fd < 0 ? -1 : 0;
}
void spi_set_speed(spi_dev_t *s, uint32_t hz) { s->speed_hz = hz; }
int spi_write(spi_dev_t *s, const uint8_t *h, size_t hl, const uint8_t *d, size_t l) { (void)s; (void)h; (void)hl; (void)d; (void)l; return 0; }
/* 最初の stub_zero_reads 回は 0 を返し（起動中のチップ）、そのあと DEV_ID 0xDECA0314 を返す */
static int stub_zero_reads = 0, stub_reads = 0;
int spi_read(spi_dev_t *s, const uint8_t *h, size_t hl, uint8_t *d, size_t l)
{
    (void)s; (void)h; (void)hl;
    stub_reads++;
    memset(d, 0, l);
    if (stub_zero_reads > 0) {
        stub_zero_reads--;
        return 0;
    }
    static const uint8_t id[4] = { 0x14, 0x03, 0xCA, 0xDE };
    memcpy(d, id, l < 4 ? l : 4);
    return 0;
}
void spi_close(spi_dev_t *s) { if (s->fd >= 0) close(s->fd); s->fd = -1; }

static int bad = 0;
#define CHECK(cond, msg) do { int ok_ = (cond); printf("  %s %s\n", ok_ ? "ok  " : "FAIL", msg); bad += !ok_; } while (0)

int main(void)
{
    cfg_t cfg;
    cfg_defaults(&cfg);
    snprintf(cfg.gpio_chip, sizeof cfg.gpio_chip, "/nonexistent/gpiochip9");
    snprintf(cfg.spi_dev, sizeof cfg.spi_dev, "/nonexistent/spidev0.0");

    /* 1. GPIO を開けない → 失敗を返し、閉じても落ちない（落ちればこのプロセスが SEGV で終わる） */
    uwb_hw_t h;
    memset(&h, 0xA5, sizeof h);   /* 呼び出し側が初期化し忘れたゴミの状態 */
    int r = uwb_hw_open(&h, &cfg);
    CHECK(r < 0, "uwb_hw_open fails when GPIO chip is missing");
    uwb_hw_close(&h);
    CHECK(h.spi.fd == -1 && h.irq.fd == -1 && h.rst.fd == -1 && h.wakeup.fd == -1, "close after partial open: all fds released");
    uwb_hw_close(&h);
    CHECK(1, "closing twice is safe");

    /* 2. 起動前の確認が、spidev と gpiochip の両方を名前付きで指摘する */
    char *out = NULL;
    size_t n;
    FILE *err = open_memstream(&out, &n);
    int e = uwb_hw_precheck(&cfg, err);
    fclose(err);
    CHECK(e == 2, "precheck reports spidev and gpiochip");
    CHECK(strstr(out, "spi_dev = /nonexistent/spidev0.0: not found") != NULL, "precheck names spi_dev");
    CHECK(strstr(out, "gpio_chip = /nonexistent/gpiochip9: cannot open") != NULL, "precheck names gpio_chip");
    if (bad)
        printf("%s", out);
    free(out);

    /* 3. リセットのあと、DEV_ID が読めるまで待つ */
    spi_dev_t spi;
    spi_open(&spi, "stub", 2000000);
    uint32_t id = 0;
    stub_zero_reads = 20; stub_reads = 0;
    int us = uwb_wait_dev_id(&spi, 50, &id);
    CHECK(us >= 0 && id == 0xDECA0314u, "DEV_ID read after the chip finishes booting");
    CHECK(stub_reads == 21, "keeps reading until the first valid DEV_ID, then stops");
    stub_zero_reads = 0;
    us = uwb_wait_dev_id(&spi, 50, &id);
    CHECK(us >= 0 && us < 5000, "chip already running: returns at once");
    stub_zero_reads = 1000000;
    us = uwb_wait_dev_id(&spi, 20, &id);
    CHECK(us < 0 && id == 0, "never valid -> gives up after the timeout and returns the last value");
    spi_close(&spi);

    printf("\n%s: %d failed\n", bad ? "NG" : "OK", bad);
    return bad ? 1 : 0;
}
