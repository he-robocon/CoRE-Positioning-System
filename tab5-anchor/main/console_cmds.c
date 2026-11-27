/* シリアルコンソール（USB）: 設定の確認・変更と統計表示
 *
 *   show                      設定と状態を表示
 *   set <項目> <値>           id / code / rx_ant / tx_ant / cfg_ver を変更（save で保存）
 *   save                      保存して再起動
 *   stats                     受信・送信の統計とタイムスタンプ
 *   reboot                    再起動
 *   chipreset                 UWB チップをハードリセットする（自動復旧の動作確認用。数秒後に再初期化される）
 *
 * 出力は英語。
 */
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "app.h"
#include "esp_console.h"
#include "esp_log.h"
#include "esp_system.h"
#include "sdkconfig.h"
#include "uwb_hal_esp.h"

static void print_settings(const char *title, const settings_t *s)
{
    printf("%s: id=%u code=%u rx_ant=%u tx_ant=%u cfg_ver=%u\n", title, s->anchor_id, s->preamble_code,
           s->rx_ant_delay, s->tx_ant_delay, s->cfg_ver);
}

static int cmd_show(int argc, char **argv)
{
    print_settings("running", &g_app.settings);
    if (memcmp(&g_app.pending, &g_app.settings, sizeof g_app.settings))
        print_settings("unsaved", &g_app.pending);
    printf("UWB: %s (DEV_ID=0x%08lx)\n", g_app.uwb_ok ? "OK" : g_app.uwb_error, (unsigned long)g_app.dev_id);
    printf("role: %s, master=%d, sync=%s\n", g_app.stats.is_master ? "MASTER" : "slave", g_app.stats.master_id,
           g_app.stats.synced ? "OK" : "LOST");
    if (g_app.batt_ok)
        printf("battery: %.3f V (about %d%%), shunt %.1f uV\n", g_app.batt_v, g_app.batt_pct, g_app.batt_shunt_uv);
    else
        printf("battery: monitor not readable\n");
    printf("firmware %s, reset reason %s, uptime %lu.%03lu s, UWB re-init %lu\n", g_app.fw_ver, g_app.reset_reason,
           (unsigned long)(g_app.uptime_ms / 1000), (unsigned long)(g_app.uptime_ms % 1000),
           (unsigned long)g_app.reinit_count);
    return 0;
}

static int cmd_stats(int argc, char **argv)
{
    const anchor_stats_t *s = &g_app.stats;
    printf("TX: %lu (%.1f Hz), late %lu, skipped %lu, not done %lu\n", (unsigned long)s->tx_ok, g_app.tx_rate_hz,
           (unsigned long)s->tx_late, (unsigned long)s->tx_skipped, (unsigned long)s->tx_nodone);
    printf("RX: %lu, errors %lu, non-anchor %lu, master changes %lu\n", (unsigned long)s->rx_ok,
           (unsigned long)s->rx_err, (unsigned long)s->rx_other, (unsigned long)s->master_changes);
    if (s->rx_other) {
        printf("last non-anchor frame: %u bytes:", s->other_len);
        for (int i = 0; i < (int)sizeof s->other_head && i < s->other_len; i++)
            printf(" %02x", s->other_head[i]);
        printf("\n");
    }
    printf("chip time 0x%010" PRIx64 "  last TX 0x%010" PRIx64 " (error %ld tick)\n", s->now_ts, s->tx_ts,
           (long)s->tx_ts_err);
    for (int i = 0; i < ANCHOR_MAX_IDS; i++)
        if (s->rx_anchor[i])
            printf("  Anchor %d: %lu pkts (%.1f Hz), seq %u, rx_ts 0x%010" PRIx64 ", first path %.1f dBm, rx %.1f dBm\n", i,
                   (unsigned long)s->rx_anchor[i], g_app.rx_rate_hz[i], s->rx_seq[i], s->rx_ts[i], s->fp_pwr[i],
                   s->rx_pwr[i]);
    printf("poll max %lu us, heap %luk (min %luk), psram %luk\n", (unsigned long)g_app.poll_max_us,
           (unsigned long)g_app.heap_free_kb, (unsigned long)g_app.heap_min_kb, (unsigned long)g_app.psram_free_kb);
    return 0;
}

static int cmd_set(int argc, char **argv)
{
    if (argc != 3) {
        printf("usage: set <id|code|rx_ant|tx_ant|cfg_ver> <value>\n");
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
        printf("ERROR: unknown item or value out of range\n");
        return 1;
    }
    print_settings("unsaved", p);
    printf("run 'save' to store the settings and reboot\n");
    return 0;
}

static int cmd_save(int argc, char **argv)
{
    app_save_and_reboot();
    return 0;
}

static int cmd_reboot(int argc, char **argv)
{
    esp_restart();
    return 0;
}

static int cmd_chipreset(int argc, char **argv)
{
    printf("resetting the UWB chip; the health check should re-initialize it within a few seconds\n");
    uwb_hal_reset();
    return 0;
}

void console_start(void)
{
    esp_console_repl_t *repl = NULL;
    esp_console_repl_config_t rc = ESP_CONSOLE_REPL_CONFIG_DEFAULT();
    rc.prompt = "anchor>";
    const esp_console_cmd_t cmds[] = {
        { .command = "show", .help = "show settings and status", .func = cmd_show },
        { .command = "stats", .help = "TX/RX statistics and timestamps", .func = cmd_stats },
        { .command = "set", .help = "set <id|code|rx_ant|tx_ant|cfg_ver> <value>", .func = cmd_set },
        { .command = "save", .help = "save settings and reboot", .func = cmd_save },
        { .command = "reboot", .help = "reboot without saving", .func = cmd_reboot },
        { .command = "chipreset", .help = "hard-reset the UWB chip (tests auto-recovery)", .func = cmd_chipreset },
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
#error "unsupported console type"
#endif
    ESP_ERROR_CHECK(esp_console_start_repl(repl));
}
