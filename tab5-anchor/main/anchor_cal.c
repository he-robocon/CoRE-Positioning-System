#include "anchor_cal.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

#include "dw3k.h"

#define C_LIGHT    299792458.0
#define MAX_ROUND  (0.2 * DW3K_TICK_HZ)     /* 往復が 0.2 秒を超えたものは使わない（calib.py と同じ） */
#define WINDOW     (2.0 * DW3K_TICK_HZ)     /* 同じ seq でも、2 秒以上離れたパケットは別物 */

static int64_t ts_diff(uint64_t a, uint64_t b)
{
    int64_t d = (int64_t)((a - b) & DW3K_TS_MASK);
    return d >= (int64_t)(1ull << 39) ? d - (int64_t)(1ull << 40) : d;
}

void anchor_cal_reset(anchor_cal_t *c) { memset(c, 0, sizeof *c); }

int anchor_cal_pair(int i, int j)
{
    if (i == j || i < 0 || j < 0 || i >= CAL_IDS || j >= CAL_IDS)
        return -1;
    if (i > j) {
        int t = i; i = j; j = t;
    }
    /* (0,1)(0,2)...(0,5)(1,2)... の順 */
    return i * CAL_IDS - i * (i + 1) / 2 + (j - i - 1);
}

void anchor_cal_pair_ids(int p, int *i, int *j)
{
    for (int a = 0; a < CAL_IDS; a++)
        for (int b = a + 1; b < CAL_IDS; b++)
            if (anchor_cal_pair(a, b) == p) {
                *i = a;
                *j = b;
                return;
            }
    *i = *j = -1;
}

/* ID = id の、seq が同じ最近のパケット */
static const cal_pkt_t *find(const anchor_cal_t *c, int id, uint8_t seq, uint64_t now)
{
    for (int k = 1; k <= CAL_HIST; k++) {
        const cal_pkt_t *p = &c->hist[id][(c->head[id] + CAL_HIST - k) % CAL_HIST];
        if (p->valid && p->seq == seq && llabs(ts_diff(now, p->t_local)) < (int64_t)WINDOW)
            return p;
    }
    return NULL;
}

static const cal_rx_t *rx_of(const cal_pkt_t *p, int id)
{
    for (int k = 0; k < p->n; k++)
        if (p->rx[k].id == id)
            return &p->rx[k];
    return NULL;
}

static void add_sample(anchor_cal_t *c, int p, float d)
{
    c->samples[p][c->next[p]] = d;
    c->next[p] = (uint16_t)((c->next[p] + 1) % CAL_SAMPLES);
    if (c->count[p] < CAL_SAMPLES)
        c->count[p]++;
    c->total[p]++;
}

void anchor_cal_feed(anchor_cal_t *c, int id, uint8_t seq, uint64_t tx_ts, int n_rx, const cal_rx_t *rx, uint64_t now)
{
    if (id < 0 || id >= CAL_IDS)
        return;
    cal_pkt_t *pkt = &c->hist[id][c->head[id]];
    c->head[id] = (uint8_t)((c->head[id] + 1) % CAL_HIST);
    pkt->valid = true;
    pkt->seq = seq;
    pkt->tx_ts = tx_ts;
    pkt->t_local = now;
    pkt->n = (uint8_t)(n_rx > CAL_RX_MAX ? CAL_RX_MAX : n_rx);
    memcpy(pkt->rx, rx, sizeof(cal_rx_t) * pkt->n);

    /* pkt を「最後の R_j(i,n')」を含む j のパケットとみなして、成り立つ 3 往復の鎖を探す（calib.py の add と同じ） */
    const int j = id;
    for (int k = 0; k < pkt->n; k++) {
        const cal_rx_t *e_last = &pkt->rx[k];                 /* R_j(i,n') */
        const int i = e_last->id;
        if (i == j || i < 0 || i >= CAL_IDS)
            continue;
        const cal_pkt_t *pi2 = find(c, i, e_last->seq, now);   /* T_i[n']、R_i(j,m) を含む */
        if (!pi2)
            continue;
        const cal_rx_t *e_ij = rx_of(pi2, j);
        if (!e_ij)
            continue;
        const cal_pkt_t *pj1 = find(c, j, e_ij->seq, now);     /* T_j[m]、R_j(i,n) を含む */
        if (!pj1 || pj1 == pkt)
            continue;
        const cal_rx_t *e_ji = rx_of(pj1, i);
        if (!e_ji)
            continue;
        const cal_pkt_t *pi1 = find(c, i, e_ji->seq, now);     /* T_i[n] */
        if (!pi1 || pi1 == pi2)
            continue;
        const double round1 = (double)ts_diff(e_ij->rx_ts, pi1->tx_ts);
        const double reply1 = (double)ts_diff(pj1->tx_ts, e_ji->rx_ts);
        const double round2 = (double)ts_diff(e_last->rx_ts, pj1->tx_ts);
        const double reply2 = (double)ts_diff(pi2->tx_ts, e_ij->rx_ts);
        if (round1 <= 0 || reply1 <= 0 || round2 <= 0 || reply2 <= 0 || round1 > MAX_ROUND || round2 > MAX_ROUND)
            continue;
        const double tof = (round1 * round2 - reply1 * reply2) / (round1 + round2 + reply1 + reply2);   /* [tick] */
        const double d = tof / DW3K_TICK_HZ * C_LIGHT;
        if (d > 0 && d < 50)
            add_sample(c, anchor_cal_pair(i, j), (float)d);
    }
}

