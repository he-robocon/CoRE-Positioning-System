/* アプリ全体で共有する状態 */
#pragma once
#include <stdbool.h>

#include "anchor_core.h"
#include "settings.h"

typedef struct {
    settings_t settings;     /* 動作中の設定（変更は保存して再起動で反映） */
    settings_t pending;      /* 画面・コンソールで編集中の設定 */
    bool       uwb_ok;       /* 初期化に成功したか */
    char       uwb_error[64];  /* コンソール用 */
    int        uwb_err_code;   /* 画面用（dw3k_err_t、0なら初期化中） */
    uint32_t   dev_id;
    anchor_stats_t stats;    /* 1秒ごとにコピーする統計 */
    float      tx_rate_hz;
    float      rx_rate_hz[ANCHOR_MAX_IDS];
    /* 画面・ログに出す動作の情報（stats_task が1秒ごとに更新） */
    uint32_t   uptime_ms;      /* 起動からの時間 */
    uint32_t   reinit_count;   /* UWB チップを再初期化した回数（応答なし・送信が止まったとき） */
    uint32_t   poll_max_us;    /* 直近1秒の anchor_poll() の最長時間（送信を含む。大きいと処理が詰まっている） */
    uint32_t   heap_free_kb;   /* 内蔵 RAM の空き */
    uint32_t   heap_min_kb;    /* 内蔵 RAM の空きの最小（起動してから） */
    uint32_t   psram_free_kb;  /* PSRAM の空き（LVGL が使う） */
    char       reset_reason[16];  /* 直近の再起動の理由（POWERON, SW, PANIC, TASK_WDT ...） */
    char       fw_ver[32];     /* ファームのバージョン（git の短いハッシュ） */
    bool       batt_ok;        /* バッテリーの電圧を読めたか（INA226 が応答した） */
    float      batt_v;         /* 電圧 [V] */
    float      batt_shunt_uv;  /* シャント電圧 [µV]（符号つき。電流の向きと大きさの目安。抵抗値が不明なので mA にはしない） */
    int        batt_pct;       /* 残量の目安 [%]（battery.h） */
} app_state_t;

extern app_state_t g_app;

void app_save_and_reboot(void);   /* pending を保存して再起動 */
void console_start(void);
