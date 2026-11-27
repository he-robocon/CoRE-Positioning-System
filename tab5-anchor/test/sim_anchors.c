/* Anchor ファームのコア（anchor_core.c）を、ホストPC上で複数台同時に動かすシミュレーション
 *
 * - Anchor 4台は、それぞれ本物の anchor_core.c と uwbdrv（dw3k.c）を動かす。チップはモック（mock_chip）
 * - 各チップに独立したクロック（オフセット・ppmずれ）を持たせ、電波は距離/光速で届ける
 * - Tag 1台と基準点 1台は受信だけを行い、uwb-tagd と同じ形式の UDP 報告ログ（raw.log）を書き出す
 *   → simulator/run_sim.py --replay / --calibrate でそのまま処理できる
 * - 途中でマスター（Anchor 0）を止めて、引き継ぎと復帰も確認する
 *
 *   make -C tab5-anchor/test && ./tab5-anchor/test/sim_anchors out_dir
 */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "anchor_core.h"
#include "dw3k.h"
#include "dw3k_regs.h"
#include "mock_chip.h"
#include "report.h"

#define C_LIGHT 299792458.0
#define N_ANCHOR 4
#define N_RX 2              /* 0: Tag 1, 1: 基準点 100 */
#define SIM_END 30.0
#define MASTER_OFF_T 12.0   /* Anchor 0 を止める時刻 */
#define MASTER_ON_T 20.0    /* Anchor 0 を再開する時刻 */

typedef struct {
    double offset_s, ppm;
} clk_t;

static long double local_ticks(const clk_t *c, double t)
{
    return ((long double)t * (1.0L + c->ppm * 1e-6L) + c->offset_s) * (long double)DW3K_TICK_HZ;
}
static double true_time(const clk_t *c, long double ticks)
{
    return (double)((ticks / (long double)DW3K_TICK_HZ - c->offset_s) / (1.0L + c->ppm * 1e-6L));
}

typedef struct {
    int id;
    double pos[3];
    clk_t clk;
    mock_chip_t chip;
    dw3k_t dw;
    anchor_t core;
    bool alive, rx_on;
    double wake;
    long double tick_base;   /* 40bit の一周を表現するための基準（ローカル時刻の上位） */
    uint32_t emitted;
    double last_emit;        /* 最後に送信した真の時刻 */
    double phys_tx, phys_rx;       /* アンテナの本当の遅延 [tick]（チップに設定した値とのずれが、距離の誤差になる） */
    double cfg_delay;              /* チップ・ファームに設定するアンテナ遅延 [tick]（送信・受信とも同じ値） */
    double deaf_from, deaf_until;  /* 送信の予約から送信が終わるまでは受信できない（実機と同じ） */
} sim_anchor_t;

typedef struct {
    int node_type, node_id;
    double pos[3];
    clk_t clk;
    report_t rep;
    uint32_t recs;
} sim_rx_t;

typedef struct {
    double t;
    int dst;                /* 0..N_ANCHOR-1: Anchor、N_ANCHOR..: 受信ノード */
    uint8_t frame[128];
    int len;
} air_ev_t;

static double g_t;
static sim_anchor_t A[N_ANCHOR];
static sim_rx_t R[N_RX];
static air_ev_t Q[4096];
static int nq;
static FILE *g_log, *g_tx_csv;

static double dist(const double *a, const double *b)
{
    return sqrt((a[0] - b[0]) * (a[0] - b[0]) + (a[1] - b[1]) * (a[1] - b[1]) + (a[2] - b[2]) * (a[2] - b[2]));
}

static uint64_t ticks40(long double t) { return (uint64_t)llroundl(t) & DW3K_TS_MASK; }

/* ---- チップのフック ---- */
static sim_anchor_t *of(mock_chip_t *m) { return (sim_anchor_t *)m->user; }

static void hook_read(mock_chip_t *m, uint16_t reg)
{
    if (reg == DW3K_SYS_TIME) {
        uint64_t t = ticks40(local_ticks(&of(m)->clk, g_t));
        uint32_t hi = (uint32_t)(t >> 8);
        for (int i = 0; i < 4; i++)
            m->mem[0][0x1C + i] = (uint8_t)(hi >> (8 * i));
    }
}

