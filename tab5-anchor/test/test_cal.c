/* 校正の計算（main/anchor_cal.c の解く部分）のテスト。 make -C test cal */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>

#include "anchor_cal.h"

static int fails;
#define CHECK(c, ...) do { if (c) printf("  ok   "); else { printf("  FAIL "); fails++; } printf(__VA_ARGS__); printf("\n"); } while (0)

static anchor_cal_t cal;

/* 距離を直接入れる: 測った距離 = (1+s)×|i−j|×間隔 + δ_i + δ_j + 雑音 */
static void fill(int n_anchors, const float *delta, float scale, float noise, int n, int skip_i, int skip_j)
{
    anchor_cal_reset(&cal);
    srand(5);
    for (int i = 0; i < n_anchors; i++)
        for (int j = i + 1; j < n_anchors; j++) {
            if (i == skip_i && j == skip_j)
                continue;
            const int p = anchor_cal_pair(i, j);
            for (int k = 0; k < n; k++) {
                const float r = ((float)rand() / RAND_MAX - 0.5f) * 2.0f * noise;
                cal.samples[p][k] = (1.0f + scale) * (float)(j - i) * 1.0f + delta[i] + delta[j] + r;
            }
            cal.count[p] = (uint16_t)n;
            cal.next[p] = (uint16_t)(n % CAL_SAMPLES);
            cal.total[p] = (uint32_t)n;
        }
}

