#include "uwb_hal_esp.h"

#include <string.h>

#include "driver/gpio.h"
#include "driver/spi_master.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_rom_sys.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "sdkconfig.h"

static const char *TAG = "uwb_hal";

#define UWB_SPI_HOST SPI2_HOST
#define XFER_MAX     (2 + 128)

static spi_device_handle_t s_dev;
static bool s_fast;
static uint8_t *s_tx, *s_rx;
static SemaphoreHandle_t s_irq_sem;

static esp_err_t add_device(int hz)
{
    spi_device_interface_config_t dc = {
        .clock_speed_hz = hz,
        .mode = 0,
        .spics_io_num = CONFIG_ANCHOR_PIN_CS,
        .queue_size = 1,
    };
    return spi_bus_add_device(UWB_SPI_HOST, &dc, &s_dev);
}

static int hal_xfer(void *ctx, const uint8_t *hdr, size_t hlen, uint8_t *data, size_t len, bool write)
{
    (void)ctx;
    size_t n = hlen + len;
    if (n > XFER_MAX)
        return -1;
    memcpy(s_tx, hdr, hlen);
    if (write && len)
        memcpy(s_tx + hlen, data, len);
    else
        memset(s_tx + hlen, 0, len);
    spi_transaction_t t = {
        .length = n * 8,
        .tx_buffer = s_tx,
        .rx_buffer = (!write && len) ? s_rx : NULL,
    };
    if (spi_device_polling_transmit(s_dev, &t) != ESP_OK)
        return -1;
    if (!write && len)
        memcpy(data, s_rx + hlen, len);
    return 0;
}

static void hal_set_fast(void *ctx, bool fast)
{
    (void)ctx;
    if (fast == s_fast)
        return;
    spi_bus_remove_device(s_dev);
    add_device(fast ? CONFIG_ANCHOR_SPI_FAST_HZ : CONFIG_ANCHOR_SPI_SLOW_HZ);
    s_fast = fast;
}

static void hal_delay_us(void *ctx, uint32_t us)
{
    (void)ctx;
    esp_rom_delay_us(us);
}

static void IRAM_ATTR irq_isr(void *arg)
{
    BaseType_t woken = pdFALSE;
    xSemaphoreGiveFromISR(s_irq_sem, &woken);
    if (woken)
        portYIELD_FROM_ISR();
}

void uwb_hal_reset(void)
{
    /* RSTn は Low に引くだけ。解放は入力に戻す（Highは出力しない） */
    gpio_set_direction(CONFIG_ANCHOR_PIN_RST, GPIO_MODE_OUTPUT);
    gpio_set_level(CONFIG_ANCHOR_PIN_RST, 0);
    esp_rom_delay_us(2000);
    gpio_set_direction(CONFIG_ANCHOR_PIN_RST, GPIO_MODE_INPUT);
    vTaskDelay(pdMS_TO_TICKS(5));
}

int uwb_hal_init(dw3k_hal_t *hal)
{
    s_tx = heap_caps_aligned_calloc(64, 1, 192, MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL);
    s_rx = heap_caps_aligned_calloc(64, 1, 192, MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL);
    s_irq_sem = xSemaphoreCreateBinary();
    if (!s_tx || !s_rx || !s_irq_sem)
        return -1;

    spi_bus_config_t bc = {
        .mosi_io_num = CONFIG_ANCHOR_PIN_MOSI,
        .miso_io_num = CONFIG_ANCHOR_PIN_MISO,
        .sclk_io_num = CONFIG_ANCHOR_PIN_SCLK,
        .quadwp_io_num = -1,
        .quadhd_io_num = -1,
        .max_transfer_sz = 256,
    };
    esp_err_t e = spi_bus_initialize(UWB_SPI_HOST, &bc, SPI_DMA_CH_AUTO);
    if (e != ESP_OK) {
        ESP_LOGE(TAG, "spi_bus_initialize: %s", esp_err_to_name(e));
        return -1;
    }
    if (add_device(CONFIG_ANCHOR_SPI_SLOW_HZ) != ESP_OK)
        return -1;
    s_fast = false;

    gpio_reset_pin(CONFIG_ANCHOR_PIN_RST);
    gpio_set_direction(CONFIG_ANCHOR_PIN_RST, GPIO_MODE_INPUT);
#if CONFIG_ANCHOR_PIN_WAKEUP >= 0
    gpio_reset_pin(CONFIG_ANCHOR_PIN_WAKEUP);
    gpio_set_direction(CONFIG_ANCHOR_PIN_WAKEUP, GPIO_MODE_OUTPUT);
    gpio_set_level(CONFIG_ANCHOR_PIN_WAKEUP, 0);
#endif
    gpio_config_t ic = {
        .pin_bit_mask = 1ULL << CONFIG_ANCHOR_PIN_IRQ,
        .mode = GPIO_MODE_INPUT,
        .pull_down_en = GPIO_PULLDOWN_ENABLE,
        .intr_type = GPIO_INTR_POSEDGE,
    };
    gpio_config(&ic);
    e = gpio_install_isr_service(0);
    if (e != ESP_OK && e != ESP_ERR_INVALID_STATE)
        return -1;
    gpio_isr_handler_add(CONFIG_ANCHOR_PIN_IRQ, irq_isr, NULL);

    uwb_hal_reset();
    hal->ctx = NULL;
    hal->xfer = hal_xfer;
    hal->set_fast = hal_set_fast;
    hal->delay_us = hal_delay_us;
    return 0;
}

bool uwb_hal_wait_irq(uint32_t us)
{
    if (us >= 1000)
        return xSemaphoreTake(s_irq_sem, pdMS_TO_TICKS(us / 1000)) == pdTRUE;
    if (xSemaphoreTake(s_irq_sem, 0) == pdTRUE)
        return true;
    esp_rom_delay_us(us);
    /* IRQ はレベルで出続けるので、ビジーウェイト中に来た分は次の poll で拾える */
    return gpio_get_level(CONFIG_ANCHOR_PIN_IRQ) != 0;
}
