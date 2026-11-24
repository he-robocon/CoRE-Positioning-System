/* Tab5 Anchor ファームウェア
 *
 *  - UWBタスク（コア1、高優先度）: dw3k ドライバで Stamp UWB を初期化し、anchor_poll() を回し続ける
 *  - 統計タスク: 1秒ごとに統計をまとめて、ログと画面に出す
 *  - コンソール（USB）: 設定の確認・変更
 *  - 画面（anchor_ui）: 状態表示と、ID の変更・保存
 */
#include <stdio.h>
#include <string.h>

#include "anchor_core.h"
#include "app.h"
#include "board_power.h"
#include "dw3k.h"
#include "esp_log.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "nvs_flash.h"
#include "settings.h"
#include "uwb_hal_esp.h"

/* 画面（components/anchor_ui）がないビルドでは、何もしない関数になる */
__attribute__((weak)) void anchor_ui_start(app_state_t *app) { (void)app; }
__attribute__((weak)) void anchor_ui_update(const app_state_t *app) { (void)app; }

static const char *TAG = "anchor";

app_state_t g_app;
static dw3k_t s_dw;
static anchor_t s_anchor;

void app_save_and_reboot(void)
{
    if (settings_save(&g_app.pending) == 0) {
        ESP_LOGI(TAG, "設定を保存しました。再起動します");
        vTaskDelay(pdMS_TO_TICKS(200));
        esp_restart();
    }
    ESP_LOGE(TAG, "設定の保存に失敗しました");
}

static int uwb_bringup(void)
{
    dw3k_hal_t hal;
    static bool hal_ready = false;
    if (!hal_ready) {
        if (uwb_hal_init(&hal) != 0) {
            snprintf(g_app.uwb_error, sizeof g_app.uwb_error, "SPI/GPIOの初期化に失敗");
            g_app.uwb_err_code = DW3K_ERR_SPI;
            return -1;
        }
        hal_ready = true;
    } else {
        hal = s_dw.hal;
        uwb_hal_reset();
    }
    int r = dw3k_init(&s_dw, &hal);
    g_app.dev_id = s_dw.dev_id;
    if (r == DW3K_OK) {
        dw3k_config_t c = DW3K_CONFIG_DEFAULT;
        c.preamble_code = g_app.settings.preamble_code;
        r = dw3k_configure(&s_dw, &c);
    }
    if (r != DW3K_OK) {
        snprintf(g_app.uwb_error, sizeof g_app.uwb_error, "%s", dw3k_strerror(r));
        g_app.uwb_err_code = r;
        return -1;
    }
    dw3k_set_antenna_delay(&s_dw, g_app.settings.rx_ant_delay, g_app.settings.tx_ant_delay);
    ESP_LOGI(TAG, "UWB初期化OK: DEV_ID=0x%08lx XTAL=0x%02lx PLL_LOCK=0x%08lx PGF=%08lx/%08lx",
             (unsigned long)s_dw.dev_id, (unsigned long)s_dw.otp_xtal, (unsigned long)s_dw.otp_pll_lock,
             (unsigned long)s_dw.pgf_resi, (unsigned long)s_dw.pgf_resq);
    return 0;
}

static void uwb_task(void *arg)
{
    while (uwb_bringup() != 0) {
        ESP_LOGE(TAG, "UWB初期化に失敗: %s（DEV_ID=0x%08lx）。2秒後に再試行します", g_app.uwb_error,
                 (unsigned long)g_app.dev_id);
        vTaskDelay(pdMS_TO_TICKS(2000));
    }
    g_app.uwb_ok = true;
    anchor_cfg_t ac = ANCHOR_CFG_DEFAULT;
    ac.anchor_id = g_app.settings.anchor_id;
    ac.cfg_ver = g_app.settings.cfg_ver;
    ac.tx_ant_delay = g_app.settings.tx_ant_delay;
    anchor_init(&s_anchor, &s_dw, &ac);
    ESP_LOGI(TAG, "Anchor %u として動作を開始します", ac.anchor_id);
    for (;;) {
        uint32_t us = anchor_poll(&s_anchor);
        uwb_hal_wait_irq(us);
    }
}

