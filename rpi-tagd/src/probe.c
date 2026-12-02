/* uwb-probe: Stamp UWB の立ち上げ・試験用ツール
 *
 *   uwb-probe [-c 設定] id            リセットして DEV_ID を読むだけ（ドライバを使わない配線確認）
 *   uwb-probe [-c 設定] init          ドライバで初期化・PHY設定まで行い、OTP値・校正結果を表示
 *   uwb-probe [-c 設定] rx [秒]        受信したフレームを表示し、Anchorごとの受信数をまとめる
 *   uwb-probe [-c 設定] check [秒] [Anchor数]
 *                                     実機を受け取った日の自己診断。配線・チップ・初期化・IRQ・
 *                                     受信（レート・電力・マスター・スロット・クロック）を順に調べて PASS/WARN/FAIL を出す
 *   uwb-probe [-c 設定] tx [Hz] [回数] [anchor_id]
 *                                     Anchorパケット（マスター）を遅延送信で定期的に送る
 *                                     （Tab5のファーム開発時に、RPiを仮のAnchorにする）
 */
#include <getopt.h>
#include <math.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "check_eval.h"
#include "config.h"
#include "dw3k.h"
#include "dw3k_regs.h"
#include "gpio.h"
#include "report.h"
#include "spi.h"
#include "uwb_hw.h"

static volatile sig_atomic_t g_stop = 0;
static void on_sig(int s) { (void)s; g_stop = 1; }

static double now_s(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + ts.tv_nsec * 1e-9;
}

static uint32_t le32(const uint8_t *b) { return b[0] | b[1] << 8 | b[2] << 16 | (uint32_t)b[3] << 24; }

/* ---- id: ドライバなしで DEV_ID を読む ---------------------------------- */
static int cmd_id(const cfg_t *cfg)
{
    gpio_line_t rst = { .fd = -1 }, irq;
    spi_dev_t spi;
    if (spi_open(&spi, cfg->spi_dev, cfg->spi_slow_hz) < 0)
        return 1;
    if (uwb_reset_pulse(&rst, cfg, "uwb-probe-rst") < 0)
        return 1;
    if (gpio_open_input(&irq, cfg->gpio_chip, (unsigned)cfg->pin_irq, "uwb-probe-irq") < 0)
        return 1;
    /* リセットのあと、チップが起動して DEV_ID を返すまで待つ（実機で約 12〜13ms） */
    uint32_t first_id;
    int wait_us = uwb_wait_dev_id(&spi, 100, &first_id);
    if (wait_us >= 0)
        printf("chip ready %.1f ms after reset\n", wait_us / 1000.0);
    else
        printf("chip not ready 100 ms after reset (last DEV_ID 0x%08x)\n", first_id);
    uint8_t id[4] = { 0 }, h_short[1] = { 0x00 }, h_full[2] = { 0x40, 0x00 };
    int ok = 1;
    for (int t = 0; t < 3; t++) {
        spi_read(&spi, h_short, 1, id, 4);
        uint32_t a = le32(id);
        spi_read(&spi, h_full, 2, id, 4);
        uint32_t b = le32(id);
        printf("DEV_ID: short=0x%08x full=0x%08x  RSTn=%d IRQ=%d\n", a, b, gpio_get(&rst), gpio_get(&irq));
        if ((a >> 16) != 0xDECA || a != b)
            ok = 0;
        usleep(10000);
    }
    if (ok)
        printf("OK: DW3000-family chip detected\n");
    else
        printf("ERROR: cannot read 0xDECAxxxx -> check the wiring (MOSI/MISO/CLK/CS), the power, spi_dev and that SPI is enabled\n"
               "       0x00000000 = MISO not connected or no power / 0xffffffff = MISO floating or wrong CS\n");
    spi_close(&spi);
    gpio_close(&rst);
    gpio_close(&irq);
    return ok ? 0 : 1;
}

/* ---- init ---------------------------------------------------------------- */
static int open_configured(uwb_hw_t *h, const cfg_t *cfg)
{
    if (uwb_hw_open(h, cfg) < 0 || uwb_hw_configure(h) < 0) {
        uwb_hw_close(h);
        return -1;
    }
    return 0;
}

