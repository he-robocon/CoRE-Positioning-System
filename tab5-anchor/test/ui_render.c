/* 画面（anchor_ui_view.c）を、ホストPC上の LVGL で実際に描画して画像に書き出す
 *   make -C tab5-anchor/test ui LVGL_DIR=<lvgl v9 のソース>
 * 出力: out/ui_<名前>.ppm（eval で PNG にまとめる）
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "anchor_cal.h"
#include "anchor_ui.h"
#include "battery.h"
#include "logbuf.h"
#include "lvgl.h"

app_state_t g_app;
void app_save_and_reboot(void) {}
const char *app_cal_apply(void) { return "APPLIED"; }
void app_cal_reset(void) {}

/* ログのページ用の見本（実機では main/logbuf.c が ESP_LOG から集める） */
static const char *k_log[] = {
    "I (1330) anchor: firmware f4b6314, reset reason: POWERON",
    "W (1342) settings: no saved settings, using defaults",
    "I (1343) anchor: settings: id=2 code=9 ant=16385/16385",
    "I (1846) M5Stack Tab5: Discovered board version 1 (LCD ILI9881C, Touch GT911)",
    "I (2288) anchor: M5-Bus 5V (EXT5V_EN) enabled",
    "I (2362) anchor: UWB init OK: DEV_ID=0xdeca0314 XTAL=0x00 PLL_LOCK=0x0b001f22 PGF=0b8873fe/0c9977af",
    "I (2363) anchor: running as Anchor 2",
    "I (3528) anchor: slave master=0 sync tx=19Hz late=0 skip=0 nodone=0 rx_err=0 poll_max=812us | A0:19Hz A1:19Hz",
    "I (3529) anchor: chip=0x0a1b2c3d4e tx_ts=0x0a1b2c1a00 tx_ts_err=0 heap=312k/min 290k psram=30010k",
    "I (8477) anchor: slave master=0 sync tx=20Hz late=0 skip=0 nodone=0 rx_err=0 poll_max=790us | A0:20Hz A1:20Hz",
    "I (8478) anchor: chip=0x1e2f3a4b5c tx_ts=0x1e2f3a1a00 tx_ts_err=0 heap=312k/min 290k psram=30010k",
    "I (13477) anchor: slave master=0 sync tx=20Hz late=0 skip=0 nodone=0 rx_err=0 poll_max=801us | A0:20Hz A1:20Hz",
    "I (13478) anchor: chip=0x312f3a4b5c tx_ts=0x312f3a1a00 tx_ts_err=0 heap=312k/min 290k psram=30010k",
    "E (15012) anchor: chip does not answer: DEV_ID=0x00000000",
    "W (15013) anchor: re-initializing the UWB chip (#1)",
    "I (15190) anchor: UWB init OK: DEV_ID=0xdeca0314 XTAL=0x00 PLL_LOCK=0x0b001f22 PGF=0b8873fe/0c9977af",
    "I (15191) anchor: running as Anchor 2",
    "I (18477) anchor: slave master=0 sync tx=20Hz late=0 skip=0 nodone=0 rx_err=0 poll_max=805us | A0:20Hz A1:20Hz",
    "I (18478) anchor: chip=0x4a2f3a4b5c tx_ts=0x4a2f3a1a00 tx_ts_err=0 heap=312k/min 290k psram=30010k",
    "I (23477) anchor: slave master=0 sync tx=20Hz late=0 skip=0 nodone=0 rx_err=0 poll_max=799us | A0:20Hz A1:20Hz",
    "I (23478) anchor: chip=0x5e2f3a4b5c tx_ts=0x5e2f3a1a00 tx_ts_err=0 heap=312k/min 290k psram=30010k",
    "I (28477) anchor: slave master=0 sync tx=20Hz late=0 skip=0 nodone=0 rx_err=0 poll_max=803us | A0:20Hz A1:20Hz",
    "I (28478) anchor: chip=0x712f3a4b5c tx_ts=0x712f3a1a00 tx_ts_err=0 heap=312k/min 290k psram=30010k",
};
#define N_LOG ((int)(sizeof k_log / sizeof k_log[0]))
uint32_t logbuf_total(void) { return 1234; }
bool logbuf_get(uint32_t back, log_line_t *out)
{
    if ((int)back >= N_LOG)
        return false;
    const char *s = k_log[N_LOG - 1 - (int)back];
    out->level = s[0];
    snprintf(out->text, sizeof out->text, "%s", s);
    return true;
}

