#pragma once
#include <stdint.h>
#include <stdio.h>

enum { NODE_TAG = 0, NODE_REF = 1 };
enum { RADIO_DW3K = 0, RADIO_FAKE = 1 };

/* 設定の誤りで止めるときの終了コード（sysexits.h の EX_CONFIG）。
 * systemd の RestartPreventExitStatus=78 で、誤った設定のまま再起動を繰り返さないようにする */
#define CFG_EXIT_CONFIG 78

#define CFG_MAX_RESERVED 16
#define CFG_GPIO_MAX     27   /* 40ピンヘッダに出ている BCM 番号の最大 */

typedef struct {
    /* ノード */
    int  node_type;            /* tag | ref */
    int  node_id;
    /* サーバ */
    char server_host[128];
    int  server_port;
    /* 無線のバックエンド */
    int  radio;                /* dw3k | fake */
    int  fake_listen_port;     /* fake: 疑似フレームを受け取るUDPポート */
    /* SPI・GPIO（BCM番号。HAT の回路図から読んだ値。README の配線の表） */
    char spi_dev[64];
    uint32_t spi_slow_hz;
    uint32_t spi_fast_hz;
    char gpio_chip[64];
    int  pin_irq;
    int  pin_rst;
    int  pin_wakeup;
    /* HAT で他の用途に使っているピン（UWB のピンに指定したら起動時に止める） */
    int  reserved_pins[CFG_MAX_RESERVED];
    int  n_reserved;
    /* PHY */
    int  channel;
    int  preamble_code;
    uint16_t rx_ant_delay;     /* tick。TDoAでは打ち消し合うが、TWR試験用に持つ */
    uint16_t tx_ant_delay;
    /* 動作 */
    int  flush_timeout_ms;     /* マスターのパケットが来なくても、この時間でバッチを送る */
    int  stats_interval_s;
    int  verbose;
} cfg_t;

void cfg_defaults(cfg_t *c);
/* key = value 形式。# 以降はコメント。誤りは err に「ファイル:行: キー: 内容」で全部書き出す。
 * 戻り値: 誤りの数（0 なら OK。ファイルを開けないときも 1 以上） */
int  cfg_load(cfg_t *c, const char *path, FILE *err);
/* 値どうしの組み合わせ（ピンの重複・SPI のピンとの重なり・予約ピンなど）を調べる。
 * ハードには触らない（実機なしでテストできる）。戻り値: 誤りの数 */
int  cfg_validate(const cfg_t *c, FILE *err);
void cfg_print(const cfg_t *c);
