/* Raspberry Pi 上の Stamp UWB: SPI・GPIO を開き、dw3k ドライバ用の HAL を用意する */
#pragma once
#include <stdio.h>

#include "config.h"
#include "dw3k.h"
#include "gpio.h"
#include "spi.h"

typedef struct {
    const cfg_t *cfg;
    spi_dev_t spi;
    gpio_line_t irq, rst, wakeup;
    dw3k_t dw;
    int reset_wait_us;     /* 直近のリセットからチップが起動するまでの時間（-1: 読めなかった） */
} uwb_hw_t;

/* RSTn を 2ms だけ Low に引いて、入力に戻す（High は出力しない）。rst は入力として開いたまま返す */
int  uwb_reset_pulse(gpio_line_t *rst, const cfg_t *cfg, const char *consumer);
/* DEV_ID（上位 0xDECA）が読めるまで、0.2ms ごとに読む。リセットのあとチップが起動するまで
 * 約 12〜13ms かかる（QM33120W の実機、2026-11-24）。戻り値: 待った時間 [µs]、timeout_ms 以内に
 * 読めなければ -1。*dev_id には最後に読んだ値 */
int  uwb_wait_dev_id(spi_dev_t *spi, int timeout_ms, uint32_t *dev_id);

/* SPI・GPIOを開き、ハードリセットして、dw3k_init() まで行う */
int  uwb_hw_open(uwb_hw_t *h, const cfg_t *cfg);
/* PHY設定（packet-spec 1章）とアンテナ遅延 */
int  uwb_hw_configure(uwb_hw_t *h);
/* 途中まで開いた状態でも呼んでよい */
void uwb_hw_close(uwb_hw_t *h);
/* 開く前の確認: spidev があるか、gpio_chip とピン番号が合っているか、ピンを他が使っていないか。
 * ハードの状態は変えない。誤りは err に分かりやすく書く。戻り値: 誤りの数 */
int  uwb_hw_precheck(const cfg_t *cfg, FILE *err);
void uwb_hw_print_info(const uwb_hw_t *h);
