/* 疑似無線：UDPで受け取ったフレームを「チップが受信したもの」として扱う。
 * 実機なしで、デーモン全体（バッチ化・UDP報告・サーバ）を検証するために使う。
 *
 * 1データグラム = 1フレーム（リトルエンディアン）
 *   "FR"(2) | rx_ts(5) | fp_pwr[0.01dBm](int16) | rx_pwr[0.01dBm](int16) | len(1) | frame(len, FCS込み)
 */
#include <errno.h>
#include <netinet/in.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

#include "log.h"
#include "radio.h"

typedef struct {
    radio_t base;
    int sock;
} fake_t;

static int fake_fd(radio_t *r) { return ((fake_t *)r)->sock; }

static int fake_poll_rx(radio_t *r, radio_rx_t *out)
{
    fake_t *f = (fake_t *)r;
    uint8_t buf[256];
    ssize_t n = recv(f->sock, buf, sizeof buf, MSG_DONTWAIT);
    if (n < 0)
        return (errno == EAGAIN || errno == EWOULDBLOCK) ? 0 : -1;
    if (n < 12 || buf[0] != 'F' || buf[1] != 'R') {
        r->stats.rx_err++;
        return 0;
    }
    uint64_t ts = 0;
    for (int i = 0; i < 5; i++)
        ts |= (uint64_t)buf[2 + i] << (8 * i);
    int16_t fp = (int16_t)(buf[7] | buf[8] << 8), rp = (int16_t)(buf[9] | buf[10] << 8);
    uint8_t len = buf[11];
    if (len > RADIO_MAX_FRAME || 12 + len > n) {
        r->stats.rx_err++;
        return 0;
    }
    out->rx_ts = ts;
    out->fp_pwr = fp / 100.0f;
    out->rx_pwr = rp / 100.0f;
    out->cir_q = radio_cir_q(out->fp_pwr, out->rx_pwr);
    out->len = len;
    memcpy(out->frame, buf + 12, len);
    r->stats.rx_ok++;
    return 1;
}

static void fake_close(radio_t *r)
{
    close(((fake_t *)r)->sock);
    free(r);
}

static const struct radio_ops fake_ops = { fake_fd, fake_poll_rx, fake_close };

radio_t *radio_fake_open(const cfg_t *cfg)
{
    fake_t *f = calloc(1, sizeof *f);
    f->base.ops = &fake_ops;
    f->sock = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0);
    int rcv = 1 << 20;
    setsockopt(f->sock, SOL_SOCKET, SO_RCVBUF, &rcv, sizeof rcv);
    struct sockaddr_in a = { .sin_family = AF_INET, .sin_port = htons(cfg->fake_listen_port),
                             .sin_addr.s_addr = htonl(INADDR_LOOPBACK) };
    if (bind(f->sock, (struct sockaddr *)&a, sizeof a) < 0) {
        log_err("fake: bind 127.0.0.1:%d: %s", cfg->fake_listen_port, strerror(errno));
        close(f->sock);
        free(f);
        return NULL;
    }
    log_notice("fake radio: waiting for fake frames on 127.0.0.1:%d", cfg->fake_listen_port);
    return &f->base;
}
