/* シリアルコンソール（USB）: 設定の確認・変更と統計表示
 *
 *   show                      設定と状態を表示
 *   set <項目> <値>           id / code / rx_ant / tx_ant / cfg_ver を変更（save で保存）
 *   save                      保存して再起動
 *   stats                     受信・送信の統計とタイムスタンプ
 *   reboot                    再起動
 *   cal                       Anchor 同士の距離と、アンテナ遅延の校正の結果（cal reset: 集め直す、cal apply: このノードに適用して再起動）
 *   chipreset                 UWB チップをハードリセットする（自動復旧の動作確認用。数秒後に再初期化される）
 *
 * 出力は英語。
 */
#include <inttypes.h>
#include <math.h>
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

static const char *cal_check_str(int c)
{
    return c == CAL_CHECK_OK              ? "READY (the fit is good and the distances are stable)"
           : c == CAL_CHECK_RESIDUAL      ? "BAD FIT (check the positions; a link does not match the others)"
           : c == CAL_CHECK_UNSTABLE      ? "UNSTABLE (a distance moves over time)"
           : c == CAL_CHECK_NO_REDUNDANCY ? "NEED 4 ANCHORS (with 3 the fit cannot be checked)"
                                          : "NOT READY";
}

static int cmd_cal(int argc, char **argv)
{
    if (argc >= 2 && !strcmp(argv[1], "reset")) {
        app_cal_reset();
        printf("calibration data cleared, collecting again\n");
        return 0;
    }
    if (argc >= 2 && !strcmp(argv[1], "apply")) {
        printf("%s\n", app_cal_apply());
        return 0;
    }
    const float sp = g_app.cal_spacing_m;
    printf("calibration: anchors in a line, %.3f m apart (A_i at i x %.3f m from A0, antenna centers)\n", sp, sp);
    for (int p = 0; p < CAL_PAIRS; p++) {
        const cal_pair_stat_t *st = &g_app.cal_pair[p];
        if (!st->n)
            continue;
        int i, j;
        anchor_cal_pair_ids(p, &i, &j);
        const float t = (float)(j - i) * sp;
        printf("  A%d-A%d: true %.3f m, measured %.4f m, error %+.1f mm, sd %.1f mm, drift %.1f mm, n %d", i, j, t,
               st->median_m, (st->median_m - t) * 1000, st->sd_m * 1000, st->drift_m * 1000, st->n);
        if (g_app.cal_sol.used_mask & (1u << p))
            printf(", fit residual %+.1f mm", g_app.cal_sol.resid_m[p] * 1000);
        printf("\n");
    }
    const cal_solution_t *s = &g_app.cal_sol;
    if (s->status != CAL_OK) {
        printf("  %s\n", s->status == CAL_NOT_SEPARABLE ? "cannot separate the antenna delays: put at least 3 anchors in the line (A0, A1, A2)"
                       : s->status == CAL_COLLECTING   ? "collecting distances..."
                                                       : "no distances yet (is another anchor running?)");
        return 0;
    }
    for (int k = 0; k < CAL_IDS; k++)
        if (s->present & (1u << k))
            printf("  A%d: delta %+.1f mm -> add %+d tick to tx and rx%s\n", k, s->delta_m[k] * 1000,
                   (int)lroundf(anchor_cal_delta_to_ticks(s->delta_m[k])), k == g_app.settings.anchor_id ? "   <- this node" : "");
    if (s->scale_valid)
        printf("  scale error %+.3f %%\n", s->scale * 100);
    else
        printf("  scale error: needs 4 anchors\n");
    printf("  max fit residual %.1f mm: %s\n", s->max_resid_m * 1000, cal_check_str(g_app.cal_check));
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
        { .command = "cal", .help = "anchor distances and antenna-delay calibration (cal | cal reset | cal apply)", .func = cmd_cal },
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
