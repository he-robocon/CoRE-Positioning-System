/* Tab5 の電源まわり: M5-Bus の 5V と、バッテリーの電圧
 *
 * M5-Bus の 5V を入れる（画面なしのビルド用。I2C で IO エキスパンダのレジスタを直接書く）
 *
 * PI4IOE5V6408 のレジスタ（espressif/esp_io_expander_pi4ioe5v6408 のドライバと同じ番号）:
 *   0x03 入出力の向き（1 = 出力）
 *   0x05 出力の値（1 = High）
 *   0x07 出力を切り離す（1 = ハイインピーダンス、0 = プッシュプルで出力）
 * ほかのピン（画面・タッチ・スピーカーなど）を変えないよう、読んでから自分のビットだけ変える。
 * 一瞬 Low が出ないよう、出力の値 → 切り離しの解除 → 向き の順に書く。
 */
#include "board_power.h"

#include "driver/i2c_master.h"
#include "esp_check.h"
#include "esp_log.h"

#define I2C_SDA     31  /* Tab5 の内部 I2C（BSP の BSP_I2C_SDA / SCL、公式 PinMap の G31 / G32） */
#define I2C_SCL     32
#define I2C_HZ      400000
#define I2C_TIMEOUT 50  /* ms */

#define REG_IO_DIR  0x03
#define REG_OUT_SET 0x05
#define REG_OUT_HIZ 0x07

#define INA226_ADDR   0x41
#define INA226_SHUNT  0x01   /* シャント電圧（符号つき、2.5 µV/LSB） */
#define INA226_BUS    0x02   /* バス電圧（1.25 mV/LSB） */
#define INA226_MFR_ID 0xFE   /* 0x5449（"TI"） */

static const char *TAG = "power";

/* 画面なしのとき、自分で作る内部 I2C のバス（一度作ったら使い続ける） */
static i2c_master_bus_handle_t own_bus(void)
{
    static i2c_master_bus_handle_t bus;
    if (!bus) {
        const i2c_master_bus_config_t bc = {
            .i2c_port = -1, /* 空いているポートを自動で選ぶ */
            .sda_io_num = I2C_SDA,
            .scl_io_num = I2C_SCL,
            .clk_source = I2C_CLK_SRC_DEFAULT,
            .flags.enable_internal_pullup = true,
        };
        if (i2c_new_master_bus(&bc, &bus) != ESP_OK)
            bus = NULL;
    }
    return bus;
}

static esp_err_t rd16(i2c_master_dev_handle_t dev, uint8_t reg, uint16_t *v)
{
    uint8_t b[2];
    esp_err_t e = i2c_master_transmit_receive(dev, &reg, 1, b, 2, I2C_TIMEOUT);
    if (e == ESP_OK)
        *v = (uint16_t)((b[0] << 8) | b[1]);
    return e;
}

esp_err_t board_battery_read_on_bus(struct i2c_master_bus_t *bus, board_battery_t *b)
{
    static i2c_master_dev_handle_t dev;
    static bool id_checked;
    if (!bus)
        return ESP_ERR_INVALID_STATE;
    if (!dev) {
        const i2c_device_config_t dc = { .device_address = INA226_ADDR, .scl_speed_hz = I2C_HZ };
        ESP_RETURN_ON_ERROR(i2c_master_bus_add_device(bus, &dc, &dev), TAG, "add INA226");
    }
    uint16_t raw;
    if (!id_checked) {   /* 初めに、本当に INA226 か確かめる */
        ESP_RETURN_ON_ERROR(rd16(dev, INA226_MFR_ID, &raw), TAG, "INA226 ID");
        if (raw != 0x5449) {
            ESP_LOGE(TAG, "0x%02x is not an INA226 (manufacturer ID 0x%04x)", INA226_ADDR, raw);
            return ESP_ERR_NOT_FOUND;
        }
        id_checked = true;
    }
    ESP_RETURN_ON_ERROR(rd16(dev, INA226_BUS, &raw), TAG, "INA226 bus voltage");
    b->volt = (float)raw * 1.25e-3f;
    ESP_RETURN_ON_ERROR(rd16(dev, INA226_SHUNT, &raw), TAG, "INA226 shunt voltage");
    b->shunt_uv = (float)(int16_t)raw * 2.5f;
    return ESP_OK;
}

__attribute__((weak)) esp_err_t board_battery_read(board_battery_t *b)
{
    return board_battery_read_on_bus((struct i2c_master_bus_t *)own_bus(), b);
}

static esp_err_t set_bit(i2c_master_dev_handle_t dev, uint8_t reg, uint8_t mask, int on)
{
    uint8_t v = 0;
    ESP_RETURN_ON_ERROR(i2c_master_transmit_receive(dev, &reg, 1, &v, 1, I2C_TIMEOUT), TAG, "read 0x%02x", reg);
    uint8_t w[2] = {reg, (uint8_t)(on ? (v | mask) : (v & ~mask))};
    if (w[1] == v)
        return ESP_OK;
    return i2c_master_transmit(dev, w, sizeof w, I2C_TIMEOUT);
}

__attribute__((weak)) esp_err_t board_ext5v_enable(void)
{
    i2c_master_bus_handle_t bus = own_bus();
    ESP_RETURN_ON_FALSE(bus, ESP_FAIL, TAG, "I2C bus");

    i2c_master_dev_handle_t dev = NULL;
    const i2c_device_config_t dc = {
        .device_address = BOARD_EXT5V_EXPANDER_ADDR,
        .scl_speed_hz = I2C_HZ,
    };
    esp_err_t e = i2c_master_bus_add_device(bus, &dc, &dev);
    const uint8_t m = 1u << BOARD_EXT5V_EXPANDER_PIN;
    if (e == ESP_OK)
        e = set_bit(dev, REG_OUT_SET, m, 1);
    if (e == ESP_OK)
        e = set_bit(dev, REG_OUT_HIZ, m, 0);
    if (e == ESP_OK)
        e = set_bit(dev, REG_IO_DIR, m, 1);

    /* 5V は入ったままになる（エキスパンダが値を保つ）。バスはバッテリーの読み出しでも使うので残す */
    if (dev)
        i2c_master_bus_rm_device(dev);
    return e;
}