static int cmd_init(const cfg_t *cfg)
{
    uwb_hw_t h = { 0 };
    if (open_configured(&h, cfg) < 0) {
        printf("ERROR: initialization failed\n");
        return 1;
    }
    uwb_hw_print_info(&h);
    uint32_t ss = dw3k_sys_state(&h.dw);
    printf("SYS_STATE=0x%08x (PMSC=0x%02x)  SYS_STATUS=0x%012llx\n", ss, (ss >> 16) & 0xFF,
           (unsigned long long)dw3k_status(&h.dw));
    uint32_t t0 = dw3k_sys_time_hi(&h.dw);
    usleep(100000);
    uint32_t t1 = dw3k_sys_time_hi(&h.dw);
    double hz = (double)(uint32_t)(t1 - t0) * 256.0 / 0.1;
    printf("system time rate: %.4g tick/s (expected 6.39e10 when the PLL is running)\n", hz);
    printf("OK: initialized and PHY configured (ch%d, code %d)\n", cfg->channel, cfg->preamble_code);
    uwb_hw_close(&h);
    return 0;
}

/* ---- rx ------------------------------------------------------------------ */
static int cmd_rx(const cfg_t *cfg, double dur)
{
    uwb_hw_t h = { 0 };
    if (open_configured(&h, cfg) < 0)
        return 1;
    dw3k_clear_status(&h.dw, DW3K_ST_ALL_RX);
    dw3k_rx_enable(&h.dw);
    unsigned cnt[256] = { 0 }, other = 0, errs = 0, total = 0;
    double fp_sum[256] = { 0 };
    double t0 = now_s();
    uint8_t buf[128];
    while (!g_stop && (dur <= 0 || now_s() - t0 < dur)) {
        uint64_t ts;
        dw3k_diag_t dg;
        int n = dw3k_rx_read(&h.dw, buf, sizeof buf, &ts, &dg);
        if (n == 0) {
            usleep(200);
            continue;
        }
        if (n < 0) {
            errs++;
            continue;
        }
        dw3k_rx_enable(&h.dw);
        total++;
        if (n >= 9 + 11 + 2 && buf[9] == 0x01) {
            uint8_t aid = buf[9 + 2], seq = buf[9 + 3], fl = buf[9 + 9];
            cnt[aid]++;
            fp_sum[aid] += dg.fp_pwr;
            printf("%9.3f  anchor=%u seq=%3u%s ts=%010llx  fp=%6.1f rx=%6.1f dBm  len=%d\n", now_s() - t0, aid, seq,
                   (fl & 1) ? "(M)" : "   ", (unsigned long long)ts, dg.fp_pwr, dg.rx_pwr, n);
        } else {
            other++;
            printf("%9.3f  other frame len=%d ts=%010llx fp=%.1f dBm\n", now_s() - t0, n, (unsigned long long)ts,
                   dg.fp_pwr);
        }
    }
    double el = now_s() - t0;
    printf("\n--- %.1f s: received %u (non-anchor %u), receive errors %u ---\n", el, total, other, errs);
    for (int i = 0; i < 256; i++)
        if (cnt[i])
            printf("  Anchor %d: %u frames (%.1f Hz), mean first-path power %.1f dBm\n", i, cnt[i], cnt[i] / el,
                   fp_sum[i] / cnt[i]);
    uwb_hw_close(&h);
    return 0;
}

/* ---- check: 自己診断 -------------------------------------------------------- */
static uint32_t raw_dev_id(const cfg_t *cfg, int *stable)
{
    gpio_line_t rst = { .fd = -1 };
    spi_dev_t spi;
    if (spi_open(&spi, cfg->spi_dev, cfg->spi_slow_hz) < 0)
        return 0;
    if (uwb_reset_pulse(&rst, cfg, "uwb-probe-rst") < 0) {
        spi_close(&spi);
        return 0;
    }
    gpio_close(&rst);   /* 入力に戻してから解放する（RSTn を Low のまま残さない） */
    uint32_t dummy;
    uwb_wait_dev_id(&spi, 100, &dummy);
    uint8_t id[4] = { 0 }, h_short[1] = { 0x00 }, h_full[2] = { 0x40, 0x00 };
    uint32_t first = 0;
    *stable = 1;
    for (int t = 0; t < 5; t++) {
        spi_read(&spi, h_short, 1, id, 4);
        uint32_t a = le32(id);
        spi_read(&spi, h_full, 2, id, 4);
        uint32_t b = le32(id);
        if (t == 0)
            first = a;
        if (a != first || b != first)
            *stable = 0;
    }
    spi_close(&spi);
    return first;
}

