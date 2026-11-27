/* Tab5 Anchor ファームウェア
 *
 *  - UWBタスク（コア1、高優先度）: dw3k ドライバで Stamp UWB を初期化し、anchor_poll() を回し続ける。
 *    1秒ごとにチップの応答と送信が止まっていないかを確かめ、おかしければチップを再初期化する
 *  - 統計タスク: 1秒ごとに統計をまとめて、ログと画面に出す
 *  - コンソール（USB）: 設定の確認・変更
 *  - 画面（anchor_ui）: 状態・タイムスタンプ・ログの表示と、ID の変更・保存
 *
 * ログ・コンソール・画面の文字は英語（画面のフォントが ASCII だけのため）。
 */
#include <stdio.h>
#include <string.h>

#include <math.h>

#include "anchor_cal.h"
#include "anchor_core.h"
#include "app.h"
#include "battery.h"
#include "board_power.h"
#include "dw3k.h"
#include "dw3k_regs.h"
#include "esp_app_desc.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_system.h"
#include "esp_task_wdt.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "logbuf.h"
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
static volatile uint32_t s_poll_max_us;   /* uwb_task が更新し、stats_task が読んで 0 に戻す */
static TaskHandle_t s_uwb_task;

#define HEALTH_PERIOD_US   1000000   /* チップの確認は1秒ごと */
#define TX_STALL_LIMIT     3         /* 送信が完了しないまま何回（秒）続いたら再初期化するか */
#define RECOVER_TRIES      3         /* 再初期化が続けて失敗したら、本体を再起動する */

void app_save_and_reboot(void)
{
    if (settings_save(&g_app.pending) == 0) {
        ESP_LOGI(TAG, "settings saved, rebooting");
        vTaskDelay(pdMS_TO_TICKS(200));
        esp_restart();
    }
    ESP_LOGE(TAG, "failed to save settings");
}

const char *app_cal_apply(void)
{
    if (g_app.cal_check != CAL_CHECK_OK)
        return g_app.cal_check == CAL_CHECK_RESIDUAL        ? "NOT APPLIED: bad fit, check the positions"
               : g_app.cal_check == CAL_CHECK_UNSTABLE      ? "NOT APPLIED: distances are moving"
               : g_app.cal_check == CAL_CHECK_NO_REDUNDANCY ? "NOT APPLIED: need 4 anchors to check the fit"
                                                            : "NOT APPLIED: not enough data yet";
    const int me = g_app.settings.anchor_id;
    if (me >= CAL_IDS || !(g_app.cal_sol.present & (1u << me)))
        return "NOT APPLIED: this node is not in the solution";
    const int dt = (int)lroundf(anchor_cal_delta_to_ticks(g_app.cal_sol.delta_m[me]));
    if (dt < -200 || dt > 200)    /* 約 ±94 cm。これを超えるのは、置き方の間違いの可能性が高い */
        return "NOT APPLIED: the correction is too large, check the positions";
    g_app.pending = g_app.settings;
    g_app.pending.tx_ant_delay = (uint16_t)(g_app.settings.tx_ant_delay + dt);
    g_app.pending.rx_ant_delay = (uint16_t)(g_app.settings.rx_ant_delay + dt);
    ESP_LOGI(TAG, "calibration: antenna delay tx/rx %u/%u -> %u/%u (%+d tick, %+.1f mm), rebooting",
             g_app.settings.tx_ant_delay, g_app.settings.rx_ant_delay, g_app.pending.tx_ant_delay,
             g_app.pending.rx_ant_delay, dt, g_app.cal_sol.delta_m[me] * 1000.0f);
    app_save_and_reboot();
    return "APPLIED";
}

void app_cal_reset(void)
{
    g_app.cal_reset_req = true;   /* 集めているのは UWB タスクなので、そちらに実行してもらう */
}

