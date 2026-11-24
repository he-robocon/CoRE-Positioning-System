/* Tab5 Anchor の画面（LVGL 9）。BSP に依存しないので、ホストPCでも描画できる。
 *
 * 縦長（720×1280）:
 *   ┌ UWB ANCHOR ··········· [● SYNCED] [⚙] ┐   ヘッダ: 状態のピルと設定ボタン
 *   │ ┌ (A2)  ANCHOR                      ┐ │   ヒーローカード: ID のバッジ、役割、補足
 *   │ │       Slave                       │ │
 *   │ │       Following A0 · seq 137      │ │
 *   │ └───────────────────────────────────┘ │
 *   │ [TX RATE 20Hz] [LATE 0] [RX ERRORS 1] │   指標カード ×3
 *   │ NEIGHBORS                             │
 *   │ [● A0   20 Hz ▂▄▆█  -71.8 dBm]        │   ほかの Anchor（受信レートのバーと電波の強さ）
 *   │ ...                                   │
 *   └ DEV 0xDECA0302 · CODE 9 · ANT ...     ┘
 * 横長（1280×720）では、左にヒーローと指標、右に一覧を並べる。
 * 設定（ID の変更・保存）は、歯車ボタンで下から出るシートで行う。
 * LVGL の標準フォントは日本語を含まないので、画面の表示は英語。
 */
#include <stdio.h>
#include <string.h>

#include "anchor_ui.h"

/* ---- 色 ---- */
#define C_BG      0x0B0F14
#define C_CARD    0x151B23
#define C_BORDER  0x232B36
#define C_TEXT    0xE6EDF3
#define C_MUTED   0x8B98A5
#define C_ACCENT  0x4F8CFF
#define C_TEAL    0x2EC4B6
#define C_GREEN   0x2ECC71
#define C_AMBER   0xF5A524
#define C_RED     0xF25F5C
#define C_TRACK   0x2A3340

#define MARGIN 32
#define GAP    16

static app_state_t *s_app;
static bool s_land;
static int s_w, s_h;

static lv_obj_t *o_pill, *o_pill_dot, *l_pill;
static lv_obj_t *o_badge, *l_badge, *l_role, *l_sub;
static lv_obj_t *l_metric_val[3], *l_metric_unit[3];
static lv_obj_t *l_nb_title, *l_nb_empty;
static struct {
    lv_obj_t *card, *dot, *name, *tag, *rate, *bar, *sig[4], *dbm;
} s_row[ANCHOR_MAX_IDS];
static lv_obj_t *l_footer;
static lv_obj_t *o_sheet_bg, *l_sheet_id, *l_sheet_note;