static int cmd_check(const cfg_t *cfg, double dur, int expect)
{
    chk_t *c = calloc(1, sizeof *c);
    chk_init(c, expect, 4.0);
    FILE *o = stdout;
    printf("\n== 1. SPI / wiring ==\n");
    int stable = 0;
    uint32_t id = raw_dev_id(cfg, &stable);
    if ((id >> 16) != 0xDECA) {
        chk_line(c, o, CHK_FAIL, "DEV_ID 0x%08x (expected 0xDECAxxxx)", id);
        printf("       -> 0x00000000: MISO open or no power / 0xffffffff: MISO floating or wrong CS (spi_dev=%s)\n",
               cfg->spi_dev);
        printf("\nRESULT: FAIL (stopped at step 1)\n");
        free(c);
        return 1;
    }
    chk_line(c, o, CHK_PASS, "DEV_ID 0x%08x read over SPI", id);
    chk_line(c, o, stable ? CHK_PASS : CHK_WARN, "DEV_ID stable over 10 reads%s",
             stable ? "" : " -> lower spi_slow_hz or shorten the wires");
    unsigned model = (id >> 8) & 0xFF;
    chk_line(c, o, model == 0x03 ? CHK_PASS : CHK_WARN, "Model 0x%02x ver %u rev %u%s", model, (id >> 4) & 0xF, id & 0xF,
             dw3k_is_qm33(id) ? " (QM33 / DW3720 register map)"
             : model == 0x03  ? " (DW3000 register map)"
                              : " (unknown: note this value, the driver may need a change)");

    printf("\n== 2. Init / calibration ==\n");
    uwb_hw_t h = { 0 };
    if (uwb_hw_open(&h, cfg) < 0) {
        chk_line(c, o, CHK_FAIL, "Driver init failed (see the message above)");
        printf("       -> PLL / PGF failures usually mean power supply ripple. RSTn pin = GPIO%d\n", cfg->pin_rst);
        printf("\nRESULT: FAIL (stopped at step 2)\n");
        free(c);
        return 1;
    }
    chk_line(c, o, CHK_PASS, "Driver init (chip ready %.1f ms after reset)", h.reset_wait_us / 1000.0);
    if (uwb_hw_configure(&h) < 0) {
        chk_line(c, o, CHK_FAIL, "PHY configure failed (ch%d code %d)", cfg->channel, cfg->preamble_code);
        uwb_hw_close(&h);
        free(c);
        printf("\nRESULT: FAIL (stopped at step 2)\n");
        return 1;
    }
    /* PGF（受信機）の校正は uwb_hw_configure() の中で行うので、値はここで出す */
    chk_line(c, o, CHK_PASS, "PHY configured (ch%d, code %d, 6.8 Mbps, PLL lock, PGF calibration RESI=0x%08x RESQ=0x%08x)",
             cfg->channel, cfg->preamble_code, h.dw.pgf_resi, h.dw.pgf_resq);
    chk_line(c, o, h.dw.otp_ldo_lo && h.dw.otp_bias ? CHK_PASS : CHK_WARN, "OTP LDO/BIAS trim %s",
             h.dw.otp_ldo_lo && h.dw.otp_bias ? "present" : "missing (defaults used)");
    chk_line(c, o, h.dw.otp_xtal ? CHK_PASS : CHK_WARN, "OTP crystal trim 0x%02x%s", h.dw.otp_xtal,
             h.dw.otp_xtal ? "" : " (missing, default 0x2E used: clock offset may be larger)");
    double t0 = now_s();
    uint32_t s0 = dw3k_sys_time_hi(&h.dw);
    usleep(500000);
    uint32_t s1 = dw3k_sys_time_hi(&h.dw);
    double t1 = now_s();
    double rate = (double)(uint32_t)(s1 - s0) * 256.0 / (t1 - t0);
    double ppm = (rate / DW3K_TICK_HZ - 1.0) * 1e6;
    chk_line(c, o, fabs(ppm) < 200 ? CHK_PASS : fabs(ppm) < 2000 ? CHK_WARN : CHK_FAIL,
             "System clock %.5g tick/s (%+.0f ppm vs 6.38976e10, host timing included)", rate, ppm);

    printf("\n== 3. IRQ pin (GPIO%d) ==\n", cfg->pin_irq);
    dw3k_set_irq_mask(&h.dw, DW3K_ST_RXFCG | DW3K_ST_RX_ERR);
    dw3k_clear_status(&h.dw, DW3K_ST_ALL_RX);
    usleep(1000);
    int idle = gpio_get(&h.irq);
    chk_line(c, o, idle == 0 ? CHK_PASS : CHK_WARN, "IRQ idle level %d (expected 0)", idle);

    printf("\n== 4. Receiving anchors for %.0f s ==\n", dur);
    dw3k_rx_enable(&h.dw);
    unsigned frames = 0, irq_hi = 0, irq_seen = 0;   /* irq_seen: IRQ のレベルを見られたフレーム */
    uint8_t buf[160];
    double r0 = now_s();
    while (!g_stop && now_s() - r0 < dur) {
        /* 先に状態を読み、受信完了（RXFCG）が立っているときだけ IRQ のレベルを見る。
         * 逆の順番だと、IRQ を読んでから状態を読むまでの間に届いたフレームを「IRQ が Low」と数えてしまう */
        int lvl = (dw3k_status(&h.dw) & DW3K_ST_RXFCG) ? gpio_get(&h.irq) : -1;
        uint64_t ts;
        dw3k_diag_t dg;
        int n = dw3k_rx_read(&h.dw, buf, sizeof buf, &ts, &dg);
        if (n == 0) {
            usleep(200);
            continue;
        }
        dw3k_rx_enable(&h.dw);
        if (n < 0) {
            chk_add_error(c);
            continue;
        }
        frames++;
        /* 1回目の状態の読み出しのあとに届いたフレームは IRQ を見ていない（lvl = -1）ので、割合に入れない */
        irq_seen += lvl >= 0;
        irq_hi += lvl == 1;
        if (n >= 9 + 11 + 2)
            chk_add(c, ts, dg.fp_pwr, dg.rx_pwr, buf + 9, (size_t)(n - 9 - 2));
        else
            c->other++;
    }
    double el = now_s() - r0;
    if (irq_seen)
        chk_line(c, o, irq_hi >= irq_seen * 9 / 10 ? CHK_PASS : irq_hi ? CHK_WARN : CHK_FAIL,
                 "IRQ was high for %u / %u received frames%s", irq_hi, irq_seen,
                 irq_hi ? "" : " -> IRQ pin not connected or wrong pin_irq (uwb-tagd needs it)");
    chk_report(c, el, o);
    uwb_hw_close(&h);

    printf("\nRESULT: %s  (PASS %d, WARN %d, FAIL %d)\n", c->n_fail ? "FAIL" : c->n_warn ? "PASS with warnings" : "PASS",
           c->n_pass, c->n_warn, c->n_fail);
    int rc = c->n_fail ? 1 : 0;
    free(c);
    return rc;
}

