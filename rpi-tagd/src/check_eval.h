/* uwb-probe check の判定部分（ハードに依存しない。受信したフレームを入れて PASS/WARN/FAIL を出す）
 *
 * 受信したAnchorパケットだけから、次を確かめる:
 *   - 見えている Anchor の数、Anchor ごとの受信レート（20Hz）、受信エラーの割合
 *   - 受信電力（rx / fp）が妥当な範囲か、見通しで fp と rx の差が小さいか
 *   - マスターがちょうど1台、cfg_ver がそろっている
 *   - スロット: マスターから見た各Anchorの送信の遅れが (ID − マスターID) × 4ms
 *   - クロック: 各Anchorと このRPi のクロックのずれ（水晶なら ±40ppm 以内）
 *   - Anchor同士の受信: 各パケットの受信記録の数
 */
#pragma once
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

#define CHK_MAX_ANCHORS 16
#define CHK_MAX_SAMPLES 4096

enum { CHK_PASS = 0, CHK_WARN = 1, CHK_FAIL = 2 };

typedef struct {
    unsigned frames;
    double rx_sum, fp_sum, diff_sum;
    unsigned master_frames;
    int cfg_ver;                 /* -1: 未受信 */
    unsigned cfg_ver_changes;
    unsigned nrx_sum;
    /* 前回の受信（クロック比の計算用） */
    int has_prev;
    uint64_t prev_rx, prev_tx;
    /* サンプル（中央値を取る） */
    float ppm[CHK_MAX_SAMPLES];
    unsigned n_ppm;
    float slot_us[CHK_MAX_SAMPLES];   /* マスターの受信からの遅れ − 期待値 [µs] */
    unsigned n_slot;
} chk_anchor_t;

typedef struct {
    int expect_anchors;
    double slot_ms;
    unsigned errors, other;
    chk_anchor_t a[CHK_MAX_ANCHORS];
    /* 直前のマスター受信 */
    int last_master_id;
    uint64_t last_master_rx;
    int has_master;
    int n_pass, n_warn, n_fail;
} chk_t;

void chk_init(chk_t *c, int expect_anchors, double slot_ms);
/* payload: 802.15.4 ヘッダを除いた Anchor パケット。rx_ts: このRPiの受信時刻 [tick, 40bit] */
void chk_add(chk_t *c, uint64_t rx_ts, float fp_pwr, float rx_pwr, const uint8_t *payload, size_t len);
void chk_add_error(chk_t *c);
/* 結果を表示し、FAIL の数を返す */
int  chk_report(chk_t *c, double duration_s, FILE *out);
/* 1行出す（uwb-probe のハード側の確認でも使う） */
void chk_line(chk_t *c, FILE *out, int level, const char *fmt, ...) __attribute__((format(printf, 4, 5)));
