/* 画面の BSP 側（espressif/m5stack_tab5）。表示の中身は anchor_ui_view.c
 *
 * 画面は横長（1280×720）で設計している。Tab5 のパネルは縦長（720×1280）なので、
 * CONFIG_ANCHOR_UI_ROTATE が有効なら LVGL のソフトウェア回転で 90° 回す。
 * ※ 実機で未確認。向きが逆なら CONFIG_ANCHOR_UI_ROTATE_270 を使う。
 *
 * BSP 1.3.3（dependencies.lock で固定）のヘッダと照合済み:
 *  - bsp_display_cfg_t の項目（lvgl_port_cfg / buffer_size / double_buffer / flags.buff_dma・buff_spiram・sw_rotate）
 *  - sw_rotate は menuconfig の BSP_DISPLAY_LVGL_AVOID_TEAR が有効だと BSP が無視する（既定は無効）
 *  - lv_display_set_rotation() は BSP の bsp_display_rotate() と同じ（BSP の中で同じ関数を呼ぶ）
 *
 * 注意: bsp_display_start*() は画面の電源を入れるために 1つ目の IO エキスパンダ（PI4IOE5V6408）を
 * 初期化し、そのとき全ピンを入力・プルなしに戻す。M5-Bus の 5V（EXT5V_EN）の扱いは README の「未確認・注意」を参照。
 */
#include "anchor_ui.h"

#include "board_power.h"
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

/* M5-Bus の 5V を入れる（main/board_power.c の弱いシンボルを上書きする）。
 * BSP がエキスパンダのレジスタの値を覚えているので、直接 I2C で書かずに BSP の API を通す。
 * 手順は BSP が USB5V_EN を入れるとき（bsp_feature_enable の BSP_FEATURE_USB）と同じ */
esp_err_t board_ext5v_enable(void)
{
    esp_io_expander_handle_t io = bsp_io_expander_init();
    if (io == NULL)
        return ESP_FAIL;
    const uint32_t pin = 1u << BOARD_EXT5V_EXPANDER_PIN;
    esp_err_t e = esp_io_expander_set_dir(io, pin, IO_EXPANDER_OUTPUT);
    if (e == ESP_OK)
        e = esp_io_expander_set_level(io, pin, 1);
    if (e == ESP_OK)
        e = esp_io_expander_set_output_mode(io, pin, IO_EXPANDER_OUTPUT_MODE_PUSH_PULL);
    return e;
}

/* バッテリーの電圧（main/board_power.c の弱いシンボルを上書きする）。BSP が持つ内部 I2C のバスで読む */
esp_err_t board_battery_read(board_battery_t *b)
{
    return board_battery_read_on_bus(bsp_i2c_get_handle(), b);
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
