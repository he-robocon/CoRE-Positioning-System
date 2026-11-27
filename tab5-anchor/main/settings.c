#include "settings.h"

#include "esp_log.h"
#include "nvs.h"
#include "nvs_flash.h"
#include "sdkconfig.h"

static const char *TAG = "settings";
#define NS "anchor"

void settings_load(settings_t *s)
{
    s->anchor_id = CONFIG_ANCHOR_DEFAULT_ID;
    s->cfg_ver = 1;
    s->preamble_code = CONFIG_ANCHOR_DEFAULT_PREAMBLE_CODE;
    s->rx_ant_delay = CONFIG_ANCHOR_DEFAULT_ANT_DELAY;
    s->tx_ant_delay = CONFIG_ANCHOR_DEFAULT_ANT_DELAY;

    nvs_handle_t h;
    if (nvs_open(NS, NVS_READONLY, &h) != ESP_OK) {
        ESP_LOGW(TAG, "no saved settings, using defaults");
        return;
    }
    nvs_get_u8(h, "id", &s->anchor_id);
    nvs_get_u8(h, "cfg_ver", &s->cfg_ver);
    nvs_get_u8(h, "code", &s->preamble_code);
    nvs_get_u16(h, "rx_ant", &s->rx_ant_delay);
    nvs_get_u16(h, "tx_ant", &s->tx_ant_delay);
    nvs_close(h);

    /* 壊れた値で動かさない（範囲外は初期値に戻す） */
    if (s->anchor_id >= 12) {
        ESP_LOGW(TAG, "saved id %u is out of range, using %d", s->anchor_id, CONFIG_ANCHOR_DEFAULT_ID);
        s->anchor_id = CONFIG_ANCHOR_DEFAULT_ID;
    }
    if (s->preamble_code < 9 || s->preamble_code > 12) {
        ESP_LOGW(TAG, "saved code %u is out of range, using %d", s->preamble_code, CONFIG_ANCHOR_DEFAULT_PREAMBLE_CODE);
        s->preamble_code = CONFIG_ANCHOR_DEFAULT_PREAMBLE_CODE;
    }
    if (s->rx_ant_delay == 0 || s->tx_ant_delay == 0) {
        ESP_LOGW(TAG, "saved antenna delay is 0, using %d", CONFIG_ANCHOR_DEFAULT_ANT_DELAY);
        s->rx_ant_delay = s->tx_ant_delay = CONFIG_ANCHOR_DEFAULT_ANT_DELAY;
    }
}

int settings_save(const settings_t *s)
{
    nvs_handle_t h;
    if (nvs_open(NS, NVS_READWRITE, &h) != ESP_OK)
        return -1;
    esp_err_t e = ESP_OK;
    e |= nvs_set_u8(h, "id", s->anchor_id);
    e |= nvs_set_u8(h, "cfg_ver", s->cfg_ver);
    e |= nvs_set_u8(h, "code", s->preamble_code);
    e |= nvs_set_u16(h, "rx_ant", s->rx_ant_delay);
    e |= nvs_set_u16(h, "tx_ant", s->tx_ant_delay);
    e |= nvs_commit(h);
    nvs_close(h);
    return e == ESP_OK ? 0 : -1;
}
