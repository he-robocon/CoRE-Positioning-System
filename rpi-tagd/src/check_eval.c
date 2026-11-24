#include "check_eval.h"

#include <math.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>

#define TS_MASK 0xFFFFFFFFFFull
#define TICK_HZ 63897600000.0

static int64_t ts_diff(uint64_t a, uint64_t b)
{
    int64_t d = (int64_t)((a - b) & TS_MASK);
    if (d >= (int64_t)(1ull << 39))
        d -= (int64_t)(1ull << 40);
    return d;
}

static uint64_t u40(const uint8_t *p)
{
    uint64_t v = 0;
    for (int i = 4; i >= 0; i--)
        v = v << 8 | p[i];
    return v;
}

static int cmp_f(const void *a, const void *b)
{
    float x = *(const float *)a, y = *(const float *)b;
    return (x > y) - (x < y);
}

static float median(float *v, unsigned n)
{
    if (!n)
        return NAN;
    qsort(v, n, sizeof *v, cmp_f);
    return n % 2 ? v[n / 2] : 0.5f * (v[n / 2 - 1] + v[n / 2]);
}

void chk_init(chk_t *c, int expect_anchors, double slot_ms)
{
    memset(c, 0, sizeof *c);
    c->expect_anchors = expect_anchors;
    c->slot_ms = slot_ms;
    for (int i = 0; i < CHK_MAX_ANCHORS; i++)
        c->a[i].cfg_ver = -1;
}

void chk_add_error(chk_t *c) { c->errors++; }

void chk_add(chk_t *c, uint64_t rx_ts, float fp, float rx, const uint8_t *p, size_t len)
{
    if (len < 11 || p[0] != 0x01 || p[2] >= CHK_MAX_ANCHORS || len < 11u + 7u * p[10]) {
        c->other++;
        return;
    }
    int id = p[2];
    chk_anchor_t *a = &c->a[id];
    uint64_t tx = u40(p + 4);
    int master = p[9] & 0x01;
    a->frames++;
    a->rx_sum += rx;
    a->fp_sum += fp;
    a->diff_sum += rx - fp;
    a->nrx_sum += p[10];
    if (a->cfg_ver >= 0 && a->cfg_ver != p[1])
        a->cfg_ver_changes++;
    a->cfg_ver = p[1];

    /* クロック比：Anchorの送信間隔 / このRPiでの受信間隔 */
    if (a->has_prev) {
        int64_t dT = ts_diff(tx, a->prev_tx), dt = ts_diff(rx_ts, a->prev_rx);
        if (dT > 0 && dt > 0 && dt < (int64_t)(0.5 * TICK_HZ) && a->n_ppm < CHK_MAX_SAMPLES)
            a->ppm[a->n_ppm++] = (float)(((double)dT / (double)dt - 1.0) * 1e6);
    }
    a->has_prev = 1;
    a->prev_rx = rx_ts;
    a->prev_tx = tx;

    if (master) {
        a->master_frames++;
        c->has_master = 1;
        c->last_master_id = id;
        c->last_master_rx = rx_ts;
    } else if (c->has_master) {
        /* スロット：直前のマスター受信からの遅れ（同じスーパーフレーム内だけ） */
        int64_t d = ts_diff(rx_ts, c->last_master_rx);
        double us = d / TICK_HZ * 1e6;
        double expect = (id - c->last_master_id) * c->slot_ms * 1000.0;
        if (d > 0 && us < 50000.0 && a->n_slot < CHK_MAX_SAMPLES)
            a->slot_us[a->n_slot++] = (float)(us - expect);
    }
}

void chk_line(chk_t *c, FILE *out, int level, const char *fmt, ...)
{
    static const char *tag[] = { "[PASS]", "[WARN]", "[FAIL]" };
    fprintf(out, "%s ", tag[level]);
    va_list ap;
    va_start(ap, fmt);
    vfprintf(out, fmt, ap);
    va_end(ap);
    fputc('\n', out);
    if (level == CHK_PASS)
        c->n_pass++;
    else if (level == CHK_WARN)
        c->n_warn++;
    else
        c->n_fail++;
}

