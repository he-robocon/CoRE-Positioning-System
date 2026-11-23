/* Anchor の設定（NVS に保存） */
#pragma once
#include <stdint.h>

typedef struct {
    uint8_t  anchor_id;       /* 0〜11 */
    uint8_t  cfg_ver;
    uint8_t  preamble_code;
    uint16_t rx_ant_delay;
    uint16_t tx_ant_delay;
} settings_t;

void settings_load(settings_t *s);   /* NVSから読む（なければ Kconfig の初期値） */
int  settings_save(const settings_t *s);
