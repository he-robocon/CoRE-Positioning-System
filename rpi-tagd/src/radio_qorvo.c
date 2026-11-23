/* 実機バックエンド：Qorvo DW3000/QM33 ドライバ（deca_device_api）で Stamp UWB を動かす。
 *
 * ビルド: make RADIO_QORVO=1 DRIVER_DIR=third_party/<ドライバ>
 * ドライバを用意するまでは、RADIO_QORVO=0（既定）でこのファイルはスタブになる。
 *
 * 受信は「常時受信 → IRQ（受信成功・エラー）→ 読み出し → すぐ再受信」。
 * Anchorパケットは4ms間隔で来るので、Linuxでも十分間に合う。
 */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "gpio.h"
#include "radio.h"
#include "spi.h"

#if !WITH_QORVO
radio_t *radio_qorvo_open(const cfg_t *cfg)
{
    (void)cfg;
    fprintf(stderr, "このバイナリは Qorvo ドライバなしでビルドされています（make RADIO_QORVO=1 でビルドしてください）\n"
                    "疑似無線で動かす場合は、設定ファイルで radio = fake にしてください\n");
    return NULL;
}
#else

#include "qorvo_compat.h"

/* ---- ドライバ用のポート層（SPI・GPIO・待ち） ------------------------------- */
static spi_dev_t g_spi;
static gpio_line_t g_irq, g_rst, g_wakeup;
static const cfg_t *g_cfg;

static int port_read(uint16_t hlen, uint8_t *hdr, uint16_t rlen, uint8_t *rbuf)
{
    return spi_read(&g_spi, hdr, hlen, rbuf, rlen);
}
static int port_write(uint16_t hlen, const uint8_t *hdr, uint16_t blen, const uint8_t *body)
{
    return spi_write(&g_spi, hdr, hlen, body, blen);
}
static int port_write_crc(uint16_t hlen, const uint8_t *hdr, uint16_t blen, const uint8_t *body, uint8_t crc8)
{
    uint8_t tmp[256 + 1];
    if (blen > 256)
        return -1;
    memcpy(tmp, body, blen);
    tmp[blen] = crc8;
    return spi_write(&g_spi, hdr, hlen, tmp, blen + 1u);
}
__attribute__((unused)) static void port_slow(void) { spi_set_speed(&g_spi, g_cfg->spi_slow_hz); }
static void port_fast(void) { spi_set_speed(&g_spi, g_cfg->spi_fast_hz); }

__attribute__((unused)) static void port_wakeup_io(void)
{
    gpio_set(&g_wakeup, 1);
    usleep(500);
    gpio_set(&g_wakeup, 0);
}

/* 古いAPIではこれらをグローバル関数として用意する */
int readfromspi(uint16_t hlen, uint8_t *hdr, uint16_t rlen, uint8_t *rbuf) { return port_read(hlen, hdr, rlen, rbuf); }
int writetospi(uint16_t hlen, const uint8_t *hdr, uint16_t blen, const uint8_t *body) { return port_write(hlen, hdr, blen, body); }
int writetospiwithcrc(uint16_t hlen, const uint8_t *hdr, uint16_t blen, const uint8_t *body, uint8_t crc8)
{
    return port_write_crc(hlen, hdr, blen, body, crc8);
}
decaIrqStatus_t decamutexon(void) { return 0; }   /* 割り込みはスレッドで処理しないので排他は不要 */
void decamutexoff(decaIrqStatus_t s) { (void)s; }
void deca_sleep(unsigned int ms) { usleep(ms * 1000u); }
void deca_usleep(unsigned long us) { usleep((useconds_t)us); }

#if DWT_API_PROBE
static struct dwt_spi_s g_spi_ops = {
    .readfromspi = port_read,
    .writetospi = port_write,
    .writetospiwithcrc = port_write_crc,
    .setslowrate = port_slow,
    .setfastrate = port_fast,
};
extern const struct dwt_driver_s dw3000_driver;
static const struct dwt_driver_s *g_drivers[] = { &dw3000_driver };
static struct dwt_probe_s g_probe = {
    .dw = NULL,
    .spi = &g_spi_ops,
    .wakeup_device_with_io = port_wakeup_io,
    .driver_list = (struct dwt_driver_s **)g_drivers,
    .dw_driver_num = 1,
};
#endif

static void hw_reset(void)
{
    /* RSTn は Low に引くだけ。High を出力しない（オープンドレイン扱い）ので、解放は入力に戻す */
    gpio_close(&g_rst);
    gpio_open_output(&g_rst, g_cfg->gpio_chip, (unsigned)g_cfg->pin_rst, 0, "uwb-rst");
    usleep(2000);
    gpio_close(&g_rst);
    gpio_open_input(&g_rst, g_cfg->gpio_chip, (unsigned)g_cfg->pin_rst, "uwb-rst");
    usleep(5000);
}

/* ---- バックエンド本体 ------------------------------------------------------ */
typedef struct {
    radio_t base;
} qorvo_t;

static int q_fd(radio_t *r) { (void)r; return g_irq.fd; }

