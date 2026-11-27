/* Anchor のコア処理（プラットフォームに依存しない部分）
 *
 * packet-spec v0.2.1 の 2章（タイムスロット）・4章（Anchorパケット）を実装する。
 *   - マスター: 自分のクロックで 50ms ごとに送信（スロット = 自分のID）
 *   - それ以外: マスターのパケットを受信した時刻 R を基準に R + (自分のスロット − マスターのスロット) × 4ms で送信
 *   - 送信していない間は常に受信し、他のAnchorのパケットの受信時刻を記録してパケットに入れる
 *   - マスターが見えなくなったら (3 + 自分のID) スーパーフレーム後に自分がマスターになる。
 *     自分より小さいIDのマスターが見えたら譲る
 *
 * ESP-IDF でもホストPCのシミュレーションでも同じコードを使う。
 * anchor_poll() は待たずに処理して「次に呼ぶまでの推奨待ち時間 [us]」を返す。
 */
#pragma once
#include <stdbool.h>
#include <stdint.h>

#include "anchor_cal.h"
#include "dw3k.h"

#ifdef __cplusplus
extern "C" {
#endif

#define ANCHOR_MAX_IDS 12

typedef struct {
    uint8_t  anchor_id;        /* 0〜11。スロット番号を兼ねる */
    uint8_t  cfg_ver;
    uint32_t superframe_us;    /* 50000 */
    uint32_t slot_us;          /* 4000 */
    uint32_t tx_lead_us;       /* 送信時刻の何us前に送信準備を始めるか（受信を止めている時間） */
    uint16_t tx_ant_delay;     /* 送信タイムスタンプに足す値（dw3k_set_antenna_delay と同じ値） */
} anchor_cfg_t;

#define ANCHOR_CFG_DEFAULT { .anchor_id = 0, .cfg_ver = 1, .superframe_us = 50000, .slot_us = 4000, \
                             .tx_lead_us = 1500, .tx_ant_delay = 16385 }

typedef struct {
    uint32_t tx_ok, tx_late, tx_skipped;
    uint32_t tx_nodone;                 /* 遅延送信を予約したが、送信完了（TXFRS）が来なかった回数 */
    uint32_t rx_ok, rx_err, rx_other;
    uint8_t  other_len, other_head[12]; /* 最後に受信した「Anchor パケットでないフレーム」の長さと先頭バイト（正体の調査用） */
    uint32_t rx_anchor[ANCHOR_MAX_IDS];
    float    fp_pwr[ANCHOR_MAX_IDS];    /* 直近の第1到来波の電力 [dBm] */
    float    rx_pwr[ANCHOR_MAX_IDS];    /* 直近の受信電力の合計 [dBm] */
    /* 画面・ログに出すタイムスタンプ（すべてチップ時刻、40bit の tick。1tick ≒ 15.65ps、一周 ≒ 17.2秒） */
    uint64_t now_ts;                    /* 直近の anchor_poll() 時点のチップ時刻 */
    uint64_t rx_ts[ANCHOR_MAX_IDS];     /* 各 Anchor のパケットを最後に受信した時刻 */
    uint8_t  rx_seq[ANCHOR_MAX_IDS];    /* そのパケットのシーケンス番号 */
    uint64_t tx_ts;                     /* 自分が最後に送信した時刻（チップが記録した値） */
    int32_t  tx_ts_err;                 /* tx_ts − 予定（アンテナ遅延込み）[tick]。0 なら予定どおり */
    uint32_t master_changes;
    int      master_id;                 /* 現在のマスター（-1: 不明） */
    bool     is_master;
    bool     synced;                    /* 直近のスーパーフレームでマスターを受信できた */
    uint8_t  seq;
} anchor_stats_t;

typedef struct {
    dw3k_t *dw;
    anchor_cfg_t cfg;
    uint64_t sf_ticks, slot_ticks, lead_ticks;
    uint64_t boot_chip;
    /* 送信予定 */
    bool     have_next;
    uint64_t next_tx;           /* 次の送信時刻（チップ時刻 [tick]） */
    uint8_t  next_seq;
    /* マスター */
    bool     is_master;
    int      master_id;
    uint32_t sf_without_master; /* マスターを受信できなかったスーパーフレーム数 */
    /* 他のAnchorの最新受信記録 */
    struct { bool valid; uint8_t seq; uint64_t ts; } last_rx[ANCHOR_MAX_IDS];
    uint8_t  mac_seq;
    anchor_stats_t st;
    anchor_cal_t cal;           /* Anchor 同士の距離（DS-TWR）の集計。校正に使う（anchor_cal.h） */
} anchor_t;

void     anchor_init(anchor_t *a, dw3k_t *dw, const anchor_cfg_t *cfg);
/* 受信処理・送信処理を行う（待たない）。戻り値: 次に呼ぶまでの推奨待ち時間 [us]。
 * IRQ が来たら待ち時間の途中でも呼んでよい */
uint32_t anchor_poll(anchor_t *a);

/* 40bit タイムスタンプの差（a − b、符号付き） */
static inline int64_t anchor_ts_diff(uint64_t a, uint64_t b)
{
    int64_t d = (int64_t)((a - b) & DW3K_TS_MASK);
    return d >= (int64_t)(1ull << 39) ? d - (int64_t)(1ull << 40) : d;
}

#ifdef __cplusplus
}
#endif