int chk_report(chk_t *c, double dur, FILE *out)
{
    int seen = 0, masters = 0, ver = -1, ver_mismatch = 0;
    unsigned total = 0;
    for (int i = 0; i < CHK_MAX_ANCHORS; i++) {
        chk_anchor_t *a = &c->a[i];
        if (!a->frames)
            continue;
        seen++;
        total += a->frames;
        if (a->master_frames > a->frames / 2)
            masters++;
        if (ver < 0)
            ver = a->cfg_ver;
        else if (a->cfg_ver != ver)
            ver_mismatch = 1;
    }
    int fail0 = c->n_fail;

    chk_line(c, out, seen >= c->expect_anchors ? CHK_PASS : (seen ? CHK_FAIL : CHK_FAIL),
             "Anchor seen: %d / %d expected", seen, c->expect_anchors);
    if (!seen) {
        fprintf(out, "       -> No anchor packets. Check that the anchors are on and use the same channel / preamble code.\n");
        return c->n_fail - fail0;
    }
    double err_ratio = (double)c->errors / (double)(total + c->errors);
    chk_line(c, out, err_ratio < 0.02 ? CHK_PASS : err_ratio < 0.10 ? CHK_WARN : CHK_FAIL,
             "RX errors: %u (%.1f %% of frames)", c->errors, err_ratio * 100);
    chk_line(c, out, masters == 1 ? CHK_PASS : CHK_FAIL, "Master: %d anchor(s) send the MASTER flag (expected 1)", masters);
    chk_line(c, out, ver_mismatch ? CHK_WARN : CHK_PASS, "cfg_ver: %s (%d)", ver_mismatch ? "differs between anchors" : "same on all anchors", ver);

    fprintf(out, "\n  anchor   rate     rx_pwr   fp_pwr  rx-fp   n_rx   clock      slot error\n");
    for (int i = 0; i < CHK_MAX_ANCHORS; i++) {
        chk_anchor_t *a = &c->a[i];
        if (!a->frames)
            continue;
        double hz = a->frames / dur;
        double rxp = a->rx_sum / a->frames, fpp = a->fp_sum / a->frames, diff = a->diff_sum / a->frames;
        double nrx = (double)a->nrx_sum / a->frames;
        float ppm = median(a->ppm, a->n_ppm);
        float slot = a->master_frames > a->frames / 2 ? 0.0f : median(a->slot_us, a->n_slot);
        fprintf(out, "  A%-2d    %5.1f Hz  %6.1f   %6.1f  %5.1f   %4.1f  %+6.1f ppm  %s%+.2f us\n", i, hz, rxp, fpp,
                diff, nrx, ppm, a->master_frames > a->frames / 2 ? "(master) " : "", slot);
    }
    fputc('\n', out);

    for (int i = 0; i < CHK_MAX_ANCHORS; i++) {
        chk_anchor_t *a = &c->a[i];
        if (!a->frames)
            continue;
        double hz = a->frames / dur;
        chk_line(c, out, hz >= 18.0 ? CHK_PASS : hz >= 10.0 ? CHK_WARN : CHK_FAIL, "A%d rate %.1f Hz (expected 20)", i, hz);
        double rxp = a->rx_sum / a->frames, diff = a->diff_sum / a->frames;
        chk_line(c, out, rxp > -105 && rxp < -40 ? CHK_PASS : CHK_WARN,
                 "A%d rx power %.1f dBm (plausible: -105 .. -40)%s", i, rxp,
                 rxp > -105 && rxp < -40 ? "" : " -> check the power formula / TX power");
        chk_line(c, out, diff <= 6.0 ? CHK_PASS : CHK_WARN, "A%d rx-fp %.1f dB (line of sight: <= 6)%s", i, diff,
                 diff <= 6.0 ? "" : " -> blocked path, or fp_pwr formula");
        float ppm = median(a->ppm, a->n_ppm);
        if (a->n_ppm)
            chk_line(c, out, fabsf(ppm) < 40 ? CHK_PASS : fabsf(ppm) < 100 ? CHK_WARN : CHK_FAIL,
                     "A%d clock offset %+.1f ppm vs this RPi (crystals: within +-40)", i, ppm);
        double nrx = (double)a->nrx_sum / a->frames;
        chk_line(c, out, nrx >= seen - 1 - 0.3 ? CHK_PASS : CHK_WARN,
                 "A%d hears %.1f other anchors per packet (expected %d)%s", i, nrx, seen - 1,
                 nrx >= seen - 1 - 0.3 ? "" : " -> anchor-to-anchor link weak (DS-TWR calibration needs it)");
        if (a->master_frames <= a->frames / 2) {
            float s = median(a->slot_us, a->n_slot);
            if (a->n_slot)
                chk_line(c, out, fabsf(s) < 5 ? CHK_PASS : fabsf(s) < 100 ? CHK_WARN : CHK_FAIL,
                         "A%d slot timing error %+.2f us (expected 0, slot %.0f ms x ID)", i, s, c->slot_ms);
            else
                chk_line(c, out, CHK_WARN, "A%d slot timing: no master frame seen before it", i);
        }
    }
    return c->n_fail - fail0;
}
