/* uwb-probe: Qorvoドライバなしで、配線と電源の確認だけをするツール（フェーズ0-3）
 *
 *   1. RSTn を Low にしてリセット
 *   2. SPI（低速）で DEV_ID レジスタ（0x00:0x00）を読む（短縮アドレス・フルアドレスの2通り）
 *   3. IRQ・RSTn の状態を表示
 *
 * DW3000系の DEV_ID は上位16bitが 0xDECA。これが読めれば、SPIの配線・電源・CSは正しい。
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "config.h"
#include "gpio.h"
#include "spi.h"

static uint32_t le32(const uint8_t *b) { return b[0] | b[1] << 8 | b[2] << 16 | (uint32_t)b[3] << 24; }

int main(int argc, char **argv)
{
    cfg_t cfg;
    cfg_defaults(&cfg);
    if (argc > 1 && cfg_load(&cfg, argv[1]) < 0)
        return 2;
    cfg_print(&cfg);

    gpio_line_t rst, irq;
    if (gpio_open_output(&rst, cfg.gpio_chip, (unsigned)cfg.pin_rst, 0, "uwb-probe-rst") < 0)
        return 1;
    usleep(2000);
    gpio_close(&rst);
    gpio_open_input(&rst, cfg.gpio_chip, (unsigned)cfg.pin_rst, "uwb-probe-rst");
    usleep(5000);
    if (gpio_open_input(&irq, cfg.gpio_chip, (unsigned)cfg.pin_irq, "uwb-probe-irq") < 0)
        return 1;

    spi_dev_t spi;
    if (spi_open(&spi, cfg.spi_dev, cfg.spi_slow_hz) < 0)
        return 1;

    uint8_t id[4] = { 0 };
    uint8_t h_short[1] = { 0x00 };            /* 読み出し・短縮アドレス・ベース0 */
    uint8_t h_full[2] = { 0x40, 0x00 };       /* 読み出し・フルアドレス 0x00:0x00 */
    int ok = 1;
    for (int t = 0; t < 3; t++) {
        spi_read(&spi, h_short, 1, id, 4);
        uint32_t a = le32(id);
        spi_read(&spi, h_full, 2, id, 4);
        uint32_t b = le32(id);
        printf("DEV_ID: short=0x%08x full=0x%08x  RSTn=%d IRQ=%d\n", a, b, gpio_get(&rst), gpio_get(&irq));
        if ((a >> 16) != 0xDECA || a != b)
            ok = 0;
        usleep(10000);
    }
    if (ok)
        printf("OK: DW3000系のチップを検出しました（RIDTAG=0xDECA）\n");
    else
        printf("NG: 0xDECAxxxx が読めません。配線（MOSI/MISO/CLK/CS）、電源、spi_dev、SPIの有効化（raspi-config）を確認してください\n"
               "    0x00000000 → MISO未接続 or 電源なし / 0xffffffff → MISOが浮いている or CS違い\n");
    spi_close(&spi);
    gpio_close(&rst);
    gpio_close(&irq);
    return ok ? 0 : 1;
}