static int cmp_float(const void *a, const void *b)
{
    float x = *(const float *)a, y = *(const float *)b;
    return (x > y) - (x < y);
}

static float median_of(float *v, int n)
{
    qsort(v, (size_t)n, sizeof *v, cmp_float);
    return n % 2 ? v[n / 2] : 0.5f * (v[n / 2 - 1] + v[n / 2]);
}

void anchor_cal_pair_stat(const anchor_cal_t *c, int i, int j, cal_pair_stat_t *s)
{
    memset(s, 0, sizeof *s);
    const int p = anchor_cal_pair(i, j);
    if (p < 0 || c->count[p] == 0)
        return;
    const int n = c->count[p];
    float v[CAL_SAMPLES], t[CAL_SAMPLES];
    /* 時間順にそろえる（リングの一番古い位置から） */
    const int start = n < CAL_SAMPLES ? 0 : c->next[p];
    for (int k = 0; k < n; k++)
        v[k] = c->samples[p][(start + k) % CAL_SAMPLES];
    memcpy(t, v, sizeof(float) * (size_t)n);
    s->n = n;
    s->median_m = median_of(t, n);
    double sum = 0, sq = 0;
    for (int k = 0; k < n; k++) {
        sum += v[k];
        sq += (double)v[k] * v[k];
    }
    const double mean = sum / n;
    s->sd_m = (float)sqrt(fmax(0.0, sq / n - mean * mean));
    if (n >= 40) {
        float qmin = 1e9f, qmax = -1e9f;
        for (int q = 0; q < 4; q++) {
            const int a = n * q / 4, b = n * (q + 1) / 4;
            memcpy(t, v + a, sizeof(float) * (size_t)(b - a));
            const float m = median_of(t, b - a);
            if (m < qmin) qmin = m;
            if (m > qmax) qmax = m;
        }
        s->drift_m = qmax - qmin;
    }
}

int anchor_cal_check(const cal_pair_stat_t *stats, const cal_solution_t *sol, float max_resid_m, float max_drift_m)
{
    if (sol->status != CAL_OK)
        return CAL_CHECK_NOT_READY;
    if (sol->dof < 1)
        return CAL_CHECK_NO_REDUNDANCY;
    if (sol->max_resid_m > max_resid_m)
        return CAL_CHECK_RESIDUAL;
    for (int p = 0; p < CAL_PAIRS; p++)
        if ((sol->used_mask & (1u << p)) && stats[p].drift_m > max_drift_m)
            return CAL_CHECK_UNSTABLE;
    return CAL_CHECK_OK;
}

float anchor_cal_delta_to_ticks(float delta_m) { return (float)(delta_m / (C_LIGHT / DW3K_TICK_HZ)); }

