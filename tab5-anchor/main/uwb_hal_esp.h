/* ESP-IDF（Tab5 / ESP32-P4）用の dw3k ドライバの HAL */
#pragma once
#include <stdbool.h>
#include <stdint.h>

#include "dw3k.h"

/* SPI・GPIO・IRQ を初期化して、ハードリセットする。hal にドライバ用のコールバックを入れる */
int  uwb_hal_init(dw3k_hal_t *hal);
void uwb_hal_reset(void);
/* IRQ（立ち上がり）を最大 us マイクロ秒待つ。1ms 未満はビジーウェイト */
bool uwb_hal_wait_irq(uint32_t us);