static int uwb_bringup(void)
{
    dw3k_hal_t hal;
    static bool hal_ready = false;
    if (!hal_ready) {
        if (uwb_hal_init(&hal) != 0) {
            snprintf(g_app.uwb_error, sizeof g_app.uwb_error, "SPI/GPIO init failed");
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
    ESP_LOGI(TAG, "UWB init OK: DEV_ID=0x%08lx XTAL=0x%02lx PLL_LOCK=0x%08lx PGF=%08lx/%08lx",
             (unsigned long)s_dw.dev_id, (unsigned long)s_dw.otp_xtal, (unsigned long)s_dw.otp_pll_lock,
             (unsigned long)s_dw.pgf_resi, (unsigned long)s_dw.pgf_resq);
    return 0;
}

static void anchor_start(void)
{
    g_app.uwb_ok = true;
    g_app.uwb_err_code = 0;
    anchor_cfg_t ac = ANCHOR_CFG_DEFAULT;
    ac.anchor_id = g_app.settings.anchor_id;
    ac.cfg_ver = g_app.settings.cfg_ver;
    ac.tx_ant_delay = g_app.settings.tx_ant_delay;
    anchor_init(&s_anchor, &s_dw, &ac);
    ESP_LOGI(TAG, "running as Anchor %u", ac.anchor_id);
}

/* チップが応答していて、送信が止まっていないか。マスターもスレーブも、聞こえる相手がいなくても
 * （スレーブは (3+ID) スーパーフレーム後にマスターになる）毎秒 20 回は送信するので、
 * 3秒続けて送信が1回も完了しないのは異常 */
static bool uwb_healthy(void)
{
    static uint32_t last_tx_ok;
    static int stall;
    uint32_t id = dw3k_read32(&s_dw, DW3K_DEV_ID);
    if ((id >> 16) != 0xDECA) {
        ESP_LOGE(TAG, "chip does not answer: DEV_ID=0x%08lx", (unsigned long)id);
        return false;
    }
    uint32_t ok = s_anchor.st.tx_ok;
    if (ok == last_tx_ok) {
        if (++stall >= TX_STALL_LIMIT) {
            ESP_LOGE(TAG, "no TX completed for %d s", stall);
            stall = 0;
            return false;
        }
    } else {
        stall = 0;
    }
    last_tx_ok = ok;
    return true;
}

/* チップを初期化し直して、Anchor の動作をやり直す。続けて失敗したら本体を再起動する */
static void uwb_recover(void)
{
    g_app.uwb_ok = false;
    g_app.reinit_count++;
    snprintf(g_app.uwb_error, sizeof g_app.uwb_error, "recovering");
    ESP_LOGW(TAG, "re-initializing the UWB chip (#%lu)", (unsigned long)g_app.reinit_count);
    for (int tries = 1;; tries++) {
        esp_task_wdt_reset();
#if CONFIG_ANCHOR_EXT5V_ENABLE
        board_ext5v_enable();   /* 5V が落ちていた場合に備えて入れ直す（入っていれば何も変わらない） */
        vTaskDelay(pdMS_TO_TICKS(50));
#endif
        if (uwb_bringup() == 0)
            break;
        ESP_LOGE(TAG, "re-init failed (%d/%d): %s", tries, RECOVER_TRIES, g_app.uwb_error);
        if (tries >= RECOVER_TRIES) {
            ESP_LOGE(TAG, "rebooting");
            vTaskDelay(pdMS_TO_TICKS(100));
            esp_restart();
        }
        vTaskDelay(pdMS_TO_TICKS(1000));
    }
    anchor_start();
}

static void uwb_task(void *arg)
{
    esp_task_wdt_add(NULL);   /* このタスクが止まったら、ウォッチドッグが本体を再起動する */
    while (uwb_bringup() != 0) {
        ESP_LOGE(TAG, "UWB init failed: %s (DEV_ID=0x%08lx), retrying in 2 s", g_app.uwb_error,
                 (unsigned long)g_app.dev_id);
        vTaskDelay(pdMS_TO_TICKS(2000));
        esp_task_wdt_reset();
    }
    anchor_start();
    int64_t next_health = esp_timer_get_time() + HEALTH_PERIOD_US;
    for (;;) {
        esp_task_wdt_reset();
        int64_t t0 = esp_timer_get_time();
        if (g_app.cal_reset_req) {
            anchor_cal_reset(&s_anchor.cal);
            g_app.cal_reset_req = false;
        }
        uint32_t us = anchor_poll(&s_anchor);
        uint32_t dt = (uint32_t)(esp_timer_get_time() - t0);
        if (dt > s_poll_max_us)
            s_poll_max_us = dt;
        uwb_hal_wait_irq(us);
        if (t0 >= next_health) {
            next_health = t0 + HEALTH_PERIOD_US;
            if (!uwb_healthy())
                uwb_recover();
        }
    }
}

static const char *reset_reason_str(esp_reset_reason_t r)
{
    switch (r) {
    case ESP_RST_POWERON: return "POWERON";
    case ESP_RST_EXT: return "EXT";
    case ESP_RST_SW: return "SW";
    case ESP_RST_PANIC: return "PANIC";
    case ESP_RST_INT_WDT: return "INT_WDT";
    case ESP_RST_TASK_WDT: return "TASK_WDT";
    case ESP_RST_WDT: return "WDT";
    case ESP_RST_DEEPSLEEP: return "DEEPSLEEP";
    case ESP_RST_BROWNOUT: return "BROWNOUT";
    default: return "UNKNOWN";
    }
}

/* バッテリーの電圧を読む。読めなくなった・読めるようになったときだけログに出す（毎秒は出さない） */
static void read_battery(void)
{
    static int last = -1;
    board_battery_t b;
    esp_err_t e = board_battery_read(&b);
    if (e == ESP_OK) {
        g_app.batt_v = b.volt;
        g_app.batt_shunt_uv = b.shunt_uv;
        g_app.batt_pct = battery_percent(b.volt);
    }
    g_app.batt_ok = e == ESP_OK;
    if ((int)g_app.batt_ok != last) {
        last = g_app.batt_ok;
        if (g_app.batt_ok)
            ESP_LOGI(TAG, "battery monitor (INA226) OK: %.3f V, shunt %.1f uV", g_app.batt_v, g_app.batt_shunt_uv);
        else
            ESP_LOGW(TAG, "battery monitor (INA226) not readable: %s", esp_err_to_name(e));
    }
}

static void stats_task(void *arg)
{
    anchor_stats_t prev = { 0 };
    uint32_t last_reinit = 0;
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
        if (g_app.reinit_count != last_reinit) {   /* 再初期化で統計が 0 に戻った */
            last_reinit = g_app.reinit_count;
            memset(&prev, 0, sizeof prev);
        }
        anchor_stats_t s = s_anchor.st;   /* 読むだけ（多少ずれても表示用なので問題ない） */
        g_app.tx_rate_hz = (float)(s.tx_ok - prev.tx_ok) / dt;
        for (int i = 0; i < ANCHOR_MAX_IDS; i++)
            g_app.rx_rate_hz[i] = (float)(s.rx_anchor[i] - prev.rx_anchor[i]) / dt;
        g_app.stats = s;
        prev = s;
        /* 校正: Anchor 同士の距離の統計と、アンテナ遅延の解 */
        for (int p = 0; p < CAL_PAIRS; p++) {
            int i, j;
            anchor_cal_pair_ids(p, &i, &j);
            anchor_cal_pair_stat(&s_anchor.cal, i, j, &g_app.cal_pair[p]);
        }
        anchor_cal_solve(&s_anchor.cal, g_app.cal_spacing_m, CAL_MIN_SAMPLES, &g_app.cal_sol);
        g_app.cal_check = anchor_cal_check(g_app.cal_pair, &g_app.cal_sol, CAL_MAX_RESID_M, CAL_MAX_DRIFT_M);
        g_app.uptime_ms = (uint32_t)(now_us / 1000);
        g_app.poll_max_us = s_poll_max_us;
        s_poll_max_us = 0;
        g_app.heap_free_kb = (uint32_t)(heap_caps_get_free_size(MALLOC_CAP_INTERNAL) / 1024);
        g_app.heap_min_kb = (uint32_t)(heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL) / 1024);
        g_app.psram_free_kb = (uint32_t)(heap_caps_get_free_size(MALLOC_CAP_SPIRAM) / 1024);
        read_battery();
        anchor_ui_update(&g_app);
        if (g_app.uwb_ok && n % 5 == 0) {
            char rx[128] = "";
            size_t o = 0;
            for (int i = 0; i < ANCHOR_MAX_IDS; i++)
                if (s.rx_anchor[i] && o < sizeof rx - 16)
                    o += snprintf(rx + o, sizeof rx - o, " A%d:%.0fHz", i, g_app.rx_rate_hz[i]);
            ESP_LOGI(TAG, "%s master=%d %s tx=%.0fHz late=%lu skip=%lu nodone=%lu rx_err=%lu poll_max=%luus |%s",
                     s.is_master ? "MASTER" : "slave", s.master_id, s.synced ? "sync" : "NOSYNC", g_app.tx_rate_hz,
                     (unsigned long)s.tx_late, (unsigned long)s.tx_skipped, (unsigned long)s.tx_nodone,
                     (unsigned long)s.rx_err, (unsigned long)g_app.poll_max_us, rx);
            if (g_app.cal_sol.n_pairs > 0)
                ESP_LOGI(TAG, "cal: %d pairs, status %d, check %d, delta mm A0 %+.1f A1 %+.1f A2 %+.1f A3 %+.1f, scale %+.3f%%, max resid %.1f mm",
                         g_app.cal_sol.n_pairs, g_app.cal_sol.status, g_app.cal_check, g_app.cal_sol.delta_m[0] * 1000,
                         g_app.cal_sol.delta_m[1] * 1000, g_app.cal_sol.delta_m[2] * 1000,
                         g_app.cal_sol.delta_m[3] * 1000, g_app.cal_sol.scale * 100, g_app.cal_sol.max_resid_m * 1000);
            if (g_app.batt_ok)
                ESP_LOGI(TAG, "battery %.2f V (~%d%%) shunt %.1f uV", g_app.batt_v, g_app.batt_pct, g_app.batt_shunt_uv);
            ESP_LOGI(TAG, "chip=0x%010llx tx_ts=0x%010llx tx_ts_err=%ld heap=%luk/min %luk psram=%luk stack_free uwb=%lu stats=%lu",
                     (unsigned long long)s.now_ts, (unsigned long long)s.tx_ts, (long)s.tx_ts_err,
                     (unsigned long)g_app.heap_free_kb, (unsigned long)g_app.heap_min_kb,
                     (unsigned long)g_app.psram_free_kb,
                     (unsigned long)(s_uwb_task ? uxTaskGetStackHighWaterMark(s_uwb_task) : 0),
                     (unsigned long)uxTaskGetStackHighWaterMark(NULL));
        }
    }
}