/* 小さな連立方程式（正規方程式）を部分ピボットのガウス消去で解く。特異なら false */
static bool gauss(double A[8][8], double b[8], int n, double x[8])
{
    for (int c = 0; c < n; c++) {
        int piv = c;
        for (int r = c + 1; r < n; r++)
            if (fabs(A[r][c]) > fabs(A[piv][c]))
                piv = r;
        if (fabs(A[piv][c]) < 1e-9)
            return false;
        if (piv != c) {
            for (int k = 0; k < n; k++) { double t = A[c][k]; A[c][k] = A[piv][k]; A[piv][k] = t; }
            double t = b[c]; b[c] = b[piv]; b[piv] = t;
        }
        for (int r = c + 1; r < n; r++) {
            const double f = A[r][c] / A[c][c];
            for (int k = c; k < n; k++)
                A[r][k] -= f * A[c][k];
            b[r] -= f * b[c];
        }
    }
    for (int r = n - 1; r >= 0; r--) {
        double s = b[r];
        for (int k = r + 1; k < n; k++)
            s -= A[r][k] * x[k];
        x[r] = s / A[r][r];
    }
    return true;
}

void anchor_cal_solve(const anchor_cal_t *c, float spacing_m, int min_samples, cal_solution_t *out)
{
    memset(out, 0, sizeof *out);
    /* 使う組み合わせ: 距離が min_samples 以上ある */
    float y[CAL_PAIRS], D[CAL_PAIRS];
    int pi[CAL_PAIRS], pj[CAL_PAIRS], np = 0;
    bool any = false, partial = false;
    uint8_t present = 0;
    for (int p = 0; p < CAL_PAIRS; p++) {
        if (c->count[p] > 0)
            any = true;
        if (c->count[p] < min_samples) {
            partial |= c->count[p] > 0;
            continue;
        }
        int i, j;
        anchor_cal_pair_ids(p, &i, &j);
        cal_pair_stat_t st;
        anchor_cal_pair_stat(c, i, j, &st);
        y[np] = st.median_m;
        D[np] = (float)(j - i) * spacing_m;
        pi[np] = i;
        pj[np] = j;
        present |= (uint8_t)((1 << i) | (1 << j));
        np++;
    }
    out->n_pairs = np;
    if (np == 0) {
        out->status = any || partial ? CAL_COLLECTING : CAL_NO_DATA;
        return;
    }
    int idx[CAL_IDS], nu = 0;
    for (int k = 0; k < CAL_IDS; k++) {
        idx[k] = -1;
        if (present & (1 << k))
            idx[k] = nu++;
    }
    /* 目盛りのずれ s は、式の数が未知数（δ と s）より多いときだけ求める */
    const bool use_scale = np >= nu + 1;
    const int nx = nu + (use_scale ? 1 : 0);
    out->dof = np - nx;

    double N[8][8] = { { 0 } }, bvec[8] = { 0 }, x[8] = { 0 };
    for (int e = 0; e < np; e++) {
        double h[8] = { 0 };
        h[idx[pi[e]]] = 1;
        h[idx[pj[e]]] = 1;
        if (use_scale)
            h[nu] = D[e];
        const double r = (double)y[e] - D[e];
        for (int a = 0; a < nx; a++) {
            bvec[a] += h[a] * r;
            for (int b = 0; b < nx; b++)
                N[a][b] += h[a] * h[b];
        }
    }
    double Nc[8][8], bc[8];
    memcpy(Nc, N, sizeof N);
    memcpy(bc, bvec, sizeof bvec);
    if (!gauss(Nc, bc, nx, x)) {
        out->status = CAL_NOT_SEPARABLE;
        out->present = present;
        return;
    }
    out->status = CAL_OK;
    out->present = present;
    out->scale_valid = use_scale;
    out->scale = use_scale ? (float)x[nu] : 0.0f;
    for (int k = 0; k < CAL_IDS; k++)
        if (idx[k] >= 0)
            out->delta_m[k] = (float)x[idx[k]];
    for (int e = 0; e < np; e++) {
        const int p = anchor_cal_pair(pi[e], pj[e]);
        const double fit = (use_scale ? x[nu] * D[e] : 0.0) + x[idx[pi[e]]] + x[idx[pj[e]]];
        out->resid_m[p] = (float)((double)y[e] - D[e] - fit);
        out->used_mask |= (uint16_t)(1u << p);
        if (fabsf(out->resid_m[p]) > out->max_resid_m)
            out->max_resid_m = fabsf(out->resid_m[p]);
    }
}
