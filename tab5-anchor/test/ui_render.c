/* 画面（anchor_ui_view.c）を、ホストPC上の LVGL で実際に描画して画像に書き出す
 *   make -C tab5-anchor/test ui LVGL_DIR=<lvgl v9 のソース>
 * 出力: out/ui_<名前>.ppm（eval で PNG にまとめる）
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "anchor_ui.h"
#include "lvgl.h"

app_state_t g_app;
void app_save_and_reboot(void) {}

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
}

static void neighbor(int i, float hz, float dbm)
{
    g_app.stats.rx_anchor[i] = 1000;
    g_app.rx_rate_hz[i] = hz;
    g_app.stats.fp_pwr[i] = dbm;
}

static void render(const char *name, int w, int h, bool settings)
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
    render("master", 1280, 720, false);

    /* 2. スレーブ（ID 2、1台は受信が弱い） */
    base_state(2);
    g_app.stats.master_id = 0;
    g_app.stats.rx_err = 3;
    neighbor(0, 20, -71.8); neighbor(1, 20, -67.5); neighbor(3, 12, -88.0);
    render("slave", 1280, 720, false);

    /* 3. 送信が遅れている・6台構成 */
    base_state(4);
    g_app.stats.master_id = 0;
    g_app.stats.tx_late = 2;
    g_app.tx_rate_hz = 17;
    neighbor(0, 20, -70.2); neighbor(1, 20, -69.0); neighbor(2, 20, -74.4); neighbor(3, 20, -73.1); neighbor(5, 19, -80.5);
    render("six", 1280, 720, false);

    /* 4. 初期化エラー */
    base_state(1);
    g_app.uwb_ok = false;
    g_app.uwb_err_code = -2;
    g_app.dev_id = 0;
    g_app.tx_rate_hz = 0;
    g_app.stats.synced = false;
    g_app.stats.master_id = -1;
    render("error", 1280, 720, false);

    /* 5. 設定 */
    base_state(2);
    g_app.stats.master_id = 0;
    neighbor(0, 20, -71.8); neighbor(1, 20, -67.5); neighbor(3, 20, -66.0);
    render("settings", 1280, 720, true);
    return 0;
}