static void push_ev(double t, int dst, const uint8_t *f, int len)
{
    if (nq >= (int)(sizeof Q / sizeof Q[0]))
        return;
    Q[nq].t = t;
    Q[nq].dst = dst;
    memcpy(Q[nq].frame, f, (size_t)len);
    Q[nq].len = len;
    nq++;
}

static void hook_fast(mock_chip_t *m, uint8_t cmd)
{
    sim_anchor_t *a = of(m);
    if (cmd == DW3K_CMD_RX)
        a->rx_on = true;
    else if (cmd == DW3K_CMD_TXRXOFF)
        a->rx_on = false;
    else if (cmd == DW3K_CMD_DTX) {
        a->rx_on = false;
        uint64_t dx = (mock_get(m, m->r_dx_time, 4) << 8) & ~(uint64_t)0x1FF;
        long double now = local_ticks(&a->clk, g_t);
        /* ローカル時刻（40bitで一周する）を、現在時刻の近くに展開する */
        long double base = now - (long double)(ticks40(now));
        long double l_dx = base + (long double)dx;
        if (l_dx < now - (long double)(1ull << 39))
            l_dx += (long double)(1ull << 40);
        if (l_dx <= now) {   /* 間に合わなかった */
            uint64_t st = mock_get(m, DW3K_SYS_STATUS, 6) | DW3K_ST_HPDWARN;
            for (int i = 0; i < 6; i++)
                m->mem[0][0x44 + i] = (uint8_t)(st >> (8 * i));
            return;
        }
        /* アンテナから出る時刻 = 遅延送信の時刻 + アンテナの本当の遅延（チップが記録する送信時刻は、設定値を足した方） */
        double t_e = true_time(&a->clk, l_dx + a->phys_tx);
        int flen = (int)(mock_get(m, m->r_tx_fctrl, 2) & 0x3FF);
        uint8_t f[128];
        memcpy(f, &m->mem[0x14][0], (size_t)(flen - 2));
        uint16_t fcs = crc16_kermit(f, (size_t)(flen - 2));
        f[flen - 2] = (uint8_t)fcs;
        f[flen - 1] = (uint8_t)(fcs >> 8);
        for (int j = 0; j < N_ANCHOR; j++)
            if (j != (int)(a - A))
                push_ev(t_e + dist(a->pos, A[j].pos) / C_LIGHT, j, f, flen);
        for (int r = 0; r < N_RX; r++)
            push_ev(t_e + dist(a->pos, R[r].pos) / C_LIGHT, N_ANCHOR + r, f, flen);
        a->emitted++;
        a->last_emit = t_e;
        /* 実機は送信予約（送信の lead 前）から送信完了まで受信を止めている。モックの送信完了は
         * すぐ返るので、ここで受信できない時間を決める（フレームの長さ: プリアンブル128 + SFD + PHR + データ ≒ 0.25ms） */
        a->deaf_from = g_t;
        a->deaf_until = t_e + 0.00025;
        fprintf(g_tx_csv, "%d,%.9f,%u\n", a->id, t_e, f[9 + 3]);
    }
}

/* ---- 受信 ---- */
static void deliver_anchor(sim_anchor_t *a, const air_ev_t *e)
{
    if (e->t >= a->deaf_from && e->t <= a->deaf_until)
        return;                       /* 自分の送信中（受信を止めている間）に届いた */
    mock_chip_t *m = &a->chip;
    if (!a->alive || !a->rx_on)
        return;
    uint64_t st = mock_get(m, DW3K_SYS_STATUS, 6);
    if (st & DW3K_ST_RXFCG)
        return;
    memcpy(&m->mem[0x12][0], e->frame, (size_t)e->len);
    /* 受信時刻 = アンテナに届いた時刻 + 本当の受信遅延 − チップに設定した受信遅延（チップが補正する分） */
    const double cfg_rx = (double)(mock_get(m, DW3K_CIA_CONF, 4) & 0xFFFF);
    uint64_t ts = ticks40(local_ticks(&a->clk, g_t) + (long double)(a->phys_rx - cfg_rx));
    for (int i = 0; i < 5; i++)
        m->mem[0][DW3K_SUB(m->r_rx_time) + i] = (uint8_t)(ts >> (8 * i));
    m->mem[0][0x4C] = (uint8_t)e->len;
    m->mem[0][0x4D] = 0;
    /* 診断値（受信電力の計算用、適当な値） */
    uint32_t vals[][2] = { { DW3K_IP_DIAG_1, 30000 }, { DW3K_IP_DIAG_2, 9000 }, { DW3K_IP_DIAG_3, 8000 },
                           { DW3K_IP_DIAG_4, 7000 }, { DW3K_IP_DIAG_12, 120 } };
    for (size_t k = 0; k < sizeof vals / sizeof vals[0]; k++)
        for (int i = 0; i < 4; i++)
            m->mem[DW3K_FILE(vals[k][0])][DW3K_SUB(vals[k][0]) + i] = (uint8_t)(vals[k][1] >> (8 * i));
    st |= DW3K_ST_RXFCG | DW3K_ST_CIADONE | DW3K_ST_RXFR;
    for (int i = 0; i < 6; i++)
        m->mem[0][0x44 + i] = (uint8_t)(st >> (8 * i));
    a->rx_on = false;
    a->wake = g_t;   /* IRQ */
}

