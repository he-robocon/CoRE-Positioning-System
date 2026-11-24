/* 画面の BSP 側（espressif/m5stack_tab5）。表示の中身は anchor_ui_view.c */
#include "anchor_ui.h"

#include "bsp/esp-bsp.h"

void anchor_ui_start(app_state_t *app)
{
    lv_display_t *disp = bsp_display_start();
    bsp_display_backlight_on();
    bsp_display_lock(0);
    anchor_ui_view_build(disp, app);
    bsp_display_unlock();
}

void anchor_ui_update(const app_state_t *app)
{
    if (!bsp_display_lock(100))
        return;
    anchor_ui_view_update(app);
    bsp_display_unlock();
}

void anchor_ui_show_settings(bool show)
{
    if (!bsp_display_lock(100))
        return;
    anchor_ui_view_show_settings(show);
    bsp_display_unlock();
}