/* ---------------------------------------------------------------------- */
static lv_obj_t *box(lv_obj_t *parent, int x, int y, int w, int h, uint32_t bg, int radius)
{
    lv_obj_t *o = lv_obj_create(parent);
    lv_obj_remove_style_all(o);
    lv_obj_set_pos(o, x, y);
    lv_obj_set_size(o, w, h);
    lv_obj_set_style_bg_color(o, lv_color_hex(bg), 0);
    lv_obj_set_style_bg_opa(o, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(o, radius, 0);
    lv_obj_remove_flag(o, LV_OBJ_FLAG_SCROLLABLE);
    return o;
}

static lv_obj_t *card(lv_obj_t *parent, int x, int y, int w, int h)
{
    lv_obj_t *o = box(parent, x, y, w, h, C_CARD, 24);
    lv_obj_set_style_border_width(o, 1, 0);
    lv_obj_set_style_border_color(o, lv_color_hex(C_BORDER), 0);
    return o;
}

static lv_obj_t *text(lv_obj_t *parent, const lv_font_t *f, uint32_t color, int x, int y, const char *s)
{
    lv_obj_t *l = lv_label_create(parent);
    lv_obj_set_style_text_font(l, f, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(color), 0);
    lv_obj_set_pos(l, x, y);
    lv_label_set_text(l, s);
    return l;
}

static lv_obj_t *button(lv_obj_t *parent, int x, int y, int w, int h, uint32_t bg, const char *label,
                        const lv_font_t *f, lv_event_cb_t cb)
{
    lv_obj_t *b = lv_button_create(parent);
    lv_obj_remove_style_all(b);
    lv_obj_set_pos(b, x, y);
    lv_obj_set_size(b, w, h);
    lv_obj_set_style_bg_color(b, lv_color_hex(bg), 0);
    lv_obj_set_style_bg_opa(b, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(b, h / 2, 0);
    lv_obj_set_style_bg_opa(b, LV_OPA_70, LV_STATE_PRESSED);
    lv_obj_add_event_cb(b, cb, LV_EVENT_CLICKED, NULL);
    lv_obj_t *l = lv_label_create(b);
    lv_obj_set_style_text_font(l, f, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(C_TEXT), 0);
    lv_label_set_text(l, label);
    lv_obj_center(l);
    return b;
}

/* ---- 設定シート ---- */
static void sheet_refresh(void)
{
    lv_label_set_text_fmt(l_sheet_id, "%u", s_app->pending.anchor_id);
    lv_obj_align(l_sheet_id, LV_ALIGN_TOP_MID, 0, 186);
    bool changed = s_app->pending.anchor_id != s_app->settings.anchor_id;
    lv_label_set_text(l_sheet_note, changed ? "Takes effect after reboot" : "Current ID");
}
static void on_gear(lv_event_t *e) { anchor_ui_view_show_settings(true); }
static void on_cancel(lv_event_t *e)
{
    s_app->pending = s_app->settings;
    anchor_ui_view_show_settings(false);
}
static void on_minus(lv_event_t *e)
{
    if (s_app->pending.anchor_id > 0)
        s_app->pending.anchor_id--;
    sheet_refresh();
}
static void on_plus(lv_event_t *e)
{
    if (s_app->pending.anchor_id < ANCHOR_MAX_IDS - 1)
        s_app->pending.anchor_id++;
    sheet_refresh();
}
static void on_save(lv_event_t *e) { app_save_and_reboot(); }

void anchor_ui_view_show_settings(bool show)
{
    if (show) {
        sheet_refresh();
        lv_obj_remove_flag(o_sheet_bg, LV_OBJ_FLAG_HIDDEN);
    } else {
        lv_obj_add_flag(o_sheet_bg, LV_OBJ_FLAG_HIDDEN);
    }
}

static void build_sheet(void)
{
    o_sheet_bg = box(lv_layer_top(), 0, 0, s_w, s_h, 0x000000, 0);
    lv_obj_set_style_bg_opa(o_sheet_bg, LV_OPA_60, 0);
    lv_obj_add_flag(o_sheet_bg, LV_OBJ_FLAG_CLICKABLE);   /* 背面への操作を止める */
    const int sw = s_land ? 640 : s_w, sh = 520;
    lv_obj_t *sh_ = box(o_sheet_bg, (s_w - sw) / 2, s_h - sh, sw, sh + 40, C_CARD, 40);
    lv_obj_set_style_border_width(sh_, 1, 0);
    lv_obj_set_style_border_color(sh_, lv_color_hex(C_BORDER), 0);
    lv_obj_t *grip = box(sh_, sw / 2 - 40, 16, 80, 8, C_TRACK, 4);
    (void)grip;
    text(sh_, &lv_font_montserrat_36, C_TEXT, 40, 44, "Settings");
    lv_obj_t *cap = text(sh_, &lv_font_montserrat_20, C_MUTED, 0, 120, "ANCHOR ID");
    lv_obj_align(cap, LV_ALIGN_TOP_MID, 0, 120);
    button(sh_, sw / 2 - 230, 160, 110, 110, C_TRACK, LV_SYMBOL_MINUS, &lv_font_montserrat_36, on_minus);
    l_sheet_id = text(sh_, &lv_font_montserrat_48, C_TEXT, 0, 170, "0");
    lv_obj_set_style_transform_scale(l_sheet_id, 384, 0);   /* 1.5倍 */
    lv_obj_set_style_transform_pivot_x(l_sheet_id, LV_PCT(50), 0);
    lv_obj_set_style_transform_pivot_y(l_sheet_id, LV_PCT(50), 0);
    button(sh_, sw / 2 + 120, 160, 110, 110, C_TRACK, LV_SYMBOL_PLUS, &lv_font_montserrat_36, on_plus);
    l_sheet_note = text(sh_, &lv_font_montserrat_20, C_MUTED, 0, 290, "");
    lv_obj_align(l_sheet_note, LV_ALIGN_TOP_MID, 0, 290);
    const int bw = (sw - 2 * 40 - GAP) / 2;
    button(sh_, 40, 360, bw, 96, C_TRACK, "Cancel", &lv_font_montserrat_28, on_cancel);
    button(sh_, 40 + bw + GAP, 360, bw, 96, C_ACCENT, "Save & Reboot", &lv_font_montserrat_28, on_save);
    lv_obj_add_flag(o_sheet_bg, LV_OBJ_FLAG_HIDDEN);
}

/* ---- 本体 ---- */
void anchor_ui_view_build(lv_display_t *disp, app_state_t *app)
{
    s_app = app;
    s_w = lv_display_get_horizontal_resolution(disp);
    s_h = lv_display_get_vertical_resolution(disp);
    s_land = s_w > s_h;
    lv_obj_t *scr = lv_screen_active();
    lv_obj_set_style_bg_color(scr, lv_color_hex(C_BG), 0);
    lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);
    lv_obj_remove_flag(scr, LV_OBJ_FLAG_SCROLLABLE);

    /* ヘッダ */
    text(scr, &lv_font_montserrat_20, C_MUTED, MARGIN, 44, "UWB ANCHOR");
    button(scr, s_w - MARGIN - 64, 32, 64, 48, C_CARD, LV_SYMBOL_SETTINGS, &lv_font_montserrat_24, on_gear);
    o_pill = box(scr, s_w - MARGIN - 64 - GAP - 200, 32, 200, 48, C_CARD, 24);
    lv_obj_set_style_border_width(o_pill, 1, 0);
    o_pill_dot = box(o_pill, 22, 18, 12, 12, C_GREEN, LV_RADIUS_CIRCLE);
    l_pill = text(o_pill, &lv_font_montserrat_20, C_TEXT, 46, 12, "");

    /* 左列（縦長では全幅） */
    const int col_w = s_land ? 600 : s_w - 2 * MARGIN;
    const int top = 104;
    lv_obj_t *hero = card(scr, MARGIN, top, col_w, 260);
    o_badge = box(hero, 32, 40, 180, 180, C_ACCENT, LV_RADIUS_CIRCLE);
    l_badge = text(o_badge, &lv_font_montserrat_48, 0xFFFFFF, 0, 0, "");
    lv_obj_center(l_badge);
    text(hero, &lv_font_montserrat_20, C_MUTED, 248, 56, "ANCHOR");
    l_role = text(hero, &lv_font_montserrat_48, C_TEXT, 248, 86, "");
    l_sub = text(hero, &lv_font_montserrat_20, C_MUTED, 248, 160, "");
    lv_label_set_long_mode(l_sub, LV_LABEL_LONG_WRAP);
    lv_obj_set_width(l_sub, col_w - 248 - 24);

    const char *caps[3] = { "TX RATE", "LATE TX", "RX ERRORS" };
    const int mw = (col_w - 2 * GAP) / 3, my = top + 260 + GAP;
    for (int i = 0; i < 3; i++) {
        lv_obj_t *m = card(scr, MARGIN + i * (mw + GAP), my, mw, 150);
        text(m, &lv_font_montserrat_20, C_MUTED, 24, 24, caps[i]);
        l_metric_val[i] = text(m, &lv_font_montserrat_48, C_TEXT, 24, 62, "");
        l_metric_unit[i] = text(m, &lv_font_montserrat_20, C_MUTED, 0, 84, "");
    }

    /* ほかの Anchor の一覧 */
    const int nx = s_land ? MARGIN + col_w + 2 * GAP : MARGIN;
    const int nw = s_land ? s_w - nx - MARGIN : col_w;
    const int ny = s_land ? top : my + 150 + 2 * GAP;
    l_nb_title = text(scr, &lv_font_montserrat_20, C_MUTED, nx, ny, "NEIGHBORS");
    l_nb_empty = text(scr, &lv_font_montserrat_24, C_MUTED, nx, ny + 44, "No anchors received yet");
    for (int i = 0; i < ANCHOR_MAX_IDS; i++) {
        lv_obj_t *c = card(scr, nx, ny + 40 + i * 100, nw, 88);
        s_row[i].card = c;
        s_row[i].dot = box(c, 24, 34, 20, 20, C_GREEN, LV_RADIUS_CIRCLE);
        s_row[i].name = text(c, &lv_font_montserrat_28, C_TEXT, 60, 14, "");
        /* マスターの印（小さなピル） */
        s_row[i].tag = box(c, 112, 18, 64, 24, C_ACCENT, 12);
        lv_obj_t *tl = text(s_row[i].tag, &lv_font_montserrat_14, 0xFFFFFF, 0, 0, "MASTER");
        lv_obj_center(tl);
        lv_obj_add_flag(s_row[i].tag, LV_OBJ_FLAG_HIDDEN);
        s_row[i].rate = text(c, &lv_font_montserrat_20, C_MUTED, 60, 50, "");
        /* 受信レートのバー（20Hz で満タン） */
        s_row[i].bar = lv_bar_create(c);
        lv_obj_remove_style_all(s_row[i].bar);
        lv_obj_set_pos(s_row[i].bar, 200, 40);
        lv_obj_set_size(s_row[i].bar, nw - 200 - 250, 8);
        lv_obj_set_style_bg_color(s_row[i].bar, lv_color_hex(C_TRACK), LV_PART_MAIN);
        lv_obj_set_style_bg_opa(s_row[i].bar, LV_OPA_COVER, LV_PART_MAIN);
        lv_obj_set_style_radius(s_row[i].bar, 4, LV_PART_MAIN);
        lv_obj_set_style_bg_color(s_row[i].bar, lv_color_hex(C_ACCENT), LV_PART_INDICATOR);
        lv_obj_set_style_bg_opa(s_row[i].bar, LV_OPA_COVER, LV_PART_INDICATOR);
        lv_obj_set_style_radius(s_row[i].bar, 4, LV_PART_INDICATOR);
        lv_bar_set_range(s_row[i].bar, 0, 20);
        /* 電波の強さ（4本） */
        for (int k = 0; k < 4; k++) {
            int bh = 10 + 8 * k;
            s_row[i].sig[k] = box(c, nw - 220 + k * 14, 62 - bh, 9, bh, C_TRACK, 2);
        }
        s_row[i].dbm = text(c, &lv_font_montserrat_20, C_MUTED, nw - 150, 32, "");
        lv_obj_add_flag(c, LV_OBJ_FLAG_HIDDEN);
    }
    l_footer = text(scr, &lv_font_montserrat_14, C_MUTED, MARGIN, s_h - MARGIN - 18, "");
    build_sheet();
    anchor_ui_view_update(app);
}

static int sig_bars(float dbm)
{
    return dbm > -75 ? 4 : dbm > -82 ? 3 : dbm > -89 ? 2 : 1;
}

void anchor_ui_view_update(const app_state_t *app)
{
    const anchor_stats_t *s = &app->stats;
    const uint8_t id = app->settings.anchor_id;
    uint32_t pill_col, badge_col;
    const char *pill;
    if (!app->uwb_ok) {
        pill = "ERROR";
        pill_col = badge_col = C_RED;
    } else if (s->synced) {
        pill = "SYNCED";
        pill_col = C_GREEN;
        badge_col = s->is_master ? C_ACCENT : C_TEAL;
    } else {
        pill = "SEARCHING";
        pill_col = badge_col = C_AMBER;
    }
    lv_label_set_text(l_pill, pill);
    lv_obj_set_style_text_color(l_pill, lv_color_hex(pill_col), 0);
    lv_obj_set_style_border_color(o_pill, lv_color_hex(pill_col), 0);
    lv_obj_set_style_bg_color(o_pill_dot, lv_color_hex(pill_col), 0);

    lv_obj_set_style_bg_color(o_badge, lv_color_hex(badge_col), 0);
    lv_label_set_text_fmt(l_badge, "A%u", id);
    lv_obj_center(l_badge);
    if (!app->uwb_ok) {
        lv_label_set_text(l_role, "Not ready");
        const char *e = "Initializing UWB...";
        switch (app->uwb_err_code) {
        case DW3K_ERR_SPI: e = "SPI / GPIO error"; break;
        case DW3K_ERR_NO_DEVICE: e = "UWB chip not found. Check wiring and power."; break;
        case DW3K_ERR_RCINIT: e = "Chip did not start. Check reset and power."; break;
        case DW3K_ERR_PLL: e = "PLL did not lock. Check power supply."; break;
        case DW3K_ERR_PGF_CAL: e = "RX calibration failed. Check power supply."; break;
        default: break;
        }
        lv_label_set_text(l_sub, e);
    } else if (s->is_master) {
        lv_label_set_text(l_role, "Master");
        lv_label_set_text_fmt(l_sub, "Sets the timing for all anchors\nseq %u", s->seq);
    } else if (s->master_id >= 0) {
        lv_label_set_text(l_role, "Slave");
        lv_label_set_text_fmt(l_sub, "%s A%d\nseq %u", s->synced ? "Following" : "Lost", s->master_id, s->seq);
    } else {
        lv_label_set_text(l_role, "Waiting");
        lv_label_set_text(l_sub, "Looking for a master...");
    }

    /* 指標 */
    char v[16];
    snprintf(v, sizeof v, "%.0f", app->tx_rate_hz);
    lv_label_set_text(l_metric_val[0], app->uwb_ok ? v : "-");
    lv_label_set_text(l_metric_unit[0], app->uwb_ok ? "Hz" : "");
    lv_label_set_text_fmt(l_metric_val[1], "%lu", (unsigned long)(s->tx_late + s->tx_skipped));
    lv_label_set_text_fmt(l_metric_val[2], "%lu", (unsigned long)s->rx_err);
    lv_obj_set_style_text_color(l_metric_val[1], lv_color_hex(s->tx_late + s->tx_skipped ? C_AMBER : C_TEXT), 0);
    for (int i = 0; i < 3; i++) {
        lv_obj_update_layout(l_metric_val[i]);
        lv_obj_set_x(l_metric_unit[i], 24 + lv_obj_get_width(l_metric_val[i]) + 8);
    }

    /* 一覧 */
    int n = 0;
    for (int i = 0; i < ANCHOR_MAX_IDS; i++) {
        lv_obj_t *c = s_row[i].card;
        if (!s->rx_anchor[i] || i == id) {
            lv_obj_add_flag(c, LV_OBJ_FLAG_HIDDEN);
            continue;
        }
        lv_obj_remove_flag(c, LV_OBJ_FLAG_HIDDEN);
        lv_obj_set_y(c, lv_obj_get_y(l_nb_title) + 40 + n * 100);
        n++;
        float hz = app->rx_rate_hz[i];
        uint32_t col = hz >= 18 ? C_GREEN : hz >= 5 ? C_AMBER : C_RED;
        lv_obj_set_style_bg_color(s_row[i].dot, lv_color_hex(col), 0);
        /* LVGL の printf は浮動小数点に対応していないので、snprintf で整形する */
        char t[24];
        lv_label_set_text_fmt(s_row[i].name, "A%d", i);
        if (s->master_id == i)
            lv_obj_remove_flag(s_row[i].tag, LV_OBJ_FLAG_HIDDEN);
        else
            lv_obj_add_flag(s_row[i].tag, LV_OBJ_FLAG_HIDDEN);
        snprintf(t, sizeof t, "%.0f Hz", hz);
        lv_label_set_text(s_row[i].rate, t);
        lv_bar_set_value(s_row[i].bar, hz > 20 ? 20 : (int32_t)hz, LV_ANIM_OFF);
        lv_obj_set_style_bg_color(s_row[i].bar, lv_color_hex(col), LV_PART_INDICATOR);
        int bars = hz > 0 ? sig_bars(s->fp_pwr[i]) : 0;
        for (int k = 0; k < 4; k++)
            lv_obj_set_style_bg_color(s_row[i].sig[k], lv_color_hex(k < bars ? C_TEXT : C_TRACK), 0);
        snprintf(t, sizeof t, "%.1f dBm", s->fp_pwr[i]);
        lv_label_set_text(s_row[i].dbm, t);
    }
    if (n)
        lv_obj_add_flag(l_nb_empty, LV_OBJ_FLAG_HIDDEN);
    else
        lv_obj_remove_flag(l_nb_empty, LV_OBJ_FLAG_HIDDEN);

    lv_label_set_text_fmt(l_footer, "DEV 0x%08lX    CODE %u    ANT %u/%u    CFG %u",
                          (unsigned long)app->dev_id, app->settings.preamble_code, app->settings.rx_ant_delay,
                          app->settings.tx_ant_delay, app->settings.cfg_ver);
}
