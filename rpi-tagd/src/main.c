/* uwb-tagd: Tag・基準点（Raspberry Pi）のデーモン
 *
 * UWBのAnchorパケットを受信し続け、受信時刻・受信品質・ペイロードを
 * スーパーフレームごとにまとめて、測位サーバへUDPで送る（packet-spec v0.2.1 5章）。
 *
 * バッチの区切り:
 *   - マスター（flags bit0）のAnchorパケットを受信したら、それまでの分を送ってから新しいバッチを始める
 *   - マスターが見えないときは、最初の受信から flush_timeout_ms 経ったら送る
 */
#include <arpa/inet.h>
#include <errno.h>
#include <netdb.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/signalfd.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include "config.h"
#include "log.h"
#include "radio.h"
#include "report.h"
#include "sd_notify.h"
#include "uwb_hw.h"

static uint64_t now_ms(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000 + (uint64_t)ts.tv_nsec / 1000000;
}

typedef struct {
    const cfg_t *cfg;
    int sock;
    struct sockaddr_storage dst;
    socklen_t dst_len;
    report_t rep;
    uint64_t batch_start_ms;
    /* 統計 */
    uint32_t frames, anchor_frames, other_frames, bad_frames, reports, send_err, overflow;
} app_t;

static int udp_open(app_t *a)
{
    char port[16];
    snprintf(port, sizeof port, "%d", a->cfg->server_port);
    struct addrinfo hints = { .ai_family = AF_UNSPEC, .ai_socktype = SOCK_DGRAM }, *res;
    int e = getaddrinfo(a->cfg->server_host, port, &hints, &res);
    if (e) {
        log_err("server %s: %s", a->cfg->server_host, gai_strerror(e));
        return -1;
    }
    a->sock = socket(res->ai_family, SOCK_DGRAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (a->sock < 0) {
        log_err("udp socket: %s", strerror(errno));
        freeaddrinfo(res);
        return -1;
    }
    memcpy(&a->dst, res->ai_addr, res->ai_addrlen);
    a->dst_len = res->ai_addrlen;
    freeaddrinfo(res);
    /* Wi-Fiでの優先度を上げる（DSCP EF） */
    int tos = 0xB8;
    setsockopt(a->sock, IPPROTO_IP, IP_TOS, &tos, sizeof tos);
    return a->sock < 0 ? -1 : 0;
}

static void flush(app_t *a)
{
    if (a->rep.n == 0)
        return;
    uint8_t buf[REPORT_MAX_BYTES];
    size_t n = report_encode(&a->rep, (uint32_t)now_ms(), buf, sizeof buf);
    if (n && sendto(a->sock, buf, n, 0, (struct sockaddr *)&a->dst, a->dst_len) == (ssize_t)n)
        a->reports++;
    else
        a->send_err++;
    a->rep.udp_seq++;
    report_reset(&a->rep);
}

static void on_frame(app_t *a, const radio_rx_t *rx)
{
    const uint8_t *payload;
    size_t plen;
    int aid = -1, master = 0;
    a->frames++;
    /* 実機ではチップがFCSを検証済み。疑似無線のときだけソフトで確認する */
    int r = frame_payload(rx, a->cfg->radio == RADIO_FAKE, &payload, &plen, &aid, &master);
    if (r < 0) {
        a->bad_frames++;
        return;
    }
    if (r == 0) {
        a->other_frames++;
        return;
    }
    a->anchor_frames++;
    if (master)
        flush(a);
    if (a->rep.n == 0)
        a->batch_start_ms = now_ms();
    if (report_add(&a->rep, rx, payload, plen) < 0) {
        flush(a);
        a->overflow++;
        a->batch_start_ms = now_ms();
        report_add(&a->rep, rx, payload, plen);
    }
    if (a->cfg->verbose >= 2)
        log_debug("rx anchor=%d master=%d ts=%010llx fp=%.1f rx=%.1f len=%zu", aid, master,
                (unsigned long long)rx->rx_ts, rx->fp_pwr, rx->rx_pwr, plen);
}

static void usage(const char *p)
{
    fprintf(stderr,
            "usage: %s -c <config> [-v] [-t]\n"
            "  -c <config>  config file (/etc/uwb-tagd.conf)\n"
            "  -v           more log (-vv: every frame)\n"
            "  -t           check the config (and SPI/GPIO when radio = dw3k), then exit\n",
            p);
}

/* 設定の確認で書かれた文を、1行ずつ journal の優先度付きで出す（"warning:" で始まる行は警告） */
static void log_check_output(const char *text)
{
    for (const char *p = text; *p;) {
        const char *e = strchr(p, '\n');
        int L = e ? (int)(e - p) : (int)strlen(p);
        if (L)
            log_msg(strncmp(p, "warning:", 8) ? LOG_ERR : LOG_WARNING, "%.*s", L, p);
        p += L + (e ? 1 : 0);
    }
}

int main(int argc, char **argv)
{
    log_init();
    cfg_t cfg;
    cfg_defaults(&cfg);
    const char *cfg_path = NULL;
    int verbose_cli = 0, check_only = 0, opt;
    while ((opt = getopt(argc, argv, "c:vth")) != -1) {
        if (opt == 'c') cfg_path = optarg;
        else if (opt == 'v') verbose_cli++;
        else if (opt == 't') check_only = 1;
        else { usage(argv[0]); return opt == 'h' ? 0 : 2; }
    }
    /* 設定の誤りは、ハードに触る前に全部まとめて出して止める（終了コード 78 = 再起動しない） */
    char *chk_text = NULL;
    size_t chk_len = 0;
    FILE *chk = open_memstream(&chk_text, &chk_len);
    int nerr = 0;
    if (cfg_path)
        nerr += cfg_load(&cfg, cfg_path, chk);
    else
        fprintf(chk, "warning: no config file (-c); using built-in defaults\n");
    if (verbose_cli)
        cfg.verbose = verbose_cli;
    nerr += cfg_validate(&cfg, chk);
    if (!nerr && cfg.radio == RADIO_DW3K)
        nerr += uwb_hw_precheck(&cfg, chk);
    fclose(chk);
    log_check_output(chk_text);
    free(chk_text);
    if (nerr) {
        log_err("config: %d error(s) in %s; not starting", nerr, cfg_path ? cfg_path : "(defaults)");
        return CFG_EXIT_CONFIG;
    }
    cfg_print(&cfg);
    if (check_only) {
        log_info("config: OK");
        return 0;
    }

    /* systemd（Type=notify）への通知。systemd の外では何もしない */
    if (sdn_init() < 0)
        log_warn("systemd: unsupported NOTIFY_SOCKET format, notifications are off");
    const uint64_t wd_ms = sdn_watchdog_usec() / 1000;
    if (wd_ms)
        log_info("systemd: watchdog %llu ms (notify every %llu ms)", (unsigned long long)wd_ms,
                 (unsigned long long)(wd_ms / 2));

    app_t app = { .cfg = &cfg };
    app.rep.node_type = (uint8_t)cfg.node_type;
    app.rep.node_id = (uint8_t)cfg.node_id;
    if (udp_open(&app) < 0)
        return 1;

    radio_t *radio = cfg.radio == RADIO_FAKE ? radio_fake_open(&cfg) : radio_dw3k_open(&cfg);
    if (!radio)
        return 1;

    sigset_t mask;
    sigemptyset(&mask);
    sigaddset(&mask, SIGINT);
    sigaddset(&mask, SIGTERM);
    sigprocmask(SIG_BLOCK, &mask, NULL);
    int sfd = signalfd(-1, &mask, SFD_CLOEXEC);
    if (sfd < 0) {
        log_err("signalfd: %s", strerror(errno));
        return 1;
    }

    struct pollfd pfd[2] = { { .fd = radio->ops->fd(radio), .events = POLLIN },
                             { .fd = sfd, .events = POLLIN } };
    uint64_t next_stats = now_ms() + (uint64_t)cfg.stats_interval_s * 1000;
    /* ウォッチドッグは、このメインループの中からだけ通知する（別スレッドにしない）。
     * ループが固まれば通知が止まり、systemd がプロセスを止めて再起動する */
    uint64_t next_wd = now_ms();
    sdn_sendf("READY=1\nSTATUS=receiving (node %s/%d)", cfg.node_type == NODE_REF ? "ref" : "tag", cfg.node_id);
    radio_rx_t rx;
    int running = 1, exit_code = 0;
    while (running) {
        /* IRQのエッジを取りこぼしても止まらないよう、最大10msで起きて状態を確認する */
        int timeout = 10;
        if (app.rep.n) {
            int64_t left = (int64_t)(app.batch_start_ms + (uint64_t)cfg.flush_timeout_ms) - (int64_t)now_ms();
            if (left < timeout)
                timeout = left < 0 ? 0 : (int)left;
        }
        int pr = poll(pfd, 2, timeout);
        if (pr < 0 && errno != EINTR) {
            log_err("poll: %s", strerror(errno));
            exit_code = 1;
            break;
        }
        if (pfd[1].revents & POLLIN) {
            running = 0;
            continue;
        }
        /* 受信できるものを全部処理する（レベル割り込みなので、空になるまで読む） */
        for (int k = 0; k < 32; k++) {
            int r = radio->ops->poll_rx(radio, &rx);
            if (r <= 0) {
                if (r < 0)
                    log_warn("radio error");
                break;
            }
            on_frame(&app, &rx);
        }
        uint64_t t = now_ms();
        if (app.rep.n && t >= app.batch_start_ms + (uint64_t)cfg.flush_timeout_ms)
            flush(&app);
        if (wd_ms && t >= next_wd) {
            sdn_send("WATCHDOG=1");
            next_wd = t + wd_ms / 2;
        }
        if (cfg.stats_interval_s > 0 && t >= next_stats) {
            radio_stats_t *s = &radio->stats;
            log_info("stats: frames=%u anchor=%u other=%u bad=%u | reports=%u send_err=%u overflow=%u | "
                     "radio ok=%u err=%u to=%u",
                     app.frames, app.anchor_frames, app.other_frames, app.bad_frames, app.reports, app.send_err,
                     app.overflow, s->rx_ok, s->rx_err, s->rx_timeout);
            sdn_sendf("STATUS=frames=%u anchor=%u reports=%u send_err=%u", app.frames, app.anchor_frames,
                      app.reports, app.send_err);
            next_stats = t + (uint64_t)cfg.stats_interval_s * 1000;
        }
    }
    sdn_send("STOPPING=1");
    flush(&app);
    log_notice("exit: frames=%u reports=%u", app.frames, app.reports);
    radio->ops->close(radio);
    close(app.sock);
    sdn_close();
    return exit_code;
}
