/* Anchor 同士の距離（DS-TWR）と、アンテナ遅延・距離の目盛りの校正（プラットフォームに依存しない）
 *
 * Anchor パケットには「自分の送信時刻」と「ほかの Anchor を受信した時刻」が入っているので、
 * 聞こえたパケットだけで、聞こえた Anchor 全員の組み合わせの距離を計算できる（simulator/uwbsim/calib.py の
 * AnchorTWR と同じ計算。サーバがやっていることを Tab5 の中でやる）。
 *
 *   測った距離 = (1 + 目盛りのずれ s) × 本当の距離 + δ_i + δ_j
 *   δ_i = 両端のアンテナ遅延の設定が足りない分（距離に換算）。プラスなら設定値が小さすぎる
 *
 * 校正は、4台を「A0 を 0 m として、1 m ごとに一直線に」並べて行う（A_i の位置 = i × 間隔）。
 * 本当の距離は |i − j| × 間隔。A0 との組み合わせだけでは δ0 と δ_k の合計しか分からず、
 * 分けるには A0 を含まない組み合わせ（A1–A2 など）の距離が要る。一直線に並べると、
 * 3台で δ を分けられ、4台で目盛りのずれ s も求められて、残りが誤差の検査になる。
 */
#pragma once
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define CAL_IDS     6      /* 扱う Anchor は ID 0〜5 */
#define CAL_PAIRS   15     /* 6 台の組み合わせ */
#define CAL_HIST    16     /* ID ごとに覚えるパケットの数（約 0.8 秒） */
#define CAL_SAMPLES 256    /* 組み合わせごとに覚える距離の数 */
#define CAL_RX_MAX  11     /* パケットに入る受信記録の最大数 */
#define CAL_MIN_SAMPLES 100 /* 解くのに必要な、組み合わせごとの距離の数（約 5 秒分） */

typedef struct {
    uint8_t  id, seq;
    uint64_t rx_ts;
} cal_rx_t;

typedef struct {
    bool     valid;
    uint8_t  seq, n;
    uint64_t tx_ts;
    uint64_t t_local;          /* 自分のチップ時刻で、このパケットを覚えた時刻（古いものを捨てる目安） */
    cal_rx_t rx[CAL_RX_MAX];
} cal_pkt_t;

typedef struct {
    cal_pkt_t hist[CAL_IDS][CAL_HIST];
    uint8_t   head[CAL_IDS];
    float     samples[CAL_PAIRS][CAL_SAMPLES];   /* 距離 [m] のリング */
    uint16_t  count[CAL_PAIRS], next[CAL_PAIRS];
    uint32_t  total[CAL_PAIRS];                  /* これまでに得た数 */
} anchor_cal_t;

void anchor_cal_reset(anchor_cal_t *c);          /* 集めた距離を捨てて、最初からやり直す */
int  anchor_cal_pair(int i, int j);              /* i≠j、どちらも CAL_IDS 未満 → 0〜14（順不同）。範囲外は -1 */
void anchor_cal_pair_ids(int p, int *i, int *j); /* 組み合わせの番号 → (i, j)、i < j */

/* パケット 1 つ（ID = id）を渡す。自分が送ったパケットも、受信したパケットも同じように渡す。
 * now は自分のチップ時刻 */
void anchor_cal_feed(anchor_cal_t *c, int id, uint8_t seq, uint64_t tx_ts, int n_rx, const cal_rx_t *rx, uint64_t now);

typedef struct {
    int   n;                    /* 距離の数（最大 CAL_SAMPLES） */
    float median_m, sd_m;
    float drift_m;              /* 時間変化: 時間順に 4 つに分けた中央値の、最大 − 最小（段差・ドリフトの目安） */
} cal_pair_stat_t;
void anchor_cal_pair_stat(const anchor_cal_t *c, int i, int j, cal_pair_stat_t *s);

enum {
    CAL_NO_DATA = 0,        /* 距離がまだ出ていない */
    CAL_COLLECTING,         /* 集めている途中（どの組み合わせも必要数に届いていない） */
    CAL_NOT_SEPARABLE,      /* 距離はあるが、δ を分けられない（2台だけ、など） */
    CAL_OK,
};

typedef struct {
    int     status;
    int     n_pairs;             /* 解に使った組み合わせの数 */
    uint8_t present;             /* bit i = Anchor i の δ を求めた */
    bool    scale_valid;         /* 目盛りのずれ s も求めた（4 台以上） */
    float   scale;               /* s（1 = 100%） */
    float   delta_m[CAL_IDS];    /* δ_i [m] */
    float   resid_m[CAL_PAIRS];  /* 組み合わせごとの残り（測った − 当てはめ）[m]。使わなかった組み合わせは 0 */
    uint16_t used_mask;          /* bit p = 組み合わせ p を解に使った */
    float   max_resid_m;
    int     dof;                 /* 余った式の数 = 使った組み合わせ − 未知数。0 のときは、当てはまりの検査が効かない（残りが必ず 0） */
} cal_solution_t;

/* 集めた距離（中央値）から δ と s を解く。間隔 spacing_m は、隣の Anchor との本当の距離（A_i の位置 = i × spacing） */
void anchor_cal_solve(const anchor_cal_t *c, float spacing_m, int min_samples, cal_solution_t *out);

/* 解を設定に使ってよいか。誤った校正で設定を壊さないための検査。
 * 余った式があり（4 台以上）、使った組み合わせの当てはめの残りが max_resid_m 以内で、
 * 時間変化（drift）も max_drift_m 以内なら OK */
enum {
    CAL_CHECK_OK = 0,
    CAL_CHECK_NOT_READY,       /* まだ解けていない（status が CAL_OK でない） */
    CAL_CHECK_RESIDUAL,        /* 当てはまりが悪い: 置いた位置の間違い、遮り・反射でリンクが外れている */
    CAL_CHECK_UNSTABLE,        /* 距離が時間で動いている（段差・ドリフト） */
    CAL_CHECK_NO_REDUNDANCY,   /* 式の数が未知数と同じ（3 台）。当てはまりを検査できないので、設定には使わない（4 台が要る） */
};
/* 基準は実機（2026-11-27）で決めた: 同じ 2 台でも、向き・位置で距離が 2〜3 cm 動く（アンテナの向きによる遅延の違いと、
 * アンテナの位置のずれ）ので、±3 mm は厳しすぎた。実機で現実的なのは ±1〜3 cm */
#define CAL_MAX_RESID_M 0.030f     /* 当てはめの残りの許容 */
#define CAL_MAX_DRIFT_M 0.025f     /* 時間変化の許容 */
#define CAL_ERR_GREEN_M 0.010f     /* 画面で誤差を緑にする範囲（真値との差） */
#define CAL_ERR_AMBER_M 0.030f     /* 黄色にする範囲。これを超えると赤 */
int anchor_cal_check(const cal_pair_stat_t *stats /* [CAL_PAIRS] */, const cal_solution_t *sol, float max_resid_m,
                     float max_drift_m);

/* δ [m] → アンテナ遅延の設定値に足す tick 数（送信・受信の両方に同じだけ足す）。
 * 1 tick の距離 = c / 63.8976 GHz ≒ 4.69 mm */
float anchor_cal_delta_to_ticks(float delta_m);

#ifdef __cplusplus
}
#endif