static void flush_rx(sim_rx_t *r)
{
    if (!r->rep.n)
        return;
    uint8_t buf[REPORT_MAX_BYTES];
    size_t n = report_encode(&r->rep, 0, buf, sizeof buf);
    double ts = g_t + 0.005;
    uint16_t len = (uint16_t)n;
    fwrite(&ts, sizeof ts, 1, g_log);
    fwrite(&len, sizeof len, 1, g_log);
    fwrite(buf, 1, n, g_log);
    r->rep.udp_seq++;
    report_reset(&r->rep);
}

static void deliver_rx(sim_rx_t *r, const air_ev_t *e)
{
    radio_rx_t rx = { 0 };
    rx.rx_ts = ticks40(local_ticks(&r->clk, g_t));
    rx.fp_pwr = -80.0f;
    rx.rx_pwr = -79.0f;
    rx.cir_q = radio_cir_q(rx.fp_pwr, rx.rx_pwr);
    rx.len = (uint16_t)e->len;
    memcpy(rx.frame, e->frame, (size_t)e->len);
    const uint8_t *pl;
    size_t plen;
    int aid, master;
    if (frame_payload(&rx, 1, &pl, &plen, &aid, &master) != 1)
        return;
    if (master)
        flush_rx(r);
    report_add(&r->rep, &rx, pl, plen);
    r->recs++;
}

/* ---- 位置（Tag は 10秒ごとに3か所を移動） ---- */
static const double tag_pts[3][2] = { { 3.0, 2.0 }, { 8.5, 5.5 }, { 6.0, 1.0 } };

