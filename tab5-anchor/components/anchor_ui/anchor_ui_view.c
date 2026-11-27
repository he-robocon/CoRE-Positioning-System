/* Tab5 Anchor の画面（LVGL 9、横長 1280×720）。BSP に依存しないので、ホストPCでも描画できる。
 *
 * デザインは CoRE の大会ツール（Auto Referee・審判パネル・フィールドビュー）に合わせた:
 * 濃紺の背景、角丸のカード、状態色で塗ったバナーとチップ、光るフィールド図。
 *
 *  ┌ ▌UWB ANCHOR  NODE A2 ··· ▮ 72% / 7.84 V  [SLAVE] [SYNC OK] [UWB ONLINE] ┐
 *  ├──────────────────────── 状態色のライン ──────────────────────┤
 *  │ ┌ FIELD ───────────────┐ ┌ SYNCED TO A0 ──────────────────┐ │
 *  │ │   A3 ●────────● A2   │ │ [TX RATE 20] [LATE TX 0] [RX ERRORS 3] │
 *  │ │    │  ⟋(⑥)   │     │ │ NEIGHBORS                3 LINKED │
 *  │ │   A0 ●────────◎ A1   │ │ (A0) ANCHOR 0 [MASTER] [20 Hz] [▂▄▆█]│
 *  │ └──────────────────────┘ └──────────────────────────────────┘ │
 *  └ UP 00:12:34  FW f4b6314 ...  [MAIN] [DETAILS] [LOG] [⚙ SETTINGS] ┘
 *
 * フッタのボタンで 3 つのページを切り替える:
 *   MAIN     上の図（状態を一目で見る）
 *   DETAILS  近隣の Anchor ごとの受信レート・シーケンス・受信タイムスタンプ・経過・電波の表と、
 *            このノードの動作の情報（稼働時間、チップ時刻、送信タイムスタンプ、カウンタ、メモリ）
 *   LOG      ファームのログ（各行に起動からのミリ秒つき）。1秒ごとに更新
 *   CAL      Anchor 同士の距離（DS-TWR）と、アンテナ遅延・距離の目盛りの校正。A0 を 0 m として 1 m ごとに
 *            一直線に並べると、各 Anchor の遅延が求まり、APPLY でこのノードの設定に足して再起動する
 *
 * 表示は英語。フォントは Montserrat（SIL OFL）の太さ違いを LVGL 形式にしたもの（fonts/）。
 * ASCII 以外の文字を使ったら fonts/gen_fonts.py を実行し直すこと。
 */
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "anchor_ui.h"
#include "battery.h"
#include "logbuf.h"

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
static lv_obj_t *l_node, *o_chip[3], *l_chip[3], *o_line, *l_bat, *l_bat_v;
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
/* ページ（0: MAIN は本体の画面そのもの、1: DETAILS、2: LOG） */
static int s_page;
static lv_obj_t *o_page[4], *o_nav[4];
static char s_cal_msg[64];   /* CAL ページの、操作の結果の一言（APPLY できなかった理由など） */
/* DETAILS: 近隣の表（行 = Anchor ID、列は下の k_col）と、このノードの情報 */
#define TBL_COLS 9
#define KV_ROWS  17
static lv_obj_t *o_trow[ANCHOR_MAX_IDS], *c_cell[ANCHOR_MAX_IDS][TBL_COLS], *l_kv[KV_ROWS];
static const int k_col_x[TBL_COLS] = { 20, 80, 190, 270, 322, 482, 600, 684, 766 };
/* TIMESTAMP の列: 他の Anchor の行は最後に受信した時刻、自分の行は最後に送信した時刻 */
static const char *k_col_name[TBL_COLS] = { "NODE", "ROLE", "RATE", "SEQ", "TIMESTAMP", "SECONDS", "AGE", "FP dBm",
                                            "RX dBm" };
/* LOG */
#define LOG_ROWS 22
static lv_obj_t *l_log[LOG_ROWS], *l_log_count;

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

static lv_obj_t *button_ud(lv_obj_t *p, int x, int y, int w, int h, uint32_t bg, uint32_t border, const char *s,
                           lv_event_cb_t cb, void *ud)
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
    lv_obj_add_event_cb(b, cb, LV_EVENT_CLICKED, ud);
    lv_obj_t *l = lv_label_create(b);
    lv_obj_set_style_text_font(l, &ui_24b, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(C_TEXT), 0);
    lv_obj_set_style_text_letter_space(l, 1, 0);
    lv_label_set_text(l, s);
    lv_obj_center(l);
    return b;
}

