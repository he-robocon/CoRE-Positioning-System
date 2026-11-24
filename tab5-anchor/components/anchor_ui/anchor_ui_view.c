/* Tab5 Anchor の画面（LVGL 9、横長 1280×720）。BSP に依存しないので、ホストPCでも描画できる。
 *
 * デザインは CoRE の大会ツール（Auto Referee・審判パネル・フィールドビュー）に合わせた:
 * 濃紺の背景、角丸のカード、状態色で塗ったバナーとチップ、光るフィールド図。
 *
 *  ┌ ▌UWB ANCHOR  NODE A2 ······ [SLAVE] [SYNC OK] [UWB ONLINE] ┐
 *  ├──────────────────────── 状態色のライン ──────────────────────┤
 *  │ ┌ FIELD ───────────────┐ ┌ SYNCED TO A0 ──────────────────┐ │
 *  │ │   A3 ●────────● A2   │ │ [TX RATE 20] [LATE TX 0] [RX ERRORS 3] │
 *  │ │    │  ⟋(⑥)   │     │ │ NEIGHBORS                3 LINKED │
 *  │ │   A0 ●────────◎ A1   │ │ (A0) ANCHOR 0 [MASTER] [20 Hz] [▂▄▆█]│
 *  │ └──────────────────────┘ └──────────────────────────────────┘ │
 *  └ DEV 0xDECA0302 / CODE 9 / ANT DELAY ...         [⚙ SETTINGS] ┘
 *
 * 表示は英語。フォントは Montserrat（SIL OFL）の太さ違いを LVGL 形式にしたもの（fonts/）。
 * ASCII 以外の文字を使ったら fonts/gen_fonts.py を実行し直すこと。
 */
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "anchor_ui.h"

LV_FONT_DECLARE(ui_16);
LV_FONT_DECLARE(ui_20);
LV_FONT_DECLARE(ui_24b);
LV_FONT_DECLARE(ui_32b);
LV_FONT_DECLARE(num_56b);

/* ---- 色（CoRE のツールに合わせる） ---- */
#define C_BG      0x0B0F17
#define C_PANEL   0x111722
#define C_CARD    0x161D29
#define C_BORDER  0x2A3342
#define C_TEXT    0xF2F5F9
#define C_MUTED   0x8D99AB
#define C_DIM     0x5D6878
#define C_ORANGE  0xF39C12
#define C_GREEN   0x1E7A45
#define C_GREEN_L 0x3DDC84
#define C_AMBER   0xFFB31A
#define C_AMBER_D 0x5A3C00
#define C_RED     0x9E2A35
#define C_RED_L   0xFF5A5F
#define C_BLUE    0x5B7CFF
#define C_FIELD   0xA9C1FF
#define C_GRID    0x1E2946
#define C_TRACK   0x2A3342
#define C_INK     0x1A1200

#define W 1280
#define H 720

static app_state_t *s_app;

/* ヘッダ */
static lv_obj_t *l_node, *o_chip[3], *l_chip[3], *o_line;
static int s_chip_w[3];
/* バナー・指標 */
static lv_obj_t *o_banner, *l_banner;
static lv_obj_t *o_tile[3], *l_tile_cap[3], *l_tile_val[3], *l_tile_unit[3];
static lv_obj_t *l_nb_count, *l_nb_empty;
static struct {
    lv_obj_t *card, *badge, *badge_l, *name, *tag, *rate_box, *rate, *sig[4], *dbm;
} s_row[ANCHOR_MAX_IDS];
/* フィールド図 */
#define MAP_IDS 6
static lv_obj_t *o_node[MAP_IDS], *l_node_id[MAP_IDS], *o_link[MAP_IDS], *o_link_glow[MAP_IDS];
static lv_point_precise_t s_link_pts[MAP_IDS][2];
static int s_fx, s_fy;   /* フィールド左下（0,0）の画面座標（パネル内） */
#define S_PX 40          /* 1m あたりの画素数 */
/* フッタ・設定 */
static lv_obj_t *l_footer, *o_modal, *l_set_id, *l_set_note;

