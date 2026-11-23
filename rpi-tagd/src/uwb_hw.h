/* Raspberry Pi 上の Stamp UWB: SPI・GPIO を開き、dw3k ドライバ用の HAL を用意する */
#pragma once
#include "config.h"
#include "dw3k.h"
#include "gpio.h"
#include "spi.h"

typedef struct {
    const cfg_t *cfg;
    spi_dev_t spi;
    gpio_line_t irq, rst, wakeup;
    dw3k_t dw;
} uwb_hw_t;

/* SPI・GPIOを開き、ハードリセットして、dw3k_init() まで行う */
int  uwb_hw_open(uwb_hw_t *h, const cfg_t *cfg);
/* PHY設定（packet-spec 1章）とアンテナ遅延 */
int  uwb_hw_configure(uwb_hw_t *h);
void uwb_hw_close(uwb_hw_t *h);
void uwb_hw_print_info(const uwb_hw_t *h);