int main(void)
{
    printf("[組み合わせの番号]\n");
    int seen[CAL_PAIRS] = { 0 }, ok = 1;
    for (int i = 0; i < CAL_IDS; i++)
        for (int j = 0; j < CAL_IDS; j++) {
            if (i == j) { ok &= anchor_cal_pair(i, j) < 0; continue; }
            int p = anchor_cal_pair(i, j);
            ok &= p >= 0 && p < CAL_PAIRS && p == anchor_cal_pair(j, i);
            if (i < j) seen[p]++;
            int a, b;
            anchor_cal_pair_ids(p, &a, &b);
            ok &= a == (i < j ? i : j) && b == (i < j ? j : i);
        }
    for (int p = 0; p < CAL_PAIRS; p++) ok &= seen[p] == 1;
    CHECK(ok, "15 通りの組み合わせが 0〜14 に 1 対 1 で対応する");

    const float d4[4] = { 0.028f, -0.019f, 0.047f, 0.0f };
    cal_solution_t s;

    printf("[4台: δ と目盛りのずれ s を同時に求める]\n");
    fill(4, d4, 0.001f, 0.003f, 200, -1, -1);
    anchor_cal_solve(&cal, 1.0f, 100, &s);
    float e0 = 0;
    for (int k = 0; k < 4; k++) e0 = fmaxf(e0, fabsf(s.delta_m[k] - d4[k]));
    CHECK(s.status == CAL_OK && s.scale_valid, "解けた（6 組、s も求めた）");
    CHECK(e0 < 0.0015f, "δ の誤差 %.2f mm（< 1.5 mm）", e0 * 1000);
    CHECK(fabsf(s.scale - 0.001f) < 0.0005f, "s = %.4f%%（真値 0.1%%）", s.scale * 100);
    CHECK(s.max_resid_m < 0.004f, "残りの最大 %.2f mm", s.max_resid_m * 1000);
    CHECK(fabsf(anchor_cal_delta_to_ticks(0.04690f) - 10.0f) < 0.05f, "47 mm ≒ 10 tick");

    printf("[3台: δ だけ求める（s は求めない）]\n");
    fill(3, d4, 0.0f, 0.002f, 200, -1, -1);
    anchor_cal_solve(&cal, 1.0f, 100, &s);
    e0 = 0;
    for (int k = 0; k < 3; k++) e0 = fmaxf(e0, fabsf(s.delta_m[k] - d4[k]));
    CHECK(s.status == CAL_OK && !s.scale_valid && e0 < 0.0015f, "解けた、s なし、δ の誤差 %.2f mm", e0 * 1000);

    printf("[分けられないとき]\n");
    fill(2, d4, 0.0f, 0.002f, 200, -1, -1);
    anchor_cal_solve(&cal, 1.0f, 100, &s);
    CHECK(s.status == CAL_NOT_SEPARABLE, "2台だけでは δ を分けられない（A0 との合計だけ）");
    fill(3, d4, 0.0f, 0.002f, 200, 1, 2);
    anchor_cal_solve(&cal, 1.0f, 100, &s);
    CHECK(s.status == CAL_NOT_SEPARABLE, "A1–A2 が無い 3 台でも分けられない");

    printf("[集めている途中]\n");
    fill(4, d4, 0.0f, 0.002f, 30, -1, -1);
    anchor_cal_solve(&cal, 1.0f, 100, &s);
    CHECK(s.status == CAL_COLLECTING, "必要数（100）に届かない間は COLLECTING");
    anchor_cal_reset(&cal);
    anchor_cal_solve(&cal, 1.0f, 100, &s);
    CHECK(s.status == CAL_NO_DATA, "何もないときは NO_DATA");

    printf("[外れたリンクは残りに出る]\n");
    fill(4, d4, 0.0f, 0.002f, 200, -1, -1);
    {
        const int p = anchor_cal_pair(1, 3);       /* A1–A3 だけ 40 cm 長く出る（遮り・反射のような、アンテナ遅延で説明できない誤差） */
        for (int k = 0; k < 200; k++) cal.samples[p][k] += 0.40f;
    }
    anchor_cal_solve(&cal, 1.0f, 100, &s);
    CHECK(s.max_resid_m > 0.08f, "最大の残り %.1f cm（リンクの異常が見える）", s.max_resid_m * 100);

    printf("[設定に使ってよいかの検査]\n");
    {
        cal_pair_stat_t st[CAL_PAIRS];
        fill(4, d4, 0.0f, 0.002f, 200, -1, -1);
        for (int i = 0; i < 4; i++) for (int j = i + 1; j < 4; j++) anchor_cal_pair_stat(&cal, i, j, &st[anchor_cal_pair(i, j)]);
        anchor_cal_solve(&cal, 1.0f, 100, &s);
        CHECK(anchor_cal_check(st, &s, CAL_MAX_RESID_M, CAL_MAX_DRIFT_M) == CAL_CHECK_OK, "きれいなデータは OK（残り %.1f mm）", s.max_resid_m * 1000);
        CHECK(s.dof == 1, "4 台は余った式が 1 つある（dof %d）", s.dof);
        /* 実機で見えた程度の、向き・位置による 2〜3 cm のばらつきは、許す */
        for (int k = 0; k < 200; k++) {
            cal.samples[anchor_cal_pair(0, 1)][k] += 0.020f;
            cal.samples[anchor_cal_pair(2, 3)][k] -= 0.020f;
            cal.samples[anchor_cal_pair(1, 2)][k] += 0.010f;
        }
        for (int i = 0; i < 4; i++) for (int j = i + 1; j < 4; j++) anchor_cal_pair_stat(&cal, i, j, &st[anchor_cal_pair(i, j)]);
        anchor_cal_solve(&cal, 1.0f, 100, &s);
        CHECK(anchor_cal_check(st, &s, CAL_MAX_RESID_M, CAL_MAX_DRIFT_M) == CAL_CHECK_OK,
              "2 cm 程度のばらつきは READY のまま（残り %.1f mm、許容 %.0f mm）", s.max_resid_m * 1000, CAL_MAX_RESID_M * 1000);
        fill(4, d4, 0.0f, 0.002f, 200, -1, -1);
        for (int i = 0; i < 4; i++) for (int j = i + 1; j < 4; j++) anchor_cal_pair_stat(&cal, i, j, &st[anchor_cal_pair(i, j)]);
        anchor_cal_solve(&cal, 1.0f, 100, &s);
        /* 3 台では、当てはまりを検査できない（残りが必ず 0）ので、READY にしない */
        fill(3, d4, 0.0f, 0.002f, 200, -1, -1);
        for (int i = 0; i < 3; i++) for (int j = i + 1; j < 3; j++) anchor_cal_pair_stat(&cal, i, j, &st[anchor_cal_pair(i, j)]);
        anchor_cal_solve(&cal, 1.0f, 100, &s);
        CHECK(s.status == CAL_OK && s.dof == 0 && anchor_cal_check(st, &s, CAL_MAX_RESID_M, CAL_MAX_DRIFT_M) == CAL_CHECK_NO_REDUNDANCY,
              "3 台は解けても、余った式がなく READY にならない（dof %d）", s.dof);
        fill(4, d4, 0.0f, 0.002f, 200, -1, -1);
        for (int i = 0; i < 4; i++) for (int j = i + 1; j < 4; j++) anchor_cal_pair_stat(&cal, i, j, &st[anchor_cal_pair(i, j)]);
        anchor_cal_solve(&cal, 1.0f, 100, &s);
        /* 1 つのリンクが 40 cm 外れる → 当てはまりが悪い */
        const int p = anchor_cal_pair(1, 3);
        for (int k = 0; k < 200; k++) cal.samples[p][k] += 0.40f;
        for (int i = 0; i < 4; i++) for (int j = i + 1; j < 4; j++) anchor_cal_pair_stat(&cal, i, j, &st[anchor_cal_pair(i, j)]);
        anchor_cal_solve(&cal, 1.0f, 100, &s);
        CHECK(anchor_cal_check(st, &s, CAL_MAX_RESID_M, CAL_MAX_DRIFT_M) == CAL_CHECK_RESIDUAL, "1 リンクが 40 cm 外れると RESIDUAL");
        /* 途中で 45 cm の段差（実機の A2–A3 のように）→ 不安定 */
        fill(4, d4, 0.0f, 0.002f, 200, -1, -1);
        const int q = anchor_cal_pair(2, 3);
        for (int k = 100; k < 200; k++) cal.samples[q][k] += 0.045f;
        for (int i = 0; i < 4; i++) for (int j = i + 1; j < 4; j++) anchor_cal_pair_stat(&cal, i, j, &st[anchor_cal_pair(i, j)]);
        anchor_cal_solve(&cal, 1.0f, 100, &s);
        CHECK(st[q].drift_m > 0.03f, "段差があると drift が大きくなる（%.1f cm）", st[q].drift_m * 100);
        CHECK(anchor_cal_check(st, &s, 0.1f, CAL_MAX_DRIFT_M) == CAL_CHECK_UNSTABLE, "段差があると UNSTABLE");
        anchor_cal_reset(&cal);
        anchor_cal_solve(&cal, 1.0f, 100, &s);
        CHECK(anchor_cal_check(st, &s, CAL_MAX_RESID_M, CAL_MAX_DRIFT_M) == CAL_CHECK_NOT_READY, "解けていなければ NOT_READY");
    }

    printf("[間隔 0.5 m]\n");
    {
        anchor_cal_reset(&cal);
        for (int i = 0; i < 4; i++) for (int j = i + 1; j < 4; j++) {
            const int p = anchor_cal_pair(i, j);
            for (int k = 0; k < 200; k++) cal.samples[p][k] = (float)(j - i) * 0.5f + d4[i] + d4[j];
            cal.count[p] = 200; cal.total[p] = 200;
        }
        anchor_cal_solve(&cal, 0.5f, 100, &s);
        e0 = 0; for (int k = 0; k < 4; k++) e0 = fmaxf(e0, fabsf(s.delta_m[k] - d4[k]));
        CHECK(s.status == CAL_OK && e0 < 0.0005f, "間隔を変えても解ける（誤差 %.2f mm）", e0 * 1000);
    }
    printf("\n%s: %d 件失敗\n", fails ? "NG" : "OK", fails);
    return fails ? 1 : 0;
}
