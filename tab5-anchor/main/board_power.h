/* Tab5 の電源の切り替え（M5-Bus の 5V） */
#pragma once
#include "esp_err.h"

/* M5-Bus 28番ピンなどの 5V（EXT_5V_BUS）を入れる。
 * EXT5V_EN は IO エキスパンダ PI4IOE5V6408-1（I2C 0x43）の P2（M5Stack 公式の Tab5 PinMap）。
 *
 * 画面なしのビルドでは board_power.c が I2C で直接レジスタを書く。
 * 画面ありのビルドでは BSP がこのエキスパンダを管理している（レジスタの値を覚えている）ので、
 * anchor_ui.c の同じ名前の関数が BSP の API で入れる（こちらの弱いシンボルを上書きする）。
 * 画面ありでは、BSP がエキスパンダをリセットした後（anchor_ui_start の後）に呼ぶこと。 */
esp_err_t board_ext5v_enable(void);

/* バッテリー（電源）の電圧: INA226（I2C 0x41、内部 I2C の G31/G32。M5Stack 公式の Tab5 PinMap）。
 * volt: バス電圧 [V]（1.25 mV/LSB）。shunt_uv: シャント電圧 [µV]（2.5 µV/LSB、符号つき）。
 * シャント抵抗の値は資料にないので、電流 [mA] には直さない。どの電源の電圧かも資料にないので、
 * 実機でバッテリーあり・なしを比べて確かめる（README）。
 *
 * 画面ありでは BSP が内部 I2C のバスを持っているので、anchor_ui.c の同じ名前の関数が BSP のバスで読む。
 * 画面なしでは board_power.c が自分でバスを作って読む */
typedef struct {
    float volt;
    float shunt_uv;
} board_battery_t;
esp_err_t board_battery_read(board_battery_t *b);

/* ↑の本体（バスを渡して読む）。BSP のバスでも自前のバスでも使える */
struct i2c_master_bus_t;
esp_err_t board_battery_read_on_bus(struct i2c_master_bus_t *bus, board_battery_t *b);

/* 共通の定義 */
#define BOARD_EXT5V_EXPANDER_ADDR 0x43 /* PI4IOE5V6408-1 */
#define BOARD_EXT5V_EXPANDER_PIN  2    /* E1.P2 = EXT5V_EN。High で有効（BSP の USB5V_EN と同じ扱い。実機で 5V を測って確認） */