/* ---- tx ------------------------------------------------------------------ */
static int cmd_tx(const cfg_t *cfg, double hz, long count, int anchor_id)
{
    uwb_hw_t h = { 0 };
    if (open_configured(&h, cfg) < 0)
        return 1;
    const uint64_t period = (uint64_t)llround(DW3K_TICK_HZ / hz);
    uint64_t at = ((uint64_t)dw3k_sys_time_hi(&h.dw) << 8) + (uint64_t)(0.005 * DW3K_TICK_HZ);
    long sent = 0, late = 0;
    double t_next = now_s();
    for (long k = 0; !g_stop && (count <= 0 || k < count); k++) {
        at &= DW3K_TS_MASK;
        uint64_t tx_ts = ((at & ~(uint64_t)(DW3K_DX_RES - 1)) + cfg->tx_ant_delay) & DW3K_TS_MASK;
        /* 802.15.4 ヘッダ（FCS はチップが付ける）＋ Anchorパケット（受信記録なし） */
        uint8_t f[9 + 11];
        f[0] = 0x41; f[1] = 0x88; f[2] = (uint8_t)k;
        f[3] = 0xE2; f[4] = 0xC0; f[5] = 0xFF; f[6] = 0xFF;
        f[7] = (uint8_t)(0x1000 + anchor_id); f[8] = (uint8_t)((0x1000 + anchor_id) >> 8);
        uint8_t *p = f + 9;
        p[0] = TYPE_ANCHOR; p[1] = 1; p[2] = (uint8_t)anchor_id; p[3] = (uint8_t)k;
        for (int i = 0; i < 5; i++)
            p[4 + i] = (uint8_t)(tx_ts >> (8 * i));
        p[9] = ANCHOR_FLAG_MASTER; p[10] = 0;
        dw3k_tx_prepare(&h.dw, f, sizeof f);
        int r = dw3k_tx_delayed(&h.dw, at);
        if (r == DW3K_ERR_TX_LATE) {
            late++;
            at = ((uint64_t)dw3k_sys_time_hi(&h.dw) << 8) + (uint64_t)(0.005 * DW3K_TICK_HZ);   /* 再同期 */
            continue;
        }
        uint64_t got = 0;
        for (int i = 0; i < 2000 && !dw3k_tx_done(&h.dw, &got); i++)
            usleep(50);
        sent++;
        if (sent <= 5 || sent % 100 == 0)
            printf("sent %ld: seq=%u tx_ts=%010llx (embedded value %010llx)\n", sent, (unsigned)(uint8_t)k,
                   (unsigned long long)got, (unsigned long long)tx_ts);
        at += period;
        t_next += 1.0 / hz;
        double w = t_next - now_s() - 0.002;   /* 送信時刻の約2ms前に次を準備する */
        if (w > 0)
            usleep((useconds_t)(w * 1e6));
    }
    printf("sent %ld, late %ld\n", sent, late);
    uwb_hw_close(&h);
    return 0;
}

