/* Tab5 の画面（LVGL）: 状態表示と ID の変更 */
#pragma once
#include "app.h"

void anchor_ui_start(app_state_t *app);
void anchor_ui_update(const app_state_t *app);   /* 1秒ごとに呼ぶ */
