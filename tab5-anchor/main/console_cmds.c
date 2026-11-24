/* シリアルコンソール（USB）: 設定の確認・変更と統計表示
 *
 *   show                      設定と状態を表示
 *   set <項目> <値>           id / code / rx_ant / tx_ant / cfg_ver を変更（save で保存）
 *   save                      保存して再起動
 *   stats                     受信・送信の統計
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "app.h"
#include "esp_console.h"
#include "esp_log.h"
#include "sdkconfig.h"

static void print_settings(const char *title, const settings_t *s)
{
    printf("%s: id=%u code=%u rx_ant=%u tx_ant=%u cfg_ver=%u\n", title, s->anchor_id, s->preamble_code,
           s->rx_ant_delay, s->tx_ant_delay, s->cfg_ver);
}

static int cmd_show(int argc, char **argv)
{
    print_settings("動作中", &g_app.settings);
    if (memcmp(&g_app.pending, &g_app.settings, sizeof g_app.settings))
        print_settings("未保存", &g_app.pending);
    printf("UWB: %s (DEV_ID=0x%08lx)\n", g_app.uwb_ok ? "OK" : g_app.uwb_error, (unsigned long)g_app.dev_id);
    printf("役割: %s、マスター=%d、同期=%s\n", g_app.stats.is_master ? "マスター" : "スレーブ", g_app.stats.master_id,
           g_app.stats.synced ? "OK" : "外れている");
    return 0;
}

static int cmd_stats(int argc, char **argv)
{
    const anchor_stats_t *s = &g_app.stats;
    printf("送信: %lu（%.1f Hz）、間に合わず %lu、見送り %lu、完了せず %lu\n", (unsigned long)s->tx_ok, g_app.tx_rate_hz,
           (unsigned long)s->tx_late, (unsigned long)s->tx_skipped, (unsigned long)s->tx_nodone);
    printf("受信: %lu、エラー %lu、Anchor以外 %lu、マスター交代 %lu\n", (unsigned long)s->rx_ok,
           (unsigned long)s->rx_err, (unsigned long)s->rx_other, (unsigned long)s->master_changes);
    for (int i = 0; i < ANCHOR_MAX_IDS; i++)
        if (s->rx_anchor[i])
            printf("  Anchor %d: %lu 回（%.1f Hz）、第1到来波 %.1f dBm\n", i, (unsigned long)s->rx_anchor[i],
                   g_app.rx_rate_hz[i], s->fp_pwr[i]);
    return 0;
}

static int cmd_set(int argc, char **argv)
{
    if (argc != 3) {
        printf("使い方: set <id|code|rx_ant|tx_ant|cfg_ver> <値>\n");
        return 1;
    }
    long v = strtol(argv[2], NULL, 0);
    settings_t *p = &g_app.pending;
    if (!strcmp(argv[1], "id") && v >= 0 && v < ANCHOR_MAX_IDS) p->anchor_id = (uint8_t)v;
    else if (!strcmp(argv[1], "code") && v >= 9 && v <= 12) p->preamble_code = (uint8_t)v;
    else if (!strcmp(argv[1], "rx_ant") && v > 0 && v < 65536) p->rx_ant_delay = (uint16_t)v;
    else if (!strcmp(argv[1], "tx_ant") && v > 0 && v < 65536) p->tx_ant_delay = (uint16_t)v;
    else if (!strcmp(argv[1], "cfg_ver") && v >= 0 && v < 256) p->cfg_ver = (uint8_t)v;
    else {
        printf("項目か値が不正です\n");
        return 1;
    }
    print_settings("未保存", p);
    printf("save で保存して再起動します\n");
    return 0;
}

static int cmd_save(int argc, char **argv)
{
    app_save_and_reboot();
    return 0;
}

void console_start(void)
{
    esp_console_repl_t *repl = NULL;
    esp_console_repl_config_t rc = ESP_CONSOLE_REPL_CONFIG_DEFAULT();
    rc.prompt = "anchor>";
    const esp_console_cmd_t cmds[] = {
        { .command = "show", .help = "設定と状態を表示", .func = cmd_show },
        { .command = "stats", .help = "送受信の統計", .func = cmd_stats },
        { .command = "set", .help = "set <id|code|rx_ant|tx_ant|cfg_ver> <値>", .func = cmd_set },
        { .command = "save", .help = "保存して再起動", .func = cmd_save },
    };
    for (size_t i = 0; i < sizeof cmds / sizeof cmds[0]; i++)
        esp_console_cmd_register(&cmds[i]);
    esp_console_register_help_command();
#if defined(CONFIG_ESP_CONSOLE_UART_DEFAULT) || defined(CONFIG_ESP_CONSOLE_UART_CUSTOM)
    esp_console_dev_uart_config_t hw = ESP_CONSOLE_DEV_UART_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_console_new_repl_uart(&hw, &rc, &repl));
#elif defined(CONFIG_ESP_CONSOLE_USB_CDC)
    esp_console_dev_usb_cdc_config_t hw = ESP_CONSOLE_DEV_CDC_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_console_new_repl_usb_cdc(&hw, &rc, &repl));
#elif defined(CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG)
    esp_console_dev_usb_serial_jtag_config_t hw = ESP_CONSOLE_DEV_USB_SERIAL_JTAG_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_console_new_repl_usb_serial_jtag(&hw, &rc, &repl));
#else
#error "コンソールの種類が未対応です"
#endif
    ESP_ERROR_CHECK(esp_console_start_repl(repl));
}