static void usage(void)
{
    fprintf(stderr, "usage: uwb-probe [-c config-file] id | init | check [seconds] [anchors] | rx [seconds] | tx [Hz] [count] [anchor_id]\n");
}

int main(int argc, char **argv)
{
    cfg_t cfg;
    cfg_defaults(&cfg);
    int opt;
    int nerr = 0;
    while ((opt = getopt(argc, argv, "c:h")) != -1) {
        if (opt == 'c') {
            nerr += cfg_load(&cfg, optarg, stderr);
        } else {
            usage();
            return opt == 'h' ? 0 : 2;
        }
    }
    /* ピン番号を間違えたまま HAT の他の信号（HALT など）を動かさないよう、ハードに触る前に止める */
    cfg_t chk = cfg;
    chk.radio = RADIO_DW3K;   /* uwb-probe は radio = fake の設定でも実機を使うので、ピンも必ず調べる */
    nerr += cfg_validate(&chk, stderr);
    if (!nerr)
        nerr += uwb_hw_precheck(&cfg, stderr);
    if (nerr) {
        fprintf(stderr, "config: %d error(s); not touching the hardware\n", nerr);
        return CFG_EXIT_CONFIG;
    }
    const char *cmd = optind < argc ? argv[optind] : "id";
    signal(SIGINT, on_sig);
    signal(SIGTERM, on_sig);
    cfg_print(&cfg);
    if (!strcmp(cmd, "id"))
        return cmd_id(&cfg);
    if (!strcmp(cmd, "init"))
        return cmd_init(&cfg);
    if (!strcmp(cmd, "check"))
        return cmd_check(&cfg, optind + 1 < argc ? atof(argv[optind + 1]) : 10.0,
                         optind + 2 < argc ? atoi(argv[optind + 2]) : 4);
    if (!strcmp(cmd, "rx"))
        return cmd_rx(&cfg, optind + 1 < argc ? atof(argv[optind + 1]) : 0);
    if (!strcmp(cmd, "tx"))
        return cmd_tx(&cfg, optind + 1 < argc ? atof(argv[optind + 1]) : 20.0,
                      optind + 2 < argc ? atol(argv[optind + 2]) : 0, optind + 3 < argc ? atoi(argv[optind + 3]) : 0);
    usage();
    return 2;
}