/* DW3000 ユーザーマニュアルの受信電力の式（PRF 64MHz: A = 121.7） */
static void calc_power(const dwt_rxdiag_t *d, float *fp, float *rx)
{
    const double A = 121.7;
    double n = d->ipatovAccumCount ? d->ipatovAccumCount : 1;
    double c = d->ipatovPower;
    double f = (double)d->ipatovF1 * d->ipatovF1 + (double)d->ipatovF2 * d->ipatovF2 +
               (double)d->ipatovF3 * d->ipatovF3;
    *rx = (float)(10.0 * log10(c * 2097152.0 / (n * n) + 1e-12) - A);
    *fp = (float)(10.0 * log10(f / (n * n) + 1e-12) - A);
}

static int q_poll_rx(radio_t *r, radio_rx_t *out)
{
    gpio_drain_events(&g_irq);
    uint32_t st = dwt_read32bitreg(QC_SYS_STATUS_ID);
    if (st & QC_RXFCG) {
        uint16_t len = (uint16_t)QC_FRAME_LEN();
        int ok = len >= 3 && len <= RADIO_MAX_FRAME;
        if (ok) {
            uint8_t ts[5];
            dwt_readrxdata(out->frame, len, 0);
            dwt_readrxtimestamp(ts);
            dwt_rxdiag_t diag;
            dwt_readdiagnostics(&diag);
            out->len = len;
            out->rx_ts = 0;
            for (int i = 0; i < 5; i++)
                out->rx_ts |= (uint64_t)ts[i] << (8 * i);
            calc_power(&diag, &out->fp_pwr, &out->rx_pwr);
            out->cir_q = radio_cir_q(out->fp_pwr, out->rx_pwr);
        }
        dwt_write32bitreg(QC_SYS_STATUS_ID, QC_RXFCG);
        dwt_rxenable(DWT_START_RX_IMMEDIATE);
        if (ok) {
            r->stats.rx_ok++;
            return 1;
        }
        r->stats.rx_err++;
        return 0;
    }
    if (st & QC_RX_ERRS) {
        dwt_write32bitreg(QC_SYS_STATUS_ID, QC_RX_ERRS);
        dwt_rxenable(DWT_START_RX_IMMEDIATE);
        r->stats.rx_err++;
        return 0;
    }
    return 0;
}

static void q_close(radio_t *r)
{
    dwt_forcetrxoff();
    gpio_close(&g_irq);
    gpio_close(&g_rst);
    gpio_close(&g_wakeup);
    spi_close(&g_spi);
    free(r);
}

static const struct radio_ops q_ops = { q_fd, q_poll_rx, q_close };

radio_t *radio_qorvo_open(const cfg_t *cfg)
{
    g_cfg = cfg;
    if (spi_open(&g_spi, cfg->spi_dev, cfg->spi_slow_hz) < 0)
        return NULL;
    if (gpio_open_input(&g_rst, cfg->gpio_chip, (unsigned)cfg->pin_rst, "uwb-rst") < 0 ||
        gpio_open_output(&g_wakeup, cfg->gpio_chip, (unsigned)cfg->pin_wakeup, 0, "uwb-wakeup") < 0 ||
        gpio_open_rising_edge(&g_irq, cfg->gpio_chip, (unsigned)cfg->pin_irq, "uwb-irq") < 0)
        return NULL;

    hw_reset();
#if DWT_API_PROBE
    if (dwt_probe(&g_probe) != DWT_SUCCESS) {
        fprintf(stderr, "qorvo: dwt_probe に失敗（配線・電源・SPIを確認）\n");
        return NULL;
    }
#endif
    for (int i = 0; i < 100 && !dwt_checkidlerc(); i++)
        usleep(1000);
    if (dwt_initialise(DWT_DW_INIT) != DWT_SUCCESS) {
        fprintf(stderr, "qorvo: dwt_initialise に失敗\n");
        return NULL;
    }
    port_fast();
    fprintf(stderr, "qorvo: DEV_ID = 0x%08x\n", (unsigned)dwt_readdevid());

    /* packet-spec 1章の PHY 設定 */
    dwt_config_t c = {
        .chan = (uint8_t)cfg->channel,
        .txPreambLength = DWT_PLEN_128,
        .rxPAC = DWT_PAC8,
        .txCode = (uint8_t)cfg->preamble_code,
        .rxCode = (uint8_t)cfg->preamble_code,
        .sfdType = DWT_SFD_IEEE_4Z,
        .dataRate = DWT_BR_6M8,
        .phrMode = DWT_PHRMODE_STD,
        .phrRate = DWT_PHRRATE_STD,
        .sfdTO = 128 + 1 + 8 - 8,
        .stsMode = DWT_STS_MODE_OFF,
        .stsLength = DWT_STS_LEN_64,
        .pdoaMode = DWT_PDOA_M0,
    };
    if (dwt_configure(&c) != DWT_SUCCESS) {
        fprintf(stderr, "qorvo: dwt_configure に失敗\n");
        return NULL;
    }
    dwt_setrxantennadelay(cfg->rx_ant_delay);
    dwt_settxantennadelay(cfg->tx_ant_delay);
    dwt_configciadiag(DW_CIA_DIAG_LOG_ALL);   /* 受信電力の診断情報を有効にする */
    dwt_setrxtimeout(0);                       /* 受信タイムアウトなし（常時受信） */
    QC_SETINTERRUPT();
    dwt_write32bitreg(QC_SYS_STATUS_ID, 0xFFFFFFFFu);
    dwt_rxenable(DWT_START_RX_IMMEDIATE);

    qorvo_t *q = calloc(1, sizeof *q);
    q->base.ops = &q_ops;
    return &q->base;
}
#endif