static lv_obj_t *button(lv_obj_t *p, int x, int y, int w, int h, uint32_t bg, uint32_t border, const char *s,
                        lv_event_cb_t cb)
{
    return button_ud(p, x, y, w, h, bg, border, s, cb, NULL);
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

/* ---- ページ（DETAILS・LOG）とページ切り替え ---- */
static uint32_t quality_color(float hz);

static void show_page(int p)
{
    s_page = p;
    for (int i = 1; i < 4; i++) {
        if (i == p)
            lv_obj_remove_flag(o_page[i], LV_OBJ_FLAG_HIDDEN);
        else
            lv_obj_add_flag(o_page[i], LV_OBJ_FLAG_HIDDEN);
    }
    for (int i = 0; i < 4; i++) {
        lv_obj_set_style_bg_color(o_nav[i], lv_color_hex(i == p ? C_ORANGE : C_CARD), 0);
        lv_obj_set_style_text_color(lv_obj_get_child(o_nav[i], 0), lv_color_hex(i == p ? C_INK : C_TEXT), 0);
    }
    anchor_ui_view_update(s_app);
}
void anchor_ui_view_show_page(int page) { show_page(page < 0 || page > 3 ? 0 : page); }
static void on_nav(lv_event_t *e) { show_page((int)(intptr_t)lv_event_get_user_data(e)); }

/* 40bit のチップ時刻 [tick] → 秒（一周 ≒ 17.2 秒の中での時刻） */
static double ts_sec(uint64_t ts) { return (double)ts / DW3K_TICK_HZ; }
/* 古い順に見て、経過 [ms]。負（時計の読み出しのずれ）は 0 にする */
static double age_ms(uint64_t now, uint64_t ts)
{
    double a = (double)anchor_ts_diff(now, ts) / DW3K_TICK_HZ * 1e3;
    return a < 0 ? 0 : a;
}

static void cell_set(lv_obj_t *l, uint32_t col, const char *s)
{
    lv_label_set_text(l, s);
    lv_obj_set_style_text_color(l, lv_color_hex(col), 0);
}

static void build_details(lv_obj_t *scr)
{
    lv_obj_t *pg = box(scr, 0, 96, W, 568, C_BG, 0);
    o_page[1] = pg;
    /* 左: 近隣の表 */
    const int tw = 868;
    lv_obj_t *t = box(pg, 24, 8, tw, 552, C_PANEL, 14);
    outline(t, C_BORDER, 1);
    caps_style(text(t, &ui_24b, C_TEXT, 24, 14, "TIMESTAMPS"), 2);
    caps_style(text(t, &ui_16, C_ORANGE, 252, 21, "CHIP TIME, 40 BIT TICKS  (1 TICK = 15.65 PS, WRAPS EVERY 17.2 S)"), 1);
    for (int c = 0; c < TBL_COLS; c++)
        caps_style(text(t, &ui_16, C_MUTED, k_col_x[c], 52, k_col_name[c]), 1);
    for (int i = 0; i < ANCHOR_MAX_IDS; i++) {
        const int y = 78 + i * 37;
        o_trow[i] = box(t, 8, y, tw - 16, 33, C_CARD, 8);
        for (int c = 0; c < TBL_COLS; c++) {
            c_cell[i][c] = text(t, &ui_16, C_TEXT, k_col_x[c], y + 7, "");
            lv_obj_set_width(c_cell[i][c], (c + 1 < TBL_COLS ? k_col_x[c + 1] : tw - 8) - k_col_x[c] - 4);
            lv_label_set_long_mode(c_cell[i][c], LV_LABEL_LONG_CLIP);
        }
    }
    text(t, &ui_16, C_DIM, 24, 526, "YOU ROW = LAST TX.  OTHER ROWS = LAST RX.  AGE = CHIP TIME - TIMESTAMP.  FP = FIRST PATH");
    /* 右: このノードの情報 */
    const int rx = 24 + tw + 16, rw = W - 24 - rx;
    lv_obj_t *r = box(pg, rx, 8, rw, 552, C_PANEL, 14);
    outline(r, C_BORDER, 1);
    caps_style(text(r, &ui_24b, C_TEXT, 24, 14, "THIS NODE"), 2);
    static const char *kv_name[KV_ROWS] = { "UPTIME", "BATTERY", "BAT SHUNT", "RESET REASON", "CODE / CFG VER", "ANT DELAY RX/TX",
                                            "CHIP TIME", "LAST TX TS", "TX TS ERROR", "TX OK / LATE", "TX SKIP / LOST",
                                            "RX OK/ERR/OTHER", "MASTER CHANGES", "UWB RE-INIT", "POLL MAX",
                                            "HEAP (MIN)", "PSRAM FREE" };
    for (int k = 0; k < KV_ROWS; k++) {
        const int y = 54 + k * 28;
        caps_style(text(r, &ui_16, C_MUTED, 16, y + 2, kv_name[k]), 1);
        l_kv[k] = text(r, &ui_16, C_TEXT, 190, y + 1, "");
        lv_obj_set_width(l_kv[k], rw - 190 - 16);
        lv_obj_set_style_text_align(l_kv[k], LV_TEXT_ALIGN_RIGHT, 0);
        lv_label_set_long_mode(l_kv[k], LV_LABEL_LONG_CLIP);
    }
    lv_obj_add_flag(pg, LV_OBJ_FLAG_HIDDEN);
}

static void update_details(const app_state_t *app)
{
    const anchor_stats_t *s = &app->stats;
    const int me = app->settings.anchor_id;
    char t[64];
    for (int i = 0; i < ANCHOR_MAX_IDS; i++) {
        const bool heard = i != me && s->rx_anchor[i] > 0;
        const bool self = i == me;
        const bool have_tx = self && s->tx_ts != 0;
        lv_obj_set_style_bg_color(o_trow[i], lv_color_hex(self ? 0x2A2008 : C_CARD), 0);
        snprintf(t, sizeof t, "A%d", i);
        cell_set(c_cell[i][0], self ? C_ORANGE : heard ? C_TEXT : C_DIM, t);
        cell_set(c_cell[i][1], C_ORANGE, self ? (s->is_master ? "YOU MASTER" : "YOU") : (s->master_id == i && heard ? "MASTER" : ""));
        if (self || heard) {
            const float hz = self ? app->tx_rate_hz : app->rx_rate_hz[i];
            const uint64_t ts = self ? s->tx_ts : s->rx_ts[i];
            const bool have = self ? have_tx : true;
            snprintf(t, sizeof t, "%.1f Hz", hz);
            cell_set(c_cell[i][2], self && !app->uwb_ok ? C_DIM : quality_color(hz), t);
            snprintf(t, sizeof t, "%u", self ? s->seq : s->rx_seq[i]);
            cell_set(c_cell[i][3], C_TEXT, t);
            if (have) {
                snprintf(t, sizeof t, "0x%010llX", (unsigned long long)ts);
                cell_set(c_cell[i][4], C_TEXT, t);
                snprintf(t, sizeof t, "%.6f s", ts_sec(ts));
                cell_set(c_cell[i][5], C_MUTED, t);
                const double a = age_ms(s->now_ts, ts);
                if (a >= 10000)
                    snprintf(t, sizeof t, ">10 s");
                else
                    snprintf(t, sizeof t, "%.1f ms", a);
                cell_set(c_cell[i][6], a > 100 ? C_AMBER : C_TEXT, t);
            } else {
                for (int c = 4; c <= 6; c++)
                    cell_set(c_cell[i][c], C_DIM, "-");
            }
            if (self) {
                cell_set(c_cell[i][7], C_DIM, "-");
                cell_set(c_cell[i][8], C_DIM, "-");
            } else {
                snprintf(t, sizeof t, "%.1f", s->fp_pwr[i]);
                cell_set(c_cell[i][7], C_TEXT, t);
                snprintf(t, sizeof t, "%.1f", s->rx_pwr[i]);
                cell_set(c_cell[i][8], C_TEXT, t);
            }
        } else {
            for (int c = 2; c < TBL_COLS; c++)
                cell_set(c_cell[i][c], C_DIM, "-");
        }
    }

    /* このノードの情報 */
    const unsigned long up = app->uptime_ms / 1000;
    int k = 0;
    snprintf(t, sizeof t, "%02lu:%02lu:%02lu", up / 3600, up / 60 % 60, up % 60);
    lv_label_set_text(l_kv[k++], t);
    if (app->batt_ok) {
        snprintf(t, sizeof t, "%.2f V (~%d%%)", app->batt_v, app->batt_pct);
        lv_label_set_text(l_kv[k], t);
        lv_obj_set_style_text_color(l_kv[k++], lv_color_hex(app->batt_v < BATTERY_V_CRIT ? C_RED_L : app->batt_v < BATTERY_V_LOW ? C_AMBER : C_TEXT), 0);
        snprintf(t, sizeof t, "%+.1f uV", app->batt_shunt_uv);
        lv_label_set_text(l_kv[k++], t);
    } else {
        lv_label_set_text(l_kv[k++], "n/a");
        lv_label_set_text(l_kv[k++], "n/a");
    }
    lv_label_set_text(l_kv[k++], app->reset_reason);
    lv_label_set_text_fmt(l_kv[k++], "%u / %u", app->settings.preamble_code, app->settings.cfg_ver);
    lv_label_set_text_fmt(l_kv[k++], "%u / %u", app->settings.rx_ant_delay, app->settings.tx_ant_delay);
    snprintf(t, sizeof t, "%.6f s", ts_sec(s->now_ts));
    lv_label_set_text(l_kv[k++], t);
    snprintf(t, sizeof t, "0x%010llX", (unsigned long long)s->tx_ts);
    lv_label_set_text(l_kv[k++], t);
    lv_label_set_text_fmt(l_kv[k], "%ld tick", (long)s->tx_ts_err);
    lv_obj_set_style_text_color(l_kv[k++], lv_color_hex(s->tx_ts_err ? C_AMBER : C_TEXT), 0);
    lv_label_set_text_fmt(l_kv[k], "%lu / %lu", (unsigned long)s->tx_ok, (unsigned long)s->tx_late);
    lv_obj_set_style_text_color(l_kv[k++], lv_color_hex(s->tx_late ? C_AMBER : C_TEXT), 0);
    lv_label_set_text_fmt(l_kv[k], "%lu / %lu", (unsigned long)s->tx_skipped, (unsigned long)s->tx_nodone);
    lv_obj_set_style_text_color(l_kv[k++], lv_color_hex(s->tx_skipped + s->tx_nodone ? C_AMBER : C_TEXT), 0);
    lv_label_set_text_fmt(l_kv[k], "%lu / %lu / %lu", (unsigned long)s->rx_ok, (unsigned long)s->rx_err,
                          (unsigned long)s->rx_other);
    lv_obj_set_style_text_color(l_kv[k++], lv_color_hex(s->rx_err ? C_AMBER : C_TEXT), 0);
    lv_label_set_text_fmt(l_kv[k++], "%lu", (unsigned long)s->master_changes);
    lv_label_set_text_fmt(l_kv[k], "%lu", (unsigned long)app->reinit_count);
    lv_obj_set_style_text_color(l_kv[k++], lv_color_hex(app->reinit_count ? C_AMBER : C_TEXT), 0);
    lv_label_set_text_fmt(l_kv[k], "%lu us", (unsigned long)app->poll_max_us);
    lv_obj_set_style_text_color(l_kv[k++], lv_color_hex(app->poll_max_us > 3000 ? C_AMBER : C_TEXT), 0);
    lv_label_set_text_fmt(l_kv[k++], "%luk (min %luk)", (unsigned long)app->heap_free_kb, (unsigned long)app->heap_min_kb);
    lv_label_set_text_fmt(l_kv[k++], "%luk", (unsigned long)app->psram_free_kb);
}

/* ---- CAL ページ: Anchor 同士の距離と、アンテナ遅延の校正 ---- */
#define CAL_COLS 8
static const int k_cal_x[CAL_COLS] = { 20, 92, 190, 332, 442, 532, 634, 700 };
static const char *k_cal_name[CAL_COLS] = { "PAIR", "TRUE M", "MEASURED M", "ERROR MM", "SD MM", "DRIFT MM", "N", "FIT MM" };
static lv_obj_t *o_crow[CAL_PAIRS], *c_ccell[CAL_PAIRS][CAL_COLS];
static lv_obj_t *l_cal_sub, *l_cal_status, *l_cal_kn[CAL_IDS + 3], *l_cal_kv[CAL_IDS + 3], *o_cal_apply, *o_cal_reset, *l_cal_msg;

static void on_cal_reset(lv_event_t *e)
{
    app_cal_reset();
    snprintf(s_cal_msg, sizeof s_cal_msg, "COLLECTING AGAIN");
}
static void on_cal_apply(lv_event_t *e)
{
    /* app_cal_apply() は、適用できれば再起動する。できなければ理由を返す */
    snprintf(s_cal_msg, sizeof s_cal_msg, "%s", app_cal_apply());
    anchor_ui_view_update(s_app);
}

static void build_cal(lv_obj_t *scr)
{
    lv_obj_t *pg = box(scr, 0, 96, W, 568, C_BG, 0);
    o_page[3] = pg;
    const int tw = 868;
    lv_obj_t *t = box(pg, 24, 8, tw, 552, C_PANEL, 14);
    outline(t, C_BORDER, 1);
    caps_style(text(t, &ui_24b, C_TEXT, 24, 14, "CALIBRATION"), 2);
    l_cal_sub = text(t, &ui_16, C_ORANGE, 24, 46, "");
    for (int c = 0; c < CAL_COLS; c++)
        caps_style(text(t, &ui_16, C_MUTED, k_cal_x[c], 74, k_cal_name[c]), 1);
    for (int p = 0; p < CAL_PAIRS; p++) {
        const int y = 98 + p * 30;
        o_crow[p] = box(t, 8, y, tw - 16, 27, C_CARD, 8);
        for (int c = 0; c < CAL_COLS; c++) {
            c_ccell[p][c] = text(t, &ui_16, C_TEXT, k_cal_x[c], y + 4, "");
            lv_obj_set_width(c_ccell[p][c], (c + 1 < CAL_COLS ? k_cal_x[c + 1] : tw - 8) - k_cal_x[c] - 4);
            lv_label_set_long_mode(c_ccell[p][c], LV_LABEL_LONG_CLIP);
        }
    }
    const int rx = 24 + tw + 16, rw = W - 24 - rx;
    lv_obj_t *r = box(pg, rx, 8, rw, 552, C_PANEL, 14);
    outline(r, C_BORDER, 1);
    caps_style(text(r, &ui_24b, C_TEXT, 24, 14, "RESULT"), 2);
    l_cal_status = text(r, &ui_20, C_TEXT, 16, 54, "");
    lv_obj_set_width(l_cal_status, rw - 32);
    lv_label_set_long_mode(l_cal_status, LV_LABEL_LONG_WRAP);
    for (int k = 0; k < CAL_IDS + 3; k++) {
        const int y = 124 + k * 30;
        l_cal_kn[k] = caps_style(text(r, &ui_16, C_MUTED, 16, y + 2, ""), 1);
        l_cal_kv[k] = text(r, &ui_16, C_TEXT, 120, y + 1, "");
        lv_obj_set_width(l_cal_kv[k], rw - 120 - 16);
        lv_obj_set_style_text_align(l_cal_kv[k], LV_TEXT_ALIGN_RIGHT, 0);
        lv_label_set_long_mode(l_cal_kv[k], LV_LABEL_LONG_CLIP);
    }
    l_cal_msg = text(r, &ui_16, C_AMBER, 16, 398, "");
    lv_obj_set_width(l_cal_msg, rw - 32);
    lv_label_set_long_mode(l_cal_msg, LV_LABEL_LONG_WRAP);
    lv_obj_t *n = text(r, &ui_16, C_DIM, 16, 428, "APPLY: ADD THIS NODE'S DELTA TO ITS TX/RX DELAY, THEN REBOOT");
    lv_obj_set_width(n, rw - 32);
    lv_label_set_long_mode(n, LV_LABEL_LONG_WRAP);
    o_cal_reset = button(r, 16, 488, 130, 48, C_CARD, C_BORDER, "RESET", on_cal_reset);
    o_cal_apply = button(r, 162, 488, rw - 162 - 16, 48, C_ORANGE, 0, "APPLY", on_cal_apply);
    lv_obj_add_flag(pg, LV_OBJ_FLAG_HIDDEN);
}

static uint32_t cal_err_color(float mm)
{
    mm = fabsf(mm);
    return mm < CAL_ERR_GREEN_M * 1000 ? C_GREEN_L : mm < CAL_ERR_AMBER_M * 1000 ? C_AMBER : C_RED_L;
}

static void update_cal(const app_state_t *app)
{
    const float sp = app->cal_spacing_m;
    const cal_solution_t *sol = &app->cal_sol;
    char t[96];
    snprintf(t, sizeof t, "ANTENNA CENTERS IN A LINE, %.3f M APART: A0 AT 0, A1 AT %.3f, A2 AT %.3f, A3 AT %.3f M", sp, sp,
             2 * sp, 3 * sp);
    lv_label_set_text(l_cal_sub, t);
    int vis = 0;   /* 距離のある組み合わせだけを、上から詰めて並べる */
    for (int p = 0; p < CAL_PAIRS; p++) {
        const cal_pair_stat_t *st = &app->cal_pair[p];
        int i, j;
        anchor_cal_pair_ids(p, &i, &j);
        if (st->n == 0) {
            lv_obj_add_flag(o_crow[p], LV_OBJ_FLAG_HIDDEN);
            for (int c = 0; c < CAL_COLS; c++)
                lv_label_set_text(c_ccell[p][c], "");
            continue;
        }
        lv_obj_remove_flag(o_crow[p], LV_OBJ_FLAG_HIDDEN);
        const int y = 98 + vis++ * 30;
        lv_obj_set_y(o_crow[p], y);
        for (int c = 0; c < CAL_COLS; c++)
            lv_obj_set_y(c_ccell[p][c], y + 4);
        const float tru = (float)(j - i) * sp, err = (st->median_m - tru) * 1000.0f;
        snprintf(t, sizeof t, "A%d - A%d", i, j);
        cell_set(c_ccell[p][0], C_TEXT, t);
        snprintf(t, sizeof t, "%.3f", tru);
        cell_set(c_ccell[p][1], C_MUTED, t);
        snprintf(t, sizeof t, "%.4f", st->median_m);
        cell_set(c_ccell[p][2], C_TEXT, t);
        snprintf(t, sizeof t, "%+.1f", err);
        cell_set(c_ccell[p][3], cal_err_color(err), t);
        snprintf(t, sizeof t, "%.1f", st->sd_m * 1000);
        cell_set(c_ccell[p][4], st->sd_m * 1000 > 5 ? C_AMBER : C_TEXT, t);
        snprintf(t, sizeof t, "%.1f", st->drift_m * 1000);
        cell_set(c_ccell[p][5], st->drift_m > CAL_MAX_DRIFT_M ? C_RED_L : st->drift_m * 1000 > 5 ? C_AMBER : C_TEXT, t);
        snprintf(t, sizeof t, "%d", st->n);
        cell_set(c_ccell[p][6], st->n < CAL_MIN_SAMPLES ? C_AMBER : C_TEXT, t);
        if (sol->used_mask & (1u << p)) {
            snprintf(t, sizeof t, "%+.1f", sol->resid_m[p] * 1000);
            cell_set(c_ccell[p][7], fabsf(sol->resid_m[p]) > CAL_MAX_RESID_M ? C_RED_L : C_TEXT, t);
        } else {
            cell_set(c_ccell[p][7], C_DIM, "-");
        }
    }

    /* 結果 */
    const char *msg;
    uint32_t col = C_AMBER;
    const bool ready = app->cal_check == CAL_CHECK_OK;
    switch (sol->status) {
    case CAL_NO_DATA: msg = "NO DISTANCES YET. POWER ON ANOTHER ANCHOR."; col = C_MUTED; break;
    case CAL_COLLECTING: msg = "COLLECTING DISTANCES..."; break;
    case CAL_NOT_SEPARABLE: msg = "PUT AT LEAST 3 ANCHORS IN THE LINE (A0, A1, A2) TO SEPARATE THE DELAYS"; break;
    default:
        if (ready) { msg = "READY: THE FIT IS GOOD AND THE DISTANCES ARE STABLE"; col = C_GREEN_L; }
        else if (app->cal_check == CAL_CHECK_RESIDUAL) { msg = "BAD FIT: CHECK THE POSITIONS, A LINK IS OFF"; col = C_RED_L; }
        else if (app->cal_check == CAL_CHECK_NO_REDUNDANCY) { msg = "NEED 4 ANCHORS: WITH 3 THE FIT CANNOT BE CHECKED"; col = C_AMBER; }
        else { msg = "UNSTABLE: A DISTANCE MOVES OVER TIME"; col = C_RED_L; }
    }
    lv_label_set_text(l_cal_status, msg);
    lv_obj_set_style_text_color(l_cal_status, lv_color_hex(col), 0);

    int k = 0;
    const int me = app->settings.anchor_id;
    for (int a = 0; a < CAL_IDS; a++) {
        if (!(sol->present & (1u << a)) || sol->status != CAL_OK) {
            lv_label_set_text(l_cal_kn[k], "");
            lv_label_set_text(l_cal_kv[k], "");
            k++;
            continue;
        }
        const int tk = (int)lroundf(anchor_cal_delta_to_ticks(sol->delta_m[a]));
        snprintf(t, sizeof t, "A%d%s", a, a == me ? " YOU" : "");
        lv_label_set_text(l_cal_kn[k], t);
        lv_obj_set_style_text_color(l_cal_kn[k], lv_color_hex(a == me ? C_ORANGE : C_MUTED), 0);
        snprintf(t, sizeof t, "%+.1f mm  %+d tick", sol->delta_m[a] * 1000, tk);
        lv_label_set_text(l_cal_kv[k], t);
        lv_obj_set_style_text_color(l_cal_kv[k], lv_color_hex(a == me ? C_ORANGE : C_TEXT), 0);
        k++;
    }
    /* 目盛りのずれ、当てはめの残り、集めた数 */
    lv_label_set_text(l_cal_kn[k], "SCALE ERROR");
    if (sol->status == CAL_OK && sol->scale_valid) {
        snprintf(t, sizeof t, "%+.3f %%", sol->scale * 100);
        lv_label_set_text(l_cal_kv[k], t);
    } else {
        lv_label_set_text(l_cal_kv[k], sol->status == CAL_OK ? "needs 4 anchors" : "-");
    }
    lv_obj_set_style_text_color(l_cal_kv[k], lv_color_hex(C_TEXT), 0);
    k++;
    lv_label_set_text(l_cal_kn[k], "MAX FIT RESIDUAL");
    if (sol->status == CAL_OK) {
        snprintf(t, sizeof t, "%.1f mm", sol->max_resid_m * 1000);
        lv_label_set_text(l_cal_kv[k], t);
        lv_obj_set_style_text_color(l_cal_kv[k], lv_color_hex(sol->max_resid_m > CAL_MAX_RESID_M ? C_RED_L : C_TEXT), 0);
    } else {
        lv_label_set_text(l_cal_kv[k], "-");
    }
    k++;
    int nmin = 0;
    for (int p = 0; p < CAL_PAIRS; p++)
        if (app->cal_pair[p].n > 0 && (nmin == 0 || app->cal_pair[p].n < nmin))
            nmin = app->cal_pair[p].n;
    lv_label_set_text(l_cal_kn[k], "FEWEST SAMPLES");
    snprintf(t, sizeof t, "%d / %d", nmin, CAL_MIN_SAMPLES);
    lv_label_set_text(l_cal_kv[k], t);
    lv_obj_set_style_text_color(l_cal_kv[k], lv_color_hex(nmin >= CAL_MIN_SAMPLES ? C_TEXT : C_AMBER), 0);

    lv_label_set_text(l_cal_msg, s_cal_msg);
    /* APPLY は、解が使える状態のときだけ押せる */
    lv_obj_set_style_bg_color(o_cal_apply, lv_color_hex(ready ? C_ORANGE : C_CARD), 0);
    lv_obj_set_style_text_color(lv_obj_get_child(o_cal_apply, 0), lv_color_hex(ready ? C_INK : C_DIM), 0);
    outline(o_cal_apply, ready ? C_ORANGE : C_BORDER, ready ? 0 : 1);
    if (ready)
        lv_obj_add_flag(o_cal_apply, LV_OBJ_FLAG_CLICKABLE);
    else
        lv_obj_remove_flag(o_cal_apply, LV_OBJ_FLAG_CLICKABLE);
}

static void build_log(lv_obj_t *scr)
{
    lv_obj_t *pg = box(scr, 0, 96, W, 568, C_BG, 0);
    o_page[2] = pg;
    lv_obj_t *c = box(pg, 24, 8, W - 48, 552, C_PANEL, 14);
    outline(c, C_BORDER, 1);
    caps_style(text(c, &ui_24b, C_TEXT, 24, 14, "LOG"), 2);
    caps_style(text(c, &ui_16, C_ORANGE, 100, 21, "LEVEL (MS SINCE BOOT) TAG: MESSAGE   NEWEST AT THE BOTTOM"), 1);
    l_log_count = text(c, &ui_16, C_MUTED, 0, 21, "");
    for (int i = 0; i < LOG_ROWS; i++) {
        l_log[i] = text(c, &ui_16, C_TEXT, 24, 52 + i * 22, "");
        lv_obj_set_width(l_log[i], W - 48 - 48);
        lv_label_set_long_mode(l_log[i], LV_LABEL_LONG_CLIP);
    }
    lv_obj_add_flag(pg, LV_OBJ_FLAG_HIDDEN);
}

static void update_log(void)
{
    for (int i = 0; i < LOG_ROWS; i++) {
        log_line_t ln;
        const int back = LOG_ROWS - 1 - i;        /* 下が最新 */
        if (!logbuf_get((uint32_t)back, &ln)) {
            lv_label_set_text(l_log[i], "");
            continue;
        }
        uint32_t col = ln.level == 'E' ? C_RED_L : ln.level == 'W' ? C_AMBER : ln.level == 'I' ? C_TEXT : C_MUTED;
        lv_label_set_text(l_log[i], ln.text);
        lv_obj_set_style_text_color(l_log[i], lv_color_hex(col), 0);
    }
    lv_label_set_text_fmt(l_log_count, "%lu LINES", (unsigned long)logbuf_total());
    lv_obj_update_layout(l_log_count);
    lv_obj_set_x(l_log_count, W - 48 - 24 - lv_obj_get_width(l_log_count));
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
    /* バッテリー（チップの左に、アイコンと残量の目安、その下に電圧。位置は update で決める） */
    l_bat = caps_style(text(scr, &ui_24b, C_TEXT, 0, 12, ""), 1);
    l_bat_v = text(scr, &ui_16, C_MUTED, 0, 48, "");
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

    /* 追加のページ（本体の画面の上に重ねる。フッタのボタンはその上に出す） */
    build_details(scr);
    build_log(scr);
    build_cal(scr);

    /* フッタ: 稼働時間とバージョン、ページ切り替えのボタン、設定 */
    l_footer = text(scr, &ui_16, C_MUTED, 24, 684, "");
    lv_obj_set_width(l_footer, 496);
    lv_label_set_long_mode(l_footer, LV_LABEL_LONG_CLIP);
    static const char *nav_name[4] = { "MAIN", "DETAILS", "LOG", "CAL" };
    static const int nav_w[4] = { 110, 150, 100, 100 };
    int nx = 528;
    for (int i = 0; i < 4; i++) {
        o_nav[i] = button_ud(scr, nx, 670, nav_w[i], 44, C_CARD, C_BORDER, nav_name[i], on_nav, (void *)(intptr_t)i);
        nx += nav_w[i] + 12;
    }
    button(scr, W - 24 - 220, 670, 220, 44, C_CARD, C_BORDER, LV_SYMBOL_SETTINGS "  SETTINGS", on_open);
    show_page(0);

    build_modal();
    anchor_ui_view_update(app);
}

static void chip(int i, const char *s, uint32_t bg, uint32_t border, uint32_t fg)
{
    lv_label_set_text(l_chip[i], s);
    lv_obj_set_style_text_color(l_chip[i], lv_color_hex(fg), 0);
    lv_obj_set_style_bg_color(o_chip[i], lv_color_hex(bg), 0);
    outline(o_chip[i], border, border == bg ? 0 : 2);
    int w = lv_text_get_width(s, strlen(s), &ui_24b, 1) + 44;
    s_chip_w[i] = w < 124 ? 124 : w;   /* 細めにして、左のバッテリー表示の場所を空ける */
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

/* バッテリーの表示。残りが少ないと黄色（BATTERY_V_LOW 未満）・赤（BATTERY_V_CRIT 未満） */
static void update_battery(const app_state_t *app)
{
    char t[24];
    if (app->batt_ok) {
        const int p = app->batt_pct;
        const char *sym = p >= 88 ? LV_SYMBOL_BATTERY_FULL : p >= 63 ? LV_SYMBOL_BATTERY_3 : p >= 38 ? LV_SYMBOL_BATTERY_2
                          : p >= 13 ? LV_SYMBOL_BATTERY_1 : LV_SYMBOL_BATTERY_EMPTY;
        const uint32_t col = app->batt_v < BATTERY_V_CRIT ? C_RED_L : app->batt_v < BATTERY_V_LOW ? C_AMBER : C_TEXT;
        lv_label_set_text_fmt(l_bat, "%s %d%%", sym, p);
        lv_obj_set_style_text_color(l_bat, lv_color_hex(col), 0);
        snprintf(t, sizeof t, "%.2f V", app->batt_v);
        lv_label_set_text(l_bat_v, t);
    } else {
        lv_label_set_text(l_bat, "BAT --");
        lv_obj_set_style_text_color(l_bat, lv_color_hex(C_DIM), 0);
        lv_label_set_text(l_bat_v, "");
    }
    lv_obj_update_layout(l_bat);
    lv_obj_update_layout(l_bat_v);
    int w = lv_obj_get_width(l_bat);
    if (lv_obj_get_width(l_bat_v) > w)
        w = lv_obj_get_width(l_bat_v);
    const int x = lv_obj_get_x(o_chip[0]) - 24 - w;
    lv_obj_set_x(l_bat, x);
    lv_obj_set_x(l_bat_v, x + 2);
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
    update_battery(app);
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
    const unsigned long up = app->uptime_ms / 1000;
    lv_label_set_text_fmt(l_footer, "UP %02lu:%02lu:%02lu  /  FW %s  /  DEV 0x%08lX", up / 3600, up / 60 % 60, up % 60,
                          app->fw_ver, (unsigned long)app->dev_id);

    /* ---- 表示中のページだけ更新する ---- */
    if (s_page == 1)
        update_details(app);
    else if (s_page == 2)
        update_log();
    else if (s_page == 3)
        update_cal(app);
}