static uint32_t *s_fb;
static int s_w, s_h;

static void flush_cb(lv_display_t *d, const lv_area_t *a, uint8_t *px)
{
    uint32_t *src = (uint32_t *)px;
    for (int y = a->y1; y <= a->y2; y++)
        for (int x = a->x1; x <= a->x2; x++)
            s_fb[y * s_w + x] = *src++;
    lv_display_flush_ready(d);
}

static uint32_t tick_cb(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint32_t)(ts.tv_sec * 1000 + ts.tv_nsec / 1000000);
}

static void save_ppm(const char *path)
{
    FILE *f = fopen(path, "wb");
    fprintf(f, "P6\n%d %d\n255\n", s_w, s_h);
    for (int i = 0; i < s_w * s_h; i++) {
        uint32_t p = s_fb[i];
        uint8_t rgb[3] = { (uint8_t)(p >> 16), (uint8_t)(p >> 8), (uint8_t)p };
        fwrite(rgb, 1, 3, f);
    }
    fclose(f);
}

static void base_state(int id)
{
    memset(&g_app, 0, sizeof g_app);
    g_app.settings = (settings_t){ .anchor_id = (uint8_t)id, .cfg_ver = 1, .preamble_code = 9,
                                   .rx_ant_delay = 16385, .tx_ant_delay = 16385 };
    g_app.pending = g_app.settings;
    g_app.uwb_ok = true;
    g_app.dev_id = 0xDECA0302;
    g_app.tx_rate_hz = 20;
    g_app.stats.synced = true;
    g_app.stats.seq = 137;
    /* タイムスタンプ（チップ時刻 [tick]。1秒 = 63.8976e9 tick） */
    g_app.stats.now_ts = 0x0A1B2C3D4Eull;
    g_app.stats.tx_ts = g_app.stats.now_ts - (uint64_t)(0.0123 * 63897600000.0);
    g_app.stats.tx_ok = 2650;
    g_app.stats.rx_ok = 7980;
    g_app.stats.master_changes = 1;
    g_app.uptime_ms = 754000;
    g_app.heap_free_kb = 312;
    g_app.heap_min_kb = 290;
    g_app.psram_free_kb = 30010;
    g_app.poll_max_us = 812;
    g_app.batt_ok = true;
    g_app.batt_v = 7.84f;
    g_app.batt_pct = battery_percent(7.84f);
    g_app.batt_shunt_uv = -1997.5f;
    snprintf(g_app.fw_ver, sizeof g_app.fw_ver, "f4b6314");
    snprintf(g_app.reset_reason, sizeof g_app.reset_reason, "POWERON");
}

/* age_ms: 最後に受信してからの経過 */
static void neighbor_age(int i, float hz, float dbm, double age_ms)
{
    g_app.stats.rx_anchor[i] = 1000;
    g_app.rx_rate_hz[i] = hz;
    g_app.stats.fp_pwr[i] = dbm;
    g_app.stats.rx_pwr[i] = dbm + 3.4f;
    g_app.stats.rx_seq[i] = (uint8_t)(137 - i);
    g_app.stats.rx_ts[i] = g_app.stats.now_ts - (uint64_t)(age_ms * 1e-3 * 63897600000.0);
}
static void neighbor(int i, float hz, float dbm) { neighbor_age(i, hz, dbm, 8.0 + 11.0 * i); }

/* 校正のページの見本: 4 台を一直線に置いて、アンテナ遅延が (27, -19, 47, 0) mm ずれているとき。
 * bad = 1: A1–A3 が 40 cm 外れる（遮り）、bad = 2: A2–A3 の距離が途中で 45 mm 動く */
static anchor_cal_t s_cal;
static void cal_state(int bad, int samples)
{
    const float d[4] = { 0.027f, -0.019f, 0.047f, 0.0f };
    anchor_cal_reset(&s_cal);
    srand(3);
    for (int i = 0; i < 4; i++)
        for (int j = i + 1; j < 4; j++) {
            const int p = anchor_cal_pair(i, j);
            for (int k = 0; k < samples; k++) {
                float v = 1.0005f * (float)(j - i) + d[i] + d[j] + ((float)rand() / RAND_MAX - 0.5f) * 0.006f;
                if (bad == 1 && i == 1 && j == 3) v += 0.40f;
                if (bad == 2 && i == 2 && j == 3 && k >= samples / 2) v += 0.045f;
                s_cal.samples[p][k] = v;
            }
            s_cal.count[p] = (uint16_t)samples;
            s_cal.total[p] = (uint32_t)samples;
        }
    for (int p = 0; p < CAL_PAIRS; p++) {
        int i, j;
        anchor_cal_pair_ids(p, &i, &j);
        anchor_cal_pair_stat(&s_cal, i, j, &g_app.cal_pair[p]);
    }
    g_app.cal_spacing_m = 1.0f;
    anchor_cal_solve(&s_cal, 1.0f, CAL_MIN_SAMPLES, &g_app.cal_sol);
    g_app.cal_check = anchor_cal_check(g_app.cal_pair, &g_app.cal_sol, CAL_MAX_RESID_M, CAL_MAX_DRIFT_M);
}

