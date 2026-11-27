/* Tab5 の画面（LVGL 9）: 状態表示と設定 */
#pragma once
#include <stdbool.h>

#include "app.h"
#include "lvgl.h"

void anchor_ui_start(app_state_t *app);
void anchor_ui_update(const app_state_t *app);   /* 1秒ごとに呼ぶ */
void anchor_ui_show_settings(bool show);         /* 設定シートの表示（歯車ボタンからも開く） */

/* 画面を作る・更新する部分（BSP に依存しない。ホストPCでの描画確認にも使う）。
 * 呼ぶ側で LVGL のロックを取ること */
void anchor_ui_view_build(lv_display_t *disp, app_state_t *app);
void anchor_ui_view_update(const app_state_t *app);
void anchor_ui_view_show_settings(bool show);
/* ページの切り替え（0: MAIN、1: DETAILS = タイムスタンプの表と動作の情報、2: LOG = ログ、3: CAL = 校正）。フッタのボタンからも切り替わる */
void anchor_ui_view_show_page(int page);