/* ---------------------------------------------------------------------- */
static lv_obj_t *box(lv_obj_t *p, int x, int y, int w, int h, uint32_t bg, int r)
{
    lv_obj_t *o = lv_obj_create(p);
    lv_obj_remove_style_all(o);
    lv_obj_set_pos(o, x, y);
    lv_obj_set_size(o, w, h);
    lv_obj_set_style_bg_color(o, lv_color_hex(bg), 0);
    lv_obj_set_style_bg_opa(o, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(o, r, 0);
    lv_obj_remove_flag(o, LV_OBJ_FLAG_SCROLLABLE);
    return o;
}

static void outline(lv_obj_t *o, uint32_t col, int wdt)
{
    lv_obj_set_style_border_color(o, lv_color_hex(col), 0);
    lv_obj_set_style_border_width(o, wdt, 0);
}

static lv_obj_t *text(lv_obj_t *p, const lv_font_t *f, uint32_t col, int x, int y, const char *s)
{
    lv_obj_t *l = lv_label_create(p);
    lv_obj_set_style_text_font(l, f, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(col), 0);
    lv_obj_set_pos(l, x, y);
    lv_label_set_text(l, s);
    return l;
}

/* 大文字のラベルは字間を空けて、ツールらしい見た目にする */
static lv_obj_t *caps_style(lv_obj_t *l, int space)
{
    lv_obj_set_style_text_letter_space(l, space, 0);
    return l;
}

static lv_obj_t *button(lv_obj_t *p, int x, int y, int w, int h, uint32_t bg, uint32_t border, const char *s,
                        lv_event_cb_t cb)
{
    lv_obj_t *b = lv_button_create(p);
    lv_obj_remove_style_all(b);
    lv_obj_set_pos(b, x, y);
    lv_obj_set_size(b, w, h);
    lv_obj_set_style_bg_color(b, lv_color_hex(bg), 0);
    lv_obj_set_style_bg_opa(b, LV_OPA_COVER, 0);
    lv_obj_set_style_bg_opa(b, LV_OPA_60, LV_STATE_PRESSED);
    lv_obj_set_style_radius(b, 10, 0);
    if (border)
        outline(b, border, 2);
    lv_obj_add_event_cb(b, cb, LV_EVENT_CLICKED, NULL);
    lv_obj_t *l = lv_label_create(b);
    lv_obj_set_style_text_font(l, &ui_24b, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(C_TEXT), 0);
    lv_obj_set_style_text_letter_space(l, 1, 0);
    lv_label_set_text(l, s);
    lv_obj_center(l);
    return b;
}

static void glow(lv_obj_t *o, uint32_t col, int width)
{
    lv_obj_set_style_shadow_color(o, lv_color_hex(col), 0);
    lv_obj_set_style_shadow_width(o, width, 0);
    lv_obj_set_style_shadow_spread(o, 1, 0);
    lv_obj_set_style_shadow_opa(o, LV_OPA_60, 0);
}

static lv_obj_t *polyline(lv_obj_t *p, const lv_point_precise_t *pts, int n, uint32_t col, int w, lv_opa_t opa)
{
    lv_obj_t *l = lv_line_create(p);
    lv_line_set_points(l, pts, (uint32_t)n);
    lv_obj_set_style_line_color(l, lv_color_hex(col), 0);
    lv_obj_set_style_line_width(l, w, 0);
    lv_obj_set_style_line_opa(l, opa, 0);
    lv_obj_set_style_line_rounded(l, true, 0);
    return l;
}

/* フィールド座標 [m] → パネル内の画面座標 */
static lv_point_precise_t fpt(double x, double y)
{
    lv_point_precise_t p = { (lv_value_precise_t)(s_fx + x * S_PX), (lv_value_precise_t)(s_fy - y * S_PX) };
    return p;
}

/* ID ごとの想定位置（packet-spec の配置: 四隅 → 長辺の中央） */
static const double k_anchor_pos[MAP_IDS][2] = {
    { -0.3, -0.3 }, { 12.3, -0.3 }, { 12.3, 8.3 }, { -0.3, 8.3 }, { 6.0, -0.3 }, { 6.0, 8.3 },
};

/* ---- 設定（モーダル） ---- */
static void set_refresh(void)
{
    lv_label_set_text_fmt(l_set_id, "%u", s_app->pending.anchor_id);
    lv_obj_align(l_set_id, LV_ALIGN_TOP_MID, 0, 140);
    lv_label_set_text(l_set_note, s_app->pending.anchor_id != s_app->settings.anchor_id
                                      ? "APPLIES AFTER REBOOT" : "CURRENT ID");
    lv_obj_align(l_set_note, LV_ALIGN_TOP_MID, 0, 232);
}
static void on_open(lv_event_t *e) { anchor_ui_view_show_settings(true); }
static void on_cancel(lv_event_t *e)
{
    s_app->pending = s_app->settings;
    anchor_ui_view_show_settings(false);
}
static void on_minus(lv_event_t *e)
{
    if (s_app->pending.anchor_id > 0)
        s_app->pending.anchor_id--;
    set_refresh();
}
static void on_plus(lv_event_t *e)
{
    if (s_app->pending.anchor_id < ANCHOR_MAX_IDS - 1)
        s_app->pending.anchor_id++;
    set_refresh();
}
static void on_save(lv_event_t *e) { app_save_and_reboot(); }

void anchor_ui_view_show_settings(bool show)
{
    if (show) {
        set_refresh();
        lv_obj_remove_flag(o_modal, LV_OBJ_FLAG_HIDDEN);
    } else {
        lv_obj_add_flag(o_modal, LV_OBJ_FLAG_HIDDEN);
    }
}

static void build_modal(void)
{
    o_modal = box(lv_layer_top(), 0, 0, W, H, 0x000000, 0);
    lv_obj_set_style_bg_opa(o_modal, LV_OPA_70, 0);
    lv_obj_add_flag(o_modal, LV_OBJ_FLAG_CLICKABLE);
    const int mw = 680, mh = 470;
    lv_obj_t *m = box(o_modal, (W - mw) / 2, (H - mh) / 2, mw, mh, C_PANEL, 16);
    outline(m, C_BORDER, 1);
    box(m, 32, 30, 6, 36, C_ORANGE, 3);
    caps_style(text(m, &ui_32b, C_TEXT, 52, 28, "SETTINGS"), 2);
    /* Anchor ID のグループ（Auto Referee の「スタンドアロン設定」の枠に合わせる） */
    lv_obj_t *g = box(m, 32, 90, mw - 64, 180, C_PANEL, 10);
    outline(g, C_BORDER, 1);
    caps_style(text(g, &ui_16, C_MUTED, 20, 14, "ANCHOR ID  /  TDMA SLOT"), 2);
    const int cx = (mw - 64) / 2;
    button(g, cx - 66 - 16 - 90, 50, 90, 90, C_CARD, C_BORDER, LV_SYMBOL_MINUS, on_minus);
    lv_obj_t *v = box(g, cx - 66, 50, 132, 90, C_BG, 10);
    outline(v, C_FIELD, 2);
    button(g, cx + 66 + 16, 50, 90, 90, C_CARD, C_BORDER, LV_SYMBOL_PLUS, on_plus);
    l_set_id = text(m, &num_56b, C_TEXT, 0, 140, "0");
    l_set_note = text(m, &ui_16, C_MUTED, 0, 232, "");
    text(m, &ui_16, C_DIM, 32, 288, "Antenna delay and preamble code: serial console (set / save)");
    const int bw = (mw - 64 - 16) / 2;
    button(m, 32, mh - 32 - 72, bw, 72, C_CARD, C_BORDER, "CANCEL", on_cancel);
    button(m, 32 + bw + 16, mh - 32 - 72, bw, 72, C_ORANGE, 0, "SAVE & REBOOT", on_save);
    lv_obj_add_flag(o_modal, LV_OBJ_FLAG_HIDDEN);
}

/* ---- フィールド図 ---- */
static void build_map(lv_obj_t *scr)
{
    lv_obj_t *p = box(scr, 24, 104, 552, 556, C_PANEL, 14);
    outline(p, C_BORDER, 1);
    caps_style(text(p, &ui_24b, C_TEXT, 24, 18, "FIELD"), 2);
    caps_style(text(p, &ui_16, C_ORANGE, 124, 25, "ANCHOR MAP  12 x 8 m"), 2);

    s_fx = 36;
    s_fy = 92 + 8 * S_PX + 16;
    /* 1m ごとのグリッド */
    static lv_point_precise_t grid[20][2];
    int gi = 0;
    for (int x = 1; x < 12; x++, gi++) {
        grid[gi][0] = fpt(x, 0);
        grid[gi][1] = fpt(x, 8);
        polyline(p, grid[gi], 2, C_GRID, 1, LV_OPA_COVER);
    }
    for (int y = 1; y < 8; y++, gi++) {
        grid[gi][0] = fpt(0, y);
        grid[gi][1] = fpt(12, y);
        polyline(p, grid[gi], 2, C_GRID, 1, LV_OPA_COVER);
    }
    /* 陣地（赤: 左、青: 右。点対称） */
    static lv_point_precise_t zr1[7], zr2[5], zb1[7], zb2[5];
    const double z1[7][2] = { { 0, 8 }, { 2.5, 8 }, { 2.5, 6.8 }, { 1.25, 6.8 }, { 1.25, 4.4 }, { 0, 4.4 }, { 0, 8 } };
    const double z2[5][2] = { { 0, 2.4 }, { 1.6, 2.4 }, { 1.6, 0 }, { 0, 0 }, { 0, 2.4 } };
    for (int i = 0; i < 7; i++) {
        zr1[i] = fpt(z1[i][0], z1[i][1]);
        zb1[i] = fpt(12 - z1[i][0], 8 - z1[i][1]);
    }
    for (int i = 0; i < 5; i++) {
        zr2[i] = fpt(z2[i][0], z2[i][1]);
        zb2[i] = fpt(12 - z2[i][0], 8 - z2[i][1]);
    }
    polyline(p, zr1, 7, C_RED_L, 2, LV_OPA_70);
    polyline(p, zr2, 5, C_RED_L, 2, LV_OPA_70);
    polyline(p, zb1, 7, C_BLUE, 2, LV_OPA_80);
    polyline(p, zb2, 5, C_BLUE, 2, LV_OPA_80);
    /* フィールドの外枠（光らせる） */
    lv_obj_t *f = box(p, s_fx, s_fy - 8 * S_PX, 12 * S_PX, 8 * S_PX, C_PANEL, 2);
    lv_obj_set_style_bg_opa(f, LV_OPA_TRANSP, 0);
    outline(f, C_FIELD, 2);
    glow(f, C_BLUE, 28);
    lv_obj_set_style_shadow_opa(f, LV_OPA_40, 0);
    /* 中央の構造物（⑥）と壁際（⑦） */
    static lv_point_precise_t c6[2], s7a[2], s7b[2];
    c6[0] = fpt(5.16, 3.2);
    c6[1] = fpt(6.93, 4.86);
    polyline(p, c6, 2, C_AMBER, 18, LV_OPA_20);
    polyline(p, c6, 2, C_AMBER, 3, LV_OPA_COVER);
    s7a[0] = fpt(1.8, 0.2);
    s7a[1] = fpt(1.8, 1.2);
    s7b[0] = fpt(10.2, 6.8);
    s7b[1] = fpt(10.2, 7.8);
    polyline(p, s7a, 2, C_FIELD, 4, LV_OPA_70);
    polyline(p, s7b, 2, C_FIELD, 4, LV_OPA_70);

    /* 自分 → 受信中の Anchor の線（あとで更新） */
    for (int i = 0; i < MAP_IDS; i++) {
        s_link_pts[i][0] = s_link_pts[i][1] = fpt(k_anchor_pos[i][0], k_anchor_pos[i][1]);
        o_link_glow[i] = polyline(p, s_link_pts[i], 2, C_AMBER, 14, LV_OPA_20);
        o_link[i] = polyline(p, s_link_pts[i], 2, C_AMBER, 4, LV_OPA_90);
        lv_obj_add_flag(o_link_glow[i], LV_OBJ_FLAG_HIDDEN);
        lv_obj_add_flag(o_link[i], LV_OBJ_FLAG_HIDDEN);
    }
    /* Anchor のノード */
    for (int i = 0; i < MAP_IDS; i++) {
        lv_point_precise_t c = fpt(k_anchor_pos[i][0], k_anchor_pos[i][1]);
        o_node[i] = box(p, (int)c.x - 14, (int)c.y - 14, 28, 28, C_TRACK, LV_RADIUS_CIRCLE);
        outline(o_node[i], C_BG, 3);
        bool top = k_anchor_pos[i][1] > 4;
        l_node_id[i] = text(p, &ui_20, C_MUTED, (int)c.x - 14, top ? (int)c.y - 46 : (int)c.y + 20, "");
    }
    /* 凡例 */
    const int ly = 498;
    const struct { uint32_t c; const char *t; } leg[4] = {
        { C_GREEN_L, "LINKED" }, { C_AMBER, "WEAK" }, { C_TRACK, "NO SIGNAL" }, { C_ORANGE, "THIS NODE" } };
    int lx = 24;
    for (int k = 0; k < 4; k++) {
        box(p, lx, ly + 6, 16, 16, leg[k].c, LV_RADIUS_CIRCLE);
        lv_obj_t *l = text(p, &ui_16, C_MUTED, lx + 24, ly + 2, leg[k].t);
        lv_obj_update_layout(l);
        lx += 24 + lv_obj_get_width(l) + 28;
    }
    text(p, &ui_16, C_DIM, 24, 526, "Positions assumed from ID: corners, then long-side centers");
}

/* ---- 本体 ---- */
void anchor_ui_view_build(lv_display_t *disp, app_state_t *app)
{
    (void)disp;
    s_app = app;
    lv_obj_t *scr = lv_screen_active();
    lv_obj_set_style_bg_color(scr, lv_color_hex(C_BG), 0);
    lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);
    lv_obj_remove_flag(scr, LV_OBJ_FLAG_SCROLLABLE);

    /* ヘッダ */
    box(scr, 24, 22, 6, 40, C_ORANGE, 3);
    lv_obj_t *title = text(scr, &ui_32b, C_TEXT, 44, 20, "UWB ANCHOR");
    caps_style(title, 3);
    lv_obj_update_layout(title);
    l_node = text(scr, &ui_32b, C_ORANGE, 44 + lv_obj_get_width(title) + 20, 20, "");
    for (int i = 0; i < 3; i++) {
        o_chip[i] = box(scr, W - 24 - (3 - i) * 196 + 16, 14, 180, 56, C_CARD, 10);
        l_chip[i] = caps_style(text(o_chip[i], &ui_24b, C_TEXT, 0, 0, ""), 1);
    }
    o_line = box(scr, 0, 84, W, 3, C_GREEN_L, 0);
    glow(o_line, C_GREEN_L, 20);

    build_map(scr);

    /* 右側: バナー・指標・一覧 */
    const int rx = 600, rw = W - 24 - rx;
    o_banner = box(scr, rx, 104, rw, 72, C_GREEN, 10);
    l_banner = caps_style(text(o_banner, &ui_32b, C_TEXT, 24, 0, ""), 2);

    const char *caps[3] = { "TX RATE", "LATE TX", "RX ERRORS" };
    const int tw = (rw - 2 * 16) / 3;
    for (int i = 0; i < 3; i++) {
        o_tile[i] = box(scr, rx + i * (tw + 16), 192, tw, 120, C_CARD, 12);
        outline(o_tile[i], C_BORDER, 1);
        l_tile_cap[i] = caps_style(text(o_tile[i], &ui_16, C_MUTED, 20, 14, caps[i]), 2);
        l_tile_val[i] = text(o_tile[i], &num_56b, C_TEXT, 20, 42, "");
        l_tile_unit[i] = text(o_tile[i], &ui_20, C_MUTED, 0, 72, "");
    }

    caps_style(text(scr, &ui_20, C_MUTED, rx, 330, "NEIGHBORS"), 2);
    l_nb_count = caps_style(text(scr, &ui_20, C_MUTED, rx + rw - 60, 330, ""), 2);
    l_nb_empty = text(scr, &ui_24b, C_DIM, rx, 380, "NO ANCHORS RECEIVED YET");
    for (int i = 0; i < ANCHOR_MAX_IDS; i++) {
        lv_obj_t *c = box(scr, rx, 366, rw, 72, C_CARD, 12);
        outline(c, C_BORDER, 1);
        s_row[i].card = c;
        s_row[i].badge = box(c, 14, 10, 52, 52, C_TRACK, LV_RADIUS_CIRCLE);
        s_row[i].badge_l = text(s_row[i].badge, &ui_24b, C_TEXT, 0, 0, "");
        s_row[i].name = caps_style(text(c, &ui_20, C_TEXT, 84, 0, ""), 1);
        s_row[i].tag = box(c, 210, 0, 104, 30, C_ORANGE, 15);
        lv_obj_t *tl = text(s_row[i].tag, &ui_16, C_INK, 0, 0, "MASTER");
        caps_style(tl, 1);
        lv_obj_center(tl);
        s_row[i].rate_box = box(c, rw - 330, 8, 150, 56, C_BG, 10);
        s_row[i].rate = text(s_row[i].rate_box, &ui_24b, C_GREEN_L, 0, 0, "");
        for (int k = 0; k < 4; k++)
            s_row[i].sig[k] = box(c, rw - 160 + k * 13, 30, 9, 10, C_TRACK, 2);
        s_row[i].dbm = text(c, &ui_16, C_MUTED, rw - 100, 0, "");
        lv_obj_add_flag(c, LV_OBJ_FLAG_HIDDEN);
    }

    /* フッタ */
    l_footer = text(scr, &ui_16, C_MUTED, 24, 684, "");
    button(scr, W - 24 - 230, 670, 230, 44, C_CARD, C_BORDER, LV_SYMBOL_SETTINGS "  SETTINGS", on_open);

    build_modal();
    anchor_ui_view_update(app);
}