/* page: 0 MAIN、1 DETAILS、2 LOG、3 CAL */
static void render(const char *name, int w, int h, bool settings, int page)
{
    s_w = w;
    s_h = h;
    s_fb = calloc((size_t)w * h, 4);
    lv_init();
    lv_tick_set_cb(tick_cb);
    lv_display_t *d = lv_display_create(w, h);
    size_t bsz = (size_t)w * h * 4;
    void *buf = malloc(bsz);
    lv_display_set_buffers(d, buf, NULL, bsz, LV_DISPLAY_RENDER_MODE_FULL);
    lv_display_set_flush_cb(d, flush_cb);
    anchor_ui_view_build(d, &g_app);
    anchor_ui_view_show_page(page);
    if (settings) {
        g_app.pending.anchor_id = (uint8_t)(g_app.settings.anchor_id + 1);
        anchor_ui_view_show_settings(true);
    }
    lv_refr_now(d);
    char path[256];
    snprintf(path, sizeof path, "out/ui_%s.ppm", name);
    save_ppm(path);
    lv_display_delete(d);
    lv_deinit();
    free(buf);
    free(s_fb);
    printf("%s\n", path);
}

int main(void)
{
    /* 1. マスター（ID 0） */
    base_state(0);
    g_app.stats.is_master = true;
    g_app.stats.master_id = 0;
    neighbor(1, 20, -66.3); neighbor(2, 20, -72.1); neighbor(3, 19, -78.9);
    render("master", 1280, 720, false, 0);

    /* 2. スレーブ（ID 2、1台は受信が弱い） */
    base_state(2);
    g_app.stats.master_id = 0;
    g_app.stats.rx_err = 3;
    neighbor(0, 20, -71.8); neighbor(1, 20, -67.5); neighbor(3, 12, -88.0);
    render("slave", 1280, 720, false, 0);

    /* 2b. 同じ状態の DETAILS と LOG ページ */
    render("details", 1280, 720, false, 1);
    render("log", 1280, 720, false, 2);

    /* 3. 送信が遅れている・6台構成（バッテリーは黄色: 6.7V） */
    base_state(4);
    g_app.batt_v = 6.7f;
    g_app.batt_pct = battery_percent(6.7f);
    g_app.stats.master_id = 0;
    g_app.stats.tx_late = 2;
    g_app.tx_rate_hz = 17;
    neighbor(0, 20, -70.2); neighbor(1, 20, -69.0); neighbor(2, 20, -74.4); neighbor(3, 20, -73.1); neighbor(5, 19, -80.5);
    render("six", 1280, 720, false, 0);

    /* 3b. 校正のページ（解けて、設定に使える／当てはまりが悪い／途中で距離が動く） */
    base_state(1);
    g_app.stats.master_id = 0;
    neighbor(0, 20, -60.0); neighbor(2, 20, -62.0); neighbor(3, 20, -66.0);
    cal_state(0, 256);
    render("cal", 1280, 720, false, 3);
    cal_state(2, 256);
    render("cal_unstable", 1280, 720, false, 3);

    /* 4. 初期化エラー（バッテリーの表示は残量が少ない: 赤） */
    base_state(1);
    g_app.batt_v = 6.3f;
    g_app.batt_pct = battery_percent(6.3f);
    g_app.uwb_ok = false;
    g_app.uwb_err_code = -2;
    g_app.dev_id = 0;
    g_app.tx_rate_hz = 0;
    g_app.stats.synced = false;
    g_app.stats.master_id = -1;
    render("error", 1280, 720, false, 0);

    /* 5. 設定 */
    base_state(2);
    g_app.stats.master_id = 0;
    neighbor(0, 20, -71.8); neighbor(1, 20, -67.5); neighbor(3, 20, -66.0);
    render("settings", 1280, 720, true, 0);
    return 0;
}
