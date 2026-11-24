/* アプリ全体で共有する状態 */
#pragma once
#include <stdbool.h>

#include "anchor_core.h"
#include "settings.h"

typedef struct {
    settings_t settings;     /* 動作中の設定（変更は保存して再起動で反映） */
    settings_t pending;      /* 画面・コンソールで編集中の設定 */
    bool       uwb_ok;       /* 初期化に成功したか */
    char       uwb_error[64];  /* コンソール用（日本語） */
    int        uwb_err_code;   /* 画面用（dw3k_err_t、0なら初期化中） */
    uint32_t   dev_id;
    anchor_stats_t stats;    /* 1秒ごとにコピーする統計 */
    float      tx_rate_hz;
    float      rx_rate_hz[ANCHOR_MAX_IDS];
} app_state_t;

extern app_state_t g_app;

void app_save_and_reboot(void);   /* pending を保存して再起動 */
void console_start(void);
