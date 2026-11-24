/* 画面の BSP 側（espressif/m5stack_tab5）。表示の中身は anchor_ui_view.c
 *
 * 画面は横長（1280×720）で設計している。Tab5 のパネルは縦長（720×1280）なので、
 * CONFIG_ANCHOR_UI_ROTATE が有効なら LVGL のソフトウェア回転で 90° 回す。
 * ※ 実機で未確認。向きが逆なら CONFIG_ANCHOR_UI_ROTATE_270 を使う。
 */
#include "anchor_ui.h"

#include "bsp/esp-bsp.h"
#include "sdkconfig.h"

void anchor_ui_start(app_state_t *app)
{
#if CONFIG_ANCHOR_UI_ROTATE
    bsp_display_cfg_t cfg = {
        .lvgl_port_cfg = ESP_LVGL_PORT_INIT_CONFIG(),
        .buffer_size = BSP_LCD_H_RES * 64,
        .double_buffer = false,
        .flags = {
            .buff_dma = true,
            .buff_spiram = false,
            .sw_rotate = true,
        },
    };
    lv_display_t *disp = bsp_display_start_with_config(&cfg);
#else
    lv_display_t *disp = bsp_display_start();
#endif
    bsp_display_backlight_on();
    bsp_display_lock(0);
#if CONFIG_ANCHOR_UI_ROTATE
#if CONFIG_ANCHOR_UI_ROTATE_270
    const lv_display_rotation_t rot = LV_DISPLAY_ROTATION_270;
#else
    const lv_display_rotation_t rot = LV_DISPLAY_ROTATION_90;
#endif
    if (lv_display_get_horizontal_resolution(disp) < lv_display_get_vertical_resolution(disp))
        lv_display_set_rotation(disp, rot);
#endif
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
