#pragma once
#include <stdint.h>

enum { NODE_TAG = 0, NODE_REF = 1 };
enum { RADIO_QORVO = 0, RADIO_FAKE = 1 };

typedef struct {
    /* ノード */
    int  node_type;            /* tag | ref */
    int  node_id;
    /* サーバ */
    char server_host[128];
    int  server_port;
    /* 無線のバックエンド */
    int  radio;                /* qorvo | fake */
    int  fake_listen_port;     /* fake: 疑似フレームを受け取るUDPポート */
    /* SPI・GPIO（仮のピンアサイン：BCM番号） */
    char spi_dev[64];
    uint32_t spi_slow_hz;
    uint32_t spi_fast_hz;
    char gpio_chip[64];
    int  pin_irq;
    int  pin_rst;
    int  pin_wakeup;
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
int  cfg_load(cfg_t *c, const char *path);   /* key = value 形式。# 以降はコメント */
void cfg_print(const cfg_t *c);
