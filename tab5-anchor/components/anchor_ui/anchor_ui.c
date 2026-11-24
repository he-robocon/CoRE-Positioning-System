/* Tab5 の画面（LVGL 9、espressif/m5stack_tab5 BSP）
 *
 * 縦長（720×1280）のとき:              横長（1280×720）のとき:
 *  ANCHOR 2                             ANCHOR 2                      [ ID - ] new ID [ ID + ]
 *  SLAVE  master=0  SYNC OK             SLAVE  master=0  SYNC OK      [   SAVE & REBOOT    ]
 *  TX 20 Hz  late 0 ...                 TX 20 Hz  late 0 ...
 *  A0  20 Hz  -61.0 dBm                 A0  20 Hz  -61.0 dBm
 *  ...                                  ...
 *  DEV_ID ... / エラー                  DEV_ID ... / エラー
 *  [ ID - ]  new ID: 2  [ ID + ]
 *  [      SAVE & REBOOT       ]
 * LVGL の標準フォントは日本語を含まないので、画面の表示は英語にしている。
 */
#include "anchor_ui.h"

#include <stdio.h>

#include "bsp/esp-bsp.h"
#include "esp_log.h"
#include "lvgl.h"

static app_state_t *s_app;
static lv_obj_t *l_title, *l_role, *l_tx, *l_rx, *l_info, *l_newid, *l_err;

static const char *err_en(int code)
{
    switch (code) {
    case 0: return "Initializing UWB...";
    case DW3K_ERR_SPI: return "UWB: SPI/GPIO error";
    case DW3K_ERR_NO_DEVICE: return "UWB: chip not found (check wiring/power)";
    case DW3K_ERR_RCINIT: return "UWB: no IDLE_RC (check reset/power)";
    case DW3K_ERR_PLL: return "UWB: PLL did not lock";
    case DW3K_ERR_PGF_CAL: return "UWB: RX calibration failed";
    default: return "UWB: error";
    }
}

static lv_obj_t *mk_label(lv_obj_t *parent, const lv_font_t *font, int x, int y)
{
    lv_obj_t *l = lv_label_create(parent);
    lv_obj_set_style_text_font(l, font, 0);
    lv_obj_set_style_text_color(l, lv_color_white(), 0);
    lv_obj_set_pos(l, x, y);
    lv_label_set_text(l, "");
    return l;
}

static void refresh_newid(void)
{
    lv_label_set_text_fmt(l_newid, "new ID: %u", s_app->pending.anchor_id);
}

static void on_minus(lv_event_t *e)
{
    if (s_app->pending.anchor_id > 0)
        s_app->pending.anchor_id--;
    refresh_newid();
}

static void on_plus(lv_event_t *e)
{
    if (s_app->pending.anchor_id < ANCHOR_MAX_IDS - 1)
        s_app->pending.anchor_id++;
    refresh_newid();
}

static void on_save(lv_event_t *e) { app_save_and_reboot(); }

static lv_obj_t *mk_button(lv_obj_t *parent, const char *text, int x, int y, int w, lv_event_cb_t cb)
{
    lv_obj_t *b = lv_button_create(parent);
    lv_obj_set_size(b, w, 90);
    lv_obj_set_pos(b, x, y);
    lv_obj_add_event_cb(b, cb, LV_EVENT_CLICKED, NULL);
    lv_obj_t *l = lv_label_create(b);
    lv_obj_set_style_text_font(l, &lv_font_montserrat_28, 0);
    lv_label_set_text(l, text);
    lv_obj_center(l);
    return b;
}

void anchor_ui_start(app_state_t *app)
{
    s_app = app;
    lv_display_t *disp = bsp_display_start();
    bsp_display_backlight_on();
    bsp_display_lock(0);
    lv_obj_t *scr = lv_screen_active();
    lv_obj_set_style_bg_color(scr, lv_color_hex(0x101820), 0);
    const bool landscape = lv_display_get_horizontal_resolution(disp) > lv_display_get_vertical_resolution(disp);

    l_title = mk_label(scr, &lv_font_montserrat_48, 30, 30);
    l_role = mk_label(scr, &lv_font_montserrat_28, 30, 110);
    l_tx = mk_label(scr, &lv_font_montserrat_28, 30, 170);
    l_rx = mk_label(scr, &lv_font_montserrat_28, 30, 230);
    l_info = mk_label(scr, &lv_font_montserrat_20, 30, landscape ? 600 : 560);
    l_err = mk_label(scr, &lv_font_montserrat_28, 30, landscape ? 640 : 610);
    lv_obj_set_style_text_color(l_err, lv_color_hex(0xFF6060), 0);

    /* ボタン: 縦長なら下に、横長なら右上に置く */
    const int bx = landscape ? 680 : 30, by = landscape ? 30 : 700;
    mk_button(scr, "ID -", bx, by, 160, on_minus);
    l_newid = mk_label(scr, &lv_font_montserrat_28, bx + 190, by + 28);
    mk_button(scr, "ID +", bx + 390, by, 160, on_plus);
    mk_button(scr, "SAVE & REBOOT", bx, by + 120, 550, on_save);
    refresh_newid();
    bsp_display_unlock();
}

void anchor_ui_update(const app_state_t *app)
{
    const anchor_stats_t *s = &app->stats;
    char rx[512];
    size_t o = 0;
    for (int i = 0; i < ANCHOR_MAX_IDS; i++)
        if (s->rx_anchor[i] && o < sizeof rx - 48)
            o += (size_t)snprintf(rx + o, sizeof rx - o, "A%d  %4.0f Hz  %6.1f dBm\n", i, app->rx_rate_hz[i],
                                  s->fp_pwr[i]);
    if (!o)
        snprintf(rx, sizeof rx, "(no anchor received)");

    if (!bsp_display_lock(100))
        return;
    lv_label_set_text_fmt(l_title, "ANCHOR %u", app->settings.anchor_id);
    if (app->uwb_ok) {
        lv_label_set_text_fmt(l_role, "%s   master=%d   %s", s->is_master ? "MASTER" : "SLAVE", s->master_id,
                              s->synced ? "SYNC OK" : "NO SYNC");
        lv_obj_set_style_text_color(l_role, s->synced ? lv_color_hex(0x60FF90) : lv_color_hex(0xFFC040), 0);
    } else {
        lv_label_set_text(l_role, "UWB NOT READY");
        lv_obj_set_style_text_color(l_role, lv_color_hex(0xFF6060), 0);
    }
    lv_label_set_text_fmt(l_tx, "TX %.0f Hz   late %lu   skip %lu   rx_err %lu", app->tx_rate_hz,
                          (unsigned long)s->tx_late, (unsigned long)s->tx_skipped, (unsigned long)s->rx_err);
    lv_label_set_text(l_rx, rx);
    lv_label_set_text_fmt(l_info, "DEV_ID 0x%08lX   code %u   ant %u/%u   cfg_ver %u", (unsigned long)app->dev_id,
                          app->settings.preamble_code, app->settings.rx_ant_delay, app->settings.tx_ant_delay,
                          app->settings.cfg_ver);
    lv_label_set_text(l_err, app->uwb_ok ? "" : err_en(app->uwb_err_code));
    bsp_display_unlock();
}