void app_main(void)
{
    logbuf_start();   /* 最初に: 起動のログから画面のログページに残す */
    const esp_app_desc_t *d = esp_app_get_description();
    snprintf(g_app.fw_ver, sizeof g_app.fw_ver, "%s", d->version);
    snprintf(g_app.reset_reason, sizeof g_app.reset_reason, "%s", reset_reason_str(esp_reset_reason()));
    ESP_LOGI(TAG, "firmware %s, reset reason: %s", g_app.fw_ver, g_app.reset_reason);

    esp_err_t e = nvs_flash_init();
    if (e == ESP_ERR_NVS_NO_FREE_PAGES || e == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        nvs_flash_erase();
        nvs_flash_init();
    }
    settings_load(&g_app.settings);
    g_app.pending = g_app.settings;
    g_app.cal_spacing_m = CONFIG_ANCHOR_CAL_SPACING_MM / 1000.0f;
    snprintf(g_app.uwb_error, sizeof g_app.uwb_error, "initializing");
    ESP_LOGI(TAG, "settings: id=%u code=%u ant=%u/%u", g_app.settings.anchor_id, g_app.settings.preamble_code,
             g_app.settings.rx_ant_delay, g_app.settings.tx_ant_delay);

    /* 画面を先に起動する（BSP が IO エキスパンダをリセットするので、5V はその後に入れる） */
    anchor_ui_start(&g_app);
#if CONFIG_ANCHOR_EXT5V_ENABLE
    /* Stamp UWB の電源（M5-Bus の 5V → 基板の LDO → 3.3V）。入れてから少し待って UWB を初期化する */
    e = board_ext5v_enable();
    if (e == ESP_OK)
        ESP_LOGI(TAG, "M5-Bus 5V (EXT5V_EN) enabled");
    else
        ESP_LOGE(TAG, "cannot enable M5-Bus 5V (EXT5V_EN): %s", esp_err_to_name(e));
    vTaskDelay(pdMS_TO_TICKS(50));
#endif
    xTaskCreatePinnedToCore(uwb_task, "uwb", 6144, NULL, configMAX_PRIORITIES - 2, &s_uwb_task, 1);
    /* 画面の更新（LVGL の部品の書き換えと整形）もこのタスクで行うので、スタックに余裕を持たせる */
    xTaskCreatePinnedToCore(stats_task, "stats", 12288, NULL, 3, NULL, 0);
    console_start();
}