int main(int argc, char **argv)
{
    const char *out = argc > 1 ? argv[1] : ".";
    char path[512];
    snprintf(path, sizeof path, "%s/anchors_raw.log", out);
    g_log = fopen(path, "wb");
    snprintf(path, sizeof path, "%s/anchors_tx.csv", out);
    g_tx_csv = fopen(path, "w");
    if (!g_log || !g_tx_csv) {
        perror(out);
        return 1;
    }
    fprintf(g_tx_csv, "anchor,t_emit,seq\n");
    srand(7);
    /* SIM_LINE=1: 校正の配置（A0 を 0 m として、1 m ごとに一直線）。アンテナの本当の遅延が Anchor ごとに違う。
     * SIM_CFG_DELTAS="6,-4,10,0": ファームに設定する遅延を 16385 + 各値にする（校正の結果を入れたあとの確認用） */
    const bool line = getenv("SIM_LINE") && atoi(getenv("SIM_LINE"));
    const double line_x[N_ANCHOR] = { 6, -4, 10, 0 };      /* 本当の遅延の、16385 からのずれ [tick]（送信・受信とも）。1 tick ≒ 4.69 mm */
    const double apos_field[N_ANCHOR][3] = { { -0.3, -0.3, 1.5 }, { 12.3, -0.3, 1.5 }, { 12.3, 8.3, 1.5 }, { -0.3, 8.3, 1.5 } };
    const double apos_line[N_ANCHOR][3] = { { 0, 0, 0 }, { 1, 0, 0 }, { 2, 0, 0 }, { 3, 0, 0 } };
    const double (*apos)[3] = line ? apos_line : apos_field;
    double cfg_d[N_ANCHOR] = { 0 };
    if (getenv("SIM_CFG_DELTAS"))
        sscanf(getenv("SIM_CFG_DELTAS"), "%lf,%lf,%lf,%lf", &cfg_d[0], &cfg_d[1], &cfg_d[2], &cfg_d[3]);
    for (int i = 0; i < N_ANCHOR; i++) {
        sim_anchor_t *a = &A[i];
        a->id = i;
        memcpy(a->pos, apos[i], sizeof a->pos);
        a->phys_tx = a->phys_rx = 16385.0 + (line ? line_x[i] : 0.0);
        a->cfg_delay = 16385.0 + cfg_d[i];
        a->clk.offset_s = 0.5 + 3.0 * i + (rand() % 1000) * 1e-3;
        a->clk.ppm = ((rand() % 4001) - 2000) * 0.01;   /* ±20ppm */
        mock_init_qm33(&a->chip);   /* 実機の Stamp UWB は QM33120 */
        a->chip.user = a;
        a->chip.external_air = true;
        a->chip.hook_before_read = hook_read;
        a->chip.hook_fast = hook_fast;
        a->alive = true;
        a->wake = 0.01 * (i + 1) + 0.0123 * i;   /* 起動時刻をずらす */
    }
    R[0] = (sim_rx_t){ .node_type = 0, .node_id = 1, .pos = { tag_pts[0][0], tag_pts[0][1], 0.60 },
                       .clk = { 7.25, 13.7 } };
    R[1] = (sim_rx_t){ .node_type = 1, .node_id = 100, .pos = { -0.3, 4.0, 1.0 }, .clk = { 2.5, -8.1 } };
    for (int r = 0; r < N_RX; r++) {
        R[r].rep.node_type = (uint8_t)R[r].node_type;
        R[r].rep.node_id = (uint8_t)R[r].node_id;
    }
    /* 別のシステムのフレーム（PAN ID が違う）を 5 秒に Anchor 1 へ入れる。中身は「ID 5 のマスターの Anchor パケット」
     * そっくりにしてある。PAN ID を見ていないと、これを Anchor として受け入れて動作が乱れる
     * （2026-11-24 実機で、PAN ID 0xD209 の別システムのフレームを毎秒約 1 回受信していた） */
    {
        uint8_t f[40] = { 0x41, 0x88, 9, 0x09, 0xD2, 0xFF, 0xFF, 0x00, 0x10,
                          0x01, 1, 5, 99, 0, 0, 0, 0, 0, 0x01, 0 };
        int flen = 9 + 11 + 2;
        uint16_t fcs = crc16_kermit(f, (size_t)(flen - 2));
        f[flen - 2] = (uint8_t)fcs;
        f[flen - 1] = (uint8_t)(fcs >> 8);
        push_ev(5.0, 1, f, flen);
    }
    bool started[N_ANCHOR] = { false };
    int tag_seg = 0;
    bool master_off_done = line, master_on_done = line;   /* 校正の配置では、マスターを止めない */
    /* 画面・ログの「同期」表示（st.synced）が正しいか: スレーブが同期と判定されている時間の割合。
     * マスターを止めている間と、再開後 2 秒は数えない */
    double sync_t[N_ANCHOR] = { 0 }, sync_ok[N_ANCHOR] = { 0 }, last_poll[N_ANCHOR] = { 0 };
    bool last_synced[N_ANCHOR] = { false };
    /* Anchor 0 の再起動後、Anchor 1 のパケットを最初に受信するまでの時間。
     * SIM_COLLIDE=1 なら、Anchor 0 の最初の送信（起動の 10ms 後）が Anchor 1（その時のマスター）の送信と
     * 重なる時刻に再起動する（2台のマスターがお互いの送信中に受信を止めていて聞こえない状況） */
    const bool collide = getenv("SIM_COLLIDE") && atoi(getenv("SIM_COLLIDE"));
    double first_rx_after_restart = -1;

    while (g_t < SIM_END) {
        /* 次のイベント */
        double tn = 1e9;
        for (int i = 0; i < N_ANCHOR; i++)
            if (A[i].alive && A[i].wake < tn)
                tn = A[i].wake;
        int qi = -1;
        for (int k = 0; k < nq; k++)
            if (Q[k].t < tn) {
                tn = Q[k].t;
                qi = k;
            }
        double t_ctl = !master_off_done ? MASTER_OFF_T : (!master_on_done ? MASTER_ON_T : 1e9);
        double t_seg = (tag_seg + 1) * 10.0;
        if (t_ctl < tn) {
            g_t = t_ctl;
            if (!master_off_done) {
                A[0].alive = false;
                A[0].rx_on = false;
                master_off_done = true;
                printf("[%.3f] Anchor 0 を停止\n", g_t);
            } else {
                A[0].alive = true;
                started[0] = false;        /* 再起動扱い */
                A[0].wake = g_t;
                if (collide) {
                    double t = A[1].last_emit - 0.010;
                    while (t < g_t)
                        t += 0.05;
                    A[0].wake = t;
                }
                master_on_done = true;
                printf("[%.3f] Anchor 0 を再開\n", g_t);
            }
            continue;
        }
        if (t_seg < tn && tag_seg < 2) {
            g_t = t_seg;
            tag_seg++;
            R[0].pos[0] = tag_pts[tag_seg][0];
            R[0].pos[1] = tag_pts[tag_seg][1];
            continue;
        }
        g_t = tn;
        if (qi >= 0) {
            air_ev_t e = Q[qi];
            Q[qi] = Q[--nq];
            if (e.dst < N_ANCHOR)
                deliver_anchor(&A[e.dst], &e);
            else
                deliver_rx(&R[e.dst - N_ANCHOR], &e);
            continue;
        }
        for (int i = 0; i < N_ANCHOR; i++) {
            sim_anchor_t *a = &A[i];
            if (!a->alive || a->wake > g_t)
                continue;
            if (!started[i]) {
                mock_init_qm33(&a->chip);   /* 実機の Stamp UWB は QM33120 */
                a->chip.user = a;
                a->chip.external_air = true;
                a->chip.hook_before_read = hook_read;
                a->chip.hook_fast = hook_fast;
                dw3k_hal_t hal = { .ctx = &a->chip, .xfer = mock_xfer, .set_fast = mock_set_fast,
                                   .delay_us = mock_delay_us };
                if (dw3k_init(&a->dw, &hal) != DW3K_OK)
                    return 2;
                dw3k_config_t c = DW3K_CONFIG_DEFAULT;
                dw3k_configure(&a->dw, &c);
                dw3k_set_antenna_delay(&a->dw, (uint16_t)a->cfg_delay, (uint16_t)a->cfg_delay);
                anchor_cfg_t ac = ANCHOR_CFG_DEFAULT;
                ac.anchor_id = (uint8_t)i;
                ac.tx_ant_delay = (uint16_t)a->cfg_delay;
                anchor_init(&a->core, &a->dw, &ac);
                started[i] = true;
            }
            bool counted = i > 0 && last_poll[i] > 3.0 && (last_poll[i] < MASTER_OFF_T || last_poll[i] > MASTER_ON_T + 2.0);
            if (counted) {
                sync_t[i] += g_t - last_poll[i];
                if (last_synced[i])
                    sync_ok[i] += g_t - last_poll[i];
            }
            uint32_t us = anchor_poll(&a->core);
            if (i == 0 && master_on_done && first_rx_after_restart < 0 && a->core.st.rx_anchor[1] > 0)
                first_rx_after_restart = g_t - MASTER_ON_T;
            last_poll[i] = g_t;
            last_synced[i] = a->core.st.synced;
            a->wake = g_t + us * 1e-6;
        }
    }
    for (int r = 0; r < N_RX; r++)
        flush_rx(&R[r]);
    /* 画面に出すタイムスタンプの確認用: 送信時刻の誤差と、各 Anchor を最後に受信してからの経過 [ms] */
    snprintf(path, sizeof path, "%s/diag.txt", out);
    FILE *fd = fopen(path, "w");
    for (int i = 0; i < N_ANCHOR; i++) {
        const anchor_stats_t *s = &A[i].core.st;
        fprintf(fd, "%d %d", i, (int)s->tx_ts_err);
        for (int j = 0; j < N_ANCHOR; j++) {
            double age_ms = j == i || !s->rx_anchor[j] ? -1.0 : (double)anchor_ts_diff(s->now_ts, s->rx_ts[j]) / DW3K_TICK_HZ * 1e3;
            fprintf(fd, " %.3f", age_ms);
        }
        fprintf(fd, "\n");
    }
    fclose(fd);
    /* 校正の結果（各 Anchor が自分で集めた距離から解いたもの）と、ペアごとの距離の統計 */
    snprintf(path, sizeof path, "%s/cal.txt", out);
    FILE *fc = fopen(path, "w");
    for (int i = 0; i < N_ANCHOR; i++) {
        cal_solution_t sol;
        anchor_cal_solve(&A[i].core.cal, 1.0f, 100, &sol);
        fprintf(fc, "solution %d %d %d %d %.6f %.6f %.6f %.6f %.6f %.6f %.6f\n", i, sol.status, sol.n_pairs, sol.scale_valid,
                sol.scale, sol.delta_m[0], sol.delta_m[1], sol.delta_m[2], sol.delta_m[3], sol.max_resid_m, 0.0);
        for (int p = 0; p < N_ANCHOR; p++)
            for (int q = p + 1; q < N_ANCHOR; q++) {
                cal_pair_stat_t st;
                anchor_cal_pair_stat(&A[i].core.cal, p, q, &st);
                const double truth = sqrt(pow(A[p].pos[0] - A[q].pos[0], 2) + pow(A[p].pos[1] - A[q].pos[1], 2) + pow(A[p].pos[2] - A[q].pos[2], 2));
                fprintf(fc, "pair %d %d %d %d %.6f %.6f %.6f %.6f\n", i, p, q, st.n, st.median_m, st.sd_m, st.drift_m, truth);
            }
    }
    fclose(fc);
    snprintf(path, sizeof path, "%s/foreign.txt", out);
    FILE *ff = fopen(path, "w");
    fprintf(ff, "%u %u %d\n", A[1].core.st.rx_anchor[5], A[1].core.st.rx_other, A[1].core.master_id);
    fclose(ff);
    snprintf(path, sizeof path, "%s/restart_rx.txt", out);
    FILE *fr = fopen(path, "w");
    fprintf(fr, "%.6f\n", first_rx_after_restart);
    fclose(fr);
    printf("Anchor 0 の再起動から Anchor 1 を受信するまで: %.3f 秒%s\n", first_rx_after_restart,
           collide ? "（送信が重なる時刻に再起動）" : "");
    snprintf(path, sizeof path, "%s/sync_display.txt", out);
    FILE *fs = fopen(path, "w");
    for (int i = 1; i < N_ANCHOR; i++)
        fprintf(fs, "%d %.6f\n", i, sync_t[i] > 0 ? sync_ok[i] / sync_t[i] : 0.0);
    fclose(fs);
    fclose(g_log);
    fclose(g_tx_csv);

    printf("\n--- %.0f 秒間のシミュレーション結果 ---\n", SIM_END);
    for (int i = 0; i < N_ANCHOR; i++) {
        anchor_stats_t *s = &A[i].core.st;
        printf("Anchor %d: 送信 %u（完了 %u、遅れ %u、見送り %u、完了せず %u）、受信 %u、マスター交代 %u、最終: %s master=%d\n", i,
               A[i].emitted, s->tx_ok, s->tx_late, s->tx_skipped, s->tx_nodone, s->rx_ok, s->master_changes,
               A[i].core.is_master ? "MASTER" : "slave", A[i].core.master_id);
    }
    for (int r = 0; r < N_RX; r++)
        printf("受信ノード %s%d: 受信記録 %u\n", R[r].node_type ? "基準点" : "Tag", R[r].node_id, R[r].recs);
    /* 評価用: Tag のクロック（ローカル時刻→真の時刻の変換）と位置 */
    snprintf(path, sizeof path, "%s/anchors_truth.txt", out);
    FILE *f = fopen(path, "w");
    fprintf(f, "tag_offset_s %.12f\ntag_ppm %.6f\n", R[0].clk.offset_s, R[0].clk.ppm);
    for (int k = 0; k < 3; k++)
        fprintf(f, "seg %d %.1f %.1f %.3f %.3f 0.60\n", k, k * 10.0, (k + 1) * 10.0, tag_pts[k][0], tag_pts[k][1]);
    for (int i = 0; i < N_ANCHOR; i++)
        fprintf(f, "anchor %d %.3f %.3f %.3f\n", i, A[i].pos[0], A[i].pos[1], A[i].pos[2]);
    fclose(f);
    return 0;
}