static void stats_task(void *arg)
{
    anchor_stats_t prev = { 0 };
    /* 周期は xTaskDelayUntil で 1 秒に保ち、レートは実際の経過時間で割る
     * （以前は画面の更新の時間だけ周期が延び、20Hz が 22Hz と出ていた。2026-11-24 実機） */
    TickType_t wake = xTaskGetTickCount();
    int64_t prev_us = esp_timer_get_time();
    for (int n = 0;; n++) {
        xTaskDelayUntil(&wake, pdMS_TO_TICKS(1000));
        int64_t now_us = esp_timer_get_time();
        float dt = (float)(now_us - prev_us) * 1e-6f;
        prev_us = now_us;
        if (dt <= 0.0f)
            dt = 1.0f;
        anchor_stats_t s = s_anchor.st;   /* 読むだけ（多少ずれても表示用なので問題ない） */
        g_app.tx_rate_hz = (float)(s.tx_ok - prev.tx_ok) / dt;
        for (int i = 0; i < ANCHOR_MAX_IDS; i++)
            g_app.rx_rate_hz[i] = (float)(s.rx_anchor[i] - prev.rx_anchor[i]) / dt;
        g_app.stats = s;
        prev = s;
        anchor_ui_update(&g_app);
        if (g_app.uwb_ok && n % 5 == 0) {
            char rx[128] = "";
            size_t o = 0;
            for (int i = 0; i < ANCHOR_MAX_IDS; i++)
                if (s.rx_anchor[i] && o < sizeof rx - 16)
                    o += snprintf(rx + o, sizeof rx - o, " A%d:%.0fHz", i, g_app.rx_rate_hz[i]);
            ESP_LOGI(TAG, "%s master=%d %s tx=%.0fHz late=%lu skip=%lu nodone=%lu rx_err=%lu |%s",
                     s.is_master ? "MASTER" : "slave", s.master_id, s.synced ? "sync" : "NOSYNC", g_app.tx_rate_hz,
                     (unsigned long)s.tx_late, (unsigned long)s.tx_skipped, (unsigned long)s.tx_nodone,
                     (unsigned long)s.rx_err, rx);
        }
    }
}

void app_main(void)
{
    esp_err_t e = nvs_flash_init();
    if (e == ESP_ERR_NVS_NO_FREE_PAGES || e == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        nvs_flash_erase();
        nvs_flash_init();
    }
    settings_load(&g_app.settings);
    g_app.pending = g_app.settings;
    snprintf(g_app.uwb_error, sizeof g_app.uwb_error, "初期化中");
    ESP_LOGI(TAG, "設定: id=%u code=%u ant=%u/%u", g_app.settings.anchor_id, g_app.settings.preamble_code,
             g_app.settings.rx_ant_delay, g_app.settings.tx_ant_delay);

    /* 画面を先に起動する（BSP が IO エキスパンダをリセットするので、5V はその後に入れる） */
    anchor_ui_start(&g_app);
#if CONFIG_ANCHOR_EXT5V_ENABLE
    /* Stamp UWB の電源（M5-Bus の 5V → 基板の LDO → 3.3V）。入れてから少し待って UWB を初期化する */
    e = board_ext5v_enable();
    if (e == ESP_OK)
        ESP_LOGI(TAG, "M5-Bus の 5V（EXT5V_EN）を入れました");
    else
        ESP_LOGE(TAG, "M5-Bus の 5V（EXT5V_EN）を入れられません: %s", esp_err_to_name(e));
    vTaskDelay(pdMS_TO_TICKS(50));
#endif
    xTaskCreatePinnedToCore(uwb_task, "uwb", 6144, NULL, configMAX_PRIORITIES - 2, NULL, 1);
    xTaskCreatePinnedToCore(stats_task, "stats", 4096, NULL, 3, NULL, 0);
    console_start();
}