static void chip(int i, const char *s, uint32_t bg, uint32_t border, uint32_t fg)
{
    lv_label_set_text(l_chip[i], s);
    lv_obj_set_style_text_color(l_chip[i], lv_color_hex(fg), 0);
    lv_obj_set_style_bg_color(o_chip[i], lv_color_hex(bg), 0);
    outline(o_chip[i], border, border == bg ? 0 : 2);
    int w = lv_text_get_width(s, strlen(s), &ui_24b, 1) + 56;
    s_chip_w[i] = w < 150 ? 150 : w;
    lv_obj_set_width(o_chip[i], s_chip_w[i]);
    lv_obj_center(l_chip[i]);
}

/* チップを右から詰めて並べる */
static void layout_chips(void)
{
    int x = W - 24;
    for (int i = 2; i >= 0; i--) {
        x -= s_chip_w[i];
        lv_obj_set_x(o_chip[i], x);
        x -= 14;
    }
}

static uint32_t quality_color(float hz)
{
    return hz >= 18 ? C_GREEN_L : hz >= 5 ? C_AMBER : C_RED_L;
}

void anchor_ui_view_update(const app_state_t *app)
{
    const anchor_stats_t *s = &app->stats;
    const int me = app->settings.anchor_id;
    char t[128];

    /* ---- ヘッダ ---- */
    lv_label_set_text_fmt(l_node, "NODE A%d", me);
    uint32_t line_col;
    if (!app->uwb_ok) {
        chip(0, "---", C_CARD, C_BORDER, C_MUTED);
        chip(1, "SYNC ---", C_CARD, C_BORDER, C_MUTED);
        chip(2, "UWB ERROR", C_RED, C_RED, C_TEXT);
        line_col = C_RED_L;
    } else {
        if (s->is_master)
            chip(0, LV_SYMBOL_OK " MASTER", 0x3A2606, C_ORANGE, C_ORANGE);
        else
            chip(0, "SLAVE", C_CARD, C_BORDER, C_TEXT);
        if (s->synced)
            chip(1, "SYNC OK", C_GREEN, C_GREEN, C_TEXT);
        else
            chip(1, "SEARCHING", C_AMBER_D, C_AMBER_D, C_AMBER);
        chip(2, "UWB ONLINE", C_GREEN, C_GREEN, C_TEXT);
        line_col = s->synced ? C_GREEN_L : C_AMBER;
    }
    layout_chips();
    lv_obj_set_style_bg_color(o_line, lv_color_hex(line_col), 0);
    lv_obj_set_style_shadow_color(o_line, lv_color_hex(line_col), 0);

    /* ---- バナー ---- */
    uint32_t bcol = C_GREEN;
    if (!app->uwb_ok) {
        const char *e = "INITIALIZING UWB...";
        switch (app->uwb_err_code) {
        case DW3K_ERR_SPI: e = "UWB ERROR  /  SPI OR GPIO INIT FAILED"; break;
        case DW3K_ERR_NO_DEVICE: e = "UWB ERROR  /  CHIP NOT FOUND"; break;
        case DW3K_ERR_RCINIT: e = "UWB ERROR  /  CHIP DID NOT START"; break;
        case DW3K_ERR_PLL: e = "UWB ERROR  /  PLL NOT LOCKED"; break;
        case DW3K_ERR_PGF_CAL: e = "UWB ERROR  /  RX CALIBRATION FAILED"; break;
        default: break;
        }
        snprintf(t, sizeof t, "%s", e);
        bcol = app->uwb_err_code ? C_RED : C_CARD;
    } else if (s->is_master) {
        snprintf(t, sizeof t, "RUNNING AS MASTER");
    } else if (s->synced) {
        snprintf(t, sizeof t, "SYNCED TO A%d", s->master_id);
    } else {
        snprintf(t, sizeof t, "SEARCHING FOR MASTER...");
        bcol = C_AMBER_D;
    }
    lv_label_set_text(l_banner, t);
    lv_obj_set_style_bg_color(o_banner, lv_color_hex(bcol), 0);
    lv_obj_align(l_banner, LV_ALIGN_LEFT_MID, 24, 0);

    /* ---- 指標（LVGL の printf は小数非対応なので snprintf で整形） ---- */
    unsigned long late = (unsigned long)(s->tx_late + s->tx_skipped);
    snprintf(t, sizeof t, "%.0f", app->tx_rate_hz);
    lv_label_set_text(l_tile_val[0], app->uwb_ok ? t : "-");
    lv_label_set_text(l_tile_unit[0], app->uwb_ok ? "Hz" : "");
    lv_label_set_text_fmt(l_tile_val[1], "%lu", late);
    lv_label_set_text(l_tile_unit[1], "");
    lv_label_set_text_fmt(l_tile_val[2], "%lu", (unsigned long)s->rx_err);
    lv_label_set_text(l_tile_unit[2], "");
    for (int i = 0; i < 3; i++) {
        /* 問題があるタイルは黄色で塗る（審判パネルのカウントダウンと同じ見せ方） */
        bool warn = (i == 0 && app->uwb_ok && app->tx_rate_hz < 18) || (i == 1 && late > 0);
        lv_obj_set_style_bg_color(o_tile[i], lv_color_hex(warn ? C_AMBER : C_CARD), 0);
        lv_obj_set_style_text_color(l_tile_val[i], lv_color_hex(warn ? C_INK : C_TEXT), 0);
        lv_obj_set_style_text_color(l_tile_cap[i], lv_color_hex(warn ? 0x3A2A00 : C_MUTED), 0);
        lv_obj_set_style_text_color(l_tile_unit[i], lv_color_hex(warn ? 0x3A2A00 : C_MUTED), 0);
        lv_obj_update_layout(l_tile_val[i]);
        lv_obj_set_x(l_tile_unit[i], 20 + lv_obj_get_width(l_tile_val[i]) + 8);
    }

    /* ---- 一覧 ---- */
    int n = 0;
    for (int i = 0; i < ANCHOR_MAX_IDS; i++)
        n += (s->rx_anchor[i] && i != me);
    const bool big = n <= 3;
    const int rh = big ? 80 : 50, gap = big ? 12 : 6;
    int k = 0;
    for (int i = 0; i < ANCHOR_MAX_IDS; i++) {
        lv_obj_t *c = s_row[i].card;
        if (!s->rx_anchor[i] || i == me) {
            lv_obj_add_flag(c, LV_OBJ_FLAG_HIDDEN);
            continue;
        }
        lv_obj_remove_flag(c, LV_OBJ_FLAG_HIDDEN);
        lv_obj_set_y(c, 366 + k * (rh + gap));
        lv_obj_set_height(c, rh);
        k++;
        const int cw = lv_obj_get_width(c);
        float hz = app->rx_rate_hz[i];
        uint32_t qc = quality_color(hz);
        const int bd = rh - 20;
        lv_obj_set_size(s_row[i].badge, bd, bd);
        lv_obj_set_pos(s_row[i].badge, 14, 10);
        lv_obj_set_style_bg_color(s_row[i].badge, lv_color_hex(s->master_id == i ? C_ORANGE : 0x2B3A55), 0);
        lv_label_set_text_fmt(s_row[i].badge_l, "A%d", i);
        lv_obj_set_style_text_font(s_row[i].badge_l, big ? &ui_24b : &ui_16, 0);
        lv_obj_set_style_text_color(s_row[i].badge_l, lv_color_hex(s->master_id == i ? C_INK : C_TEXT), 0);
        lv_obj_center(s_row[i].badge_l);
        lv_label_set_text_fmt(s_row[i].name, "ANCHOR %d", i);
        lv_obj_align(s_row[i].name, LV_ALIGN_LEFT_MID, 14 + bd + 18, 0);
        if (s->master_id == i)
            lv_obj_remove_flag(s_row[i].tag, LV_OBJ_FLAG_HIDDEN);
        else
            lv_obj_add_flag(s_row[i].tag, LV_OBJ_FLAG_HIDDEN);
        lv_obj_update_layout(s_row[i].name);
        lv_obj_align(s_row[i].tag, LV_ALIGN_LEFT_MID, 14 + bd + 18 + lv_obj_get_width(s_row[i].name) + 14, 0);
        /* 受信レート（審判パネルの「ピットイン」ボタンのような枠） */
        lv_obj_set_size(s_row[i].rate_box, 130, rh - 16);
        lv_obj_set_pos(s_row[i].rate_box, cw - 306, 8);
        outline(s_row[i].rate_box, qc, 2);
        lv_obj_set_style_bg_color(s_row[i].rate_box, lv_color_hex(qc == C_GREEN_L ? 0x10231A : 0x2A2008), 0);
        snprintf(t, sizeof t, "%.0f Hz", hz);
        lv_label_set_text(s_row[i].rate, t);
        lv_obj_set_style_text_color(s_row[i].rate, lv_color_hex(qc), 0);
        lv_obj_center(s_row[i].rate);
        /* 電波の強さ（4本） */
        float dbm = s->fp_pwr[i];
        int bars = hz <= 0 ? 0 : dbm > -75 ? 4 : dbm > -82 ? 3 : dbm > -89 ? 2 : 1;
        const int base = rh / 2 + (big ? 16 : 12), step = big ? 8 : 6, h0 = big ? 10 : 6;
        for (int b = 0; b < 4; b++) {
            int bh = h0 + step * b;
            lv_obj_set_pos(s_row[i].sig[b], cw - 160 + b * 13, base - bh);
            lv_obj_set_height(s_row[i].sig[b], bh);
            lv_obj_set_style_bg_color(s_row[i].sig[b], lv_color_hex(b < bars ? C_TEXT : C_TRACK), 0);
        }
        snprintf(t, sizeof t, "%.1f dBm", dbm);
        lv_label_set_text(s_row[i].dbm, t);
        lv_obj_align(s_row[i].dbm, LV_ALIGN_LEFT_MID, cw - 100, 0);
    }
    lv_label_set_text_fmt(l_nb_count, "%d LINKED", n);
    lv_obj_update_layout(l_nb_count);
    lv_obj_set_x(l_nb_count, W - 24 - lv_obj_get_width(l_nb_count));
    if (n)
        lv_obj_add_flag(l_nb_empty, LV_OBJ_FLAG_HIDDEN);
    else
        lv_obj_remove_flag(l_nb_empty, LV_OBJ_FLAG_HIDDEN);

    /* ---- フィールド図 ---- */
    for (int i = 0; i < MAP_IDS; i++) {
        bool heard = s->rx_anchor[i] && app->rx_rate_hz[i] > 0;
        uint32_t col = i == me ? C_ORANGE : heard ? quality_color(app->rx_rate_hz[i]) : C_TRACK;
        bool shown = i == me || s->rx_anchor[i] || i < 4;
        if (shown) {
            lv_obj_remove_flag(o_node[i], LV_OBJ_FLAG_HIDDEN);
            lv_obj_remove_flag(l_node_id[i], LV_OBJ_FLAG_HIDDEN);
        } else {
            lv_obj_add_flag(o_node[i], LV_OBJ_FLAG_HIDDEN);
            lv_obj_add_flag(l_node_id[i], LV_OBJ_FLAG_HIDDEN);
        }
        lv_obj_set_style_bg_color(o_node[i], lv_color_hex(col), 0);
        int sz = i == me ? 40 : 28;
        lv_point_precise_t c = fpt(k_anchor_pos[i][0], k_anchor_pos[i][1]);
        lv_obj_set_size(o_node[i], sz, sz);
        lv_obj_set_pos(o_node[i], (int)c.x - sz / 2, (int)c.y - sz / 2);
        if (i == me || heard)
            glow(o_node[i], col, i == me ? 40 : 20);
        else
            lv_obj_set_style_shadow_width(o_node[i], 0, 0);
        lv_obj_set_style_text_color(l_node_id[i], lv_color_hex(i == me ? C_ORANGE : heard ? C_TEXT : C_MUTED), 0);
        if (i == me)
            lv_label_set_text_fmt(l_node_id[i], "A%d  YOU", i);
        else if (s->master_id == i)
            lv_label_set_text_fmt(l_node_id[i], "A%d  MASTER", i);
        else
            lv_label_set_text_fmt(l_node_id[i], "A%d", i);
        /* 右端のノードはラベルを左に寄せる */
        lv_obj_update_layout(l_node_id[i]);
        int lw = lv_obj_get_width(l_node_id[i]);
        lv_obj_set_x(l_node_id[i], k_anchor_pos[i][0] > 11 ? (int)c.x + 14 - lw : (k_anchor_pos[i][0] > 1 ? (int)c.x - lw / 2 : (int)c.x - 14));
        /* 自分から受信中の相手への線 */
        bool link = me < MAP_IDS && i != me && heard && app->uwb_ok;
        if (link) {
            s_link_pts[i][0] = fpt(k_anchor_pos[me][0], k_anchor_pos[me][1]);
            s_link_pts[i][1] = c;
            lv_line_set_points(o_link[i], s_link_pts[i], 2);
            lv_line_set_points(o_link_glow[i], s_link_pts[i], 2);
            uint32_t lc = quality_color(app->rx_rate_hz[i]) == C_GREEN_L ? C_AMBER : C_RED_L;
            lv_obj_set_style_line_color(o_link[i], lv_color_hex(lc), 0);
            lv_obj_set_style_line_color(o_link_glow[i], lv_color_hex(lc), 0);
            lv_obj_remove_flag(o_link[i], LV_OBJ_FLAG_HIDDEN);
            lv_obj_remove_flag(o_link_glow[i], LV_OBJ_FLAG_HIDDEN);
        } else {
            lv_obj_add_flag(o_link[i], LV_OBJ_FLAG_HIDDEN);
            lv_obj_add_flag(o_link_glow[i], LV_OBJ_FLAG_HIDDEN);
        }
    }

    /* ---- フッタ ---- */
    lv_label_set_text_fmt(l_footer, "DEV 0x%08lX   /   CODE %u   /   ANT DELAY %u / %u   /   CFG %u",
                          (unsigned long)app->dev_id, app->settings.preamble_code, app->settings.rx_ant_delay,
                          app->settings.tx_ant_delay, app->settings.cfg_ver);
}
