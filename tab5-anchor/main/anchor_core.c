#include "anchor_core.h"

#include <string.h>

#include "dw3k_regs.h"

#define TYPE_ANCHOR       0x01
#define FLAG_MASTER       0x01
#define FLAG_SYNC_LOST    0x02
#define MAC_HDR_LEN       9
#define PAN_ID            0xC0E2

static uint64_t us_to_ticks(uint32_t us) { return (uint64_t)((double)us * 1e-6 * DW3K_TICK_HZ + 0.5); }
static uint64_t chip_now(anchor_t *a) { return ((uint64_t)dw3k_sys_time_hi(a->dw) << 8) & DW3K_TS_MASK; }
static uint64_t ts_add(uint64_t t, int64_t d) { return (uint64_t)((int64_t)t + d) & DW3K_TS_MASK; }

void anchor_init(anchor_t *a, dw3k_t *dw, const anchor_cfg_t *cfg)
{
    memset(a, 0, sizeof *a);
    a->dw = dw;
    a->cfg = *cfg;
    a->sf_ticks = us_to_ticks(cfg->superframe_us);
    a->slot_ticks = us_to_ticks(cfg->slot_us);
    a->lead_ticks = us_to_ticks(cfg->tx_lead_us);
    a->master_id = -1;
    a->st.master_id = -1;
    a->boot_chip = chip_now(a);
    dw3k_set_irq_mask(dw, DW3K_ST_RXFCG | DW3K_ST_RX_ERR);
    dw3k_clear_status(dw, DW3K_ST_ALL_RX | DW3K_ST_ALL_TX);
    dw3k_rx_enable(dw);
}

static void become_master(anchor_t *a, uint64_t now)
{
    if (!a->is_master)
        a->st.master_changes++;
    a->is_master = true;
    a->master_id = a->cfg.anchor_id;
    a->sf_without_master = 0;
    if (!a->have_next) {
        a->next_tx = ts_add(now, (int64_t)us_to_ticks(10000));
        a->have_next = true;
    }
}

/* マスターのパケットを受信した: 自分の送信時刻を合わせ直す
 *
 * 相手のIDの方が大きいときは、自分がマスターになる（または続ける）。ただし自分の時刻のままではなく、
 * 相手のスロットにそろえる（相手の送信の (相手のID − 自分のID) × 4ms 前）。
 * そろえないと、2台のマスターの送信が重なったときに、どちらも送信中は受信を止めているので
 * お互いが聞こえず、譲り合いが起きない（2026-11-24 実機で、再起動した Anchor 0 が約8秒
 * Anchor 1 を受信できなかった。シミュレーションでは重なると 10 秒以上続いた） */
static void on_master(anchor_t *a, int m, uint8_t seq, uint64_t rx_ts, uint64_t now)
{
    int me = a->cfg.anchor_id;
    if (m > me) {
        if (!a->is_master) {
            a->st.master_changes++;
            a->is_master = true;
        }
        a->master_id = me;
        a->sf_without_master = 0;
    } else {
        if (a->is_master)
            a->is_master = false;     /* 小さいIDのマスターがいるので譲る */
        if (a->master_id != m)
            a->st.master_changes++;
        a->master_id = m;
        a->sf_without_master = 0;
    }
    int64_t off = (int64_t)(me - m) * (int64_t)a->slot_ticks;
    uint8_t s = seq;
    if (me < m) {                 /* マスターより前のスロット → 次のスーパーフレーム */
        off += (int64_t)a->sf_ticks;
        s = (uint8_t)(seq + 1);
    }
    uint64_t t = ts_add(rx_ts, off);
    if (anchor_ts_diff(t, now) > (int64_t)a->lead_ticks) {
        a->next_tx = t;
        a->next_seq = s;
        a->have_next = true;
    }
}

static void handle_frame(anchor_t *a, const uint8_t *f, int len, uint64_t rx_ts, const dw3k_diag_t *dg, uint64_t now)
{
    const uint8_t *p = f + MAC_HDR_LEN;
    int plen = len - MAC_HDR_LEN - 2;
    /* PAN ID が違うフレームは、別のシステムのもの。形が似ていても Anchor として扱わない */
    bool other = len < MAC_HDR_LEN + 2 || plen < 11 || p[0] != TYPE_ANCHOR || f[3] != (PAN_ID & 0xFF) ||
                 f[4] != (PAN_ID >> 8);
    int aid = other ? 0 : p[2];
    if (!other && (aid >= ANCHOR_MAX_IDS || aid == a->cfg.anchor_id))
        other = true;
    if (other) {
        a->st.rx_other++;
        a->st.other_len = (uint8_t)(len > 255 ? 255 : len);
        memcpy(a->st.other_head, f, len < (int)sizeof a->st.other_head ? (size_t)len : sizeof a->st.other_head);
        return;
    }
    uint8_t seq = p[3], flags = p[9];
    a->last_rx[aid].valid = true;
    a->last_rx[aid].seq = seq;
    a->last_rx[aid].ts = rx_ts;
    /* 校正用: このパケットの受信記録（ほかの Anchor を受信した時刻）を渡して、Anchor 同士の距離を集める */
    {
        int n = p[10];
        if (11 + 7 * n > plen)
            n = (plen - 11) / 7;
        cal_rx_t er[CAL_RX_MAX];
        if (n > CAL_RX_MAX)
            n = CAL_RX_MAX;
        for (int k = 0; k < n; k++) {
            const uint8_t *e = p + 11 + 7 * k;
            er[k].id = e[0];
            er[k].seq = e[1];
            er[k].rx_ts = 0;
            for (int b = 0; b < 5; b++)
                er[k].rx_ts |= (uint64_t)e[2 + b] << (8 * b);
        }
        uint64_t txs = 0;
        for (int b = 0; b < 5; b++)
            txs |= (uint64_t)p[4 + b] << (8 * b);
        anchor_cal_feed(&a->cal, aid, seq, txs, n, er, now);
    }
    a->st.rx_anchor[aid]++;
    a->st.fp_pwr[aid] = dg->fp_pwr;
    a->st.rx_pwr[aid] = dg->rx_pwr;
    a->st.rx_ts[aid] = rx_ts;
    a->st.rx_seq[aid] = seq;
    if (flags & FLAG_MASTER)
        on_master(a, aid, seq, rx_ts, now);
}

static void process_rx(anchor_t *a)
{
    uint8_t buf[128];
    for (int k = 0; k < 8; k++) {
        uint64_t ts;
        dw3k_diag_t dg;
        int n = dw3k_rx_read(a->dw, buf, sizeof buf, &ts, &dg);
        if (n == 0)
            return;
        if (n < 0) {
            a->st.rx_err++;
            continue;           /* 受信エラーのときはチップが自動で受信を再開する */
        }
        dw3k_rx_enable(a->dw);
        a->st.rx_ok++;
        handle_frame(a, buf, n, ts, &dg, chip_now(a));
    }
}

static void do_tx(anchor_t *a)
{
    const int me = a->cfg.anchor_id;
    uint8_t f[MAC_HDR_LEN + 11 + 7 * ANCHOR_MAX_IDS];
    uint64_t tx_ts = ((a->next_tx & ~(uint64_t)(DW3K_DX_RES - 1)) + a->cfg.tx_ant_delay) & DW3K_TS_MASK;
    uint16_t src = (uint16_t)(0x1000 + me);
    f[0] = 0x41; f[1] = 0x88; f[2] = a->mac_seq++;
    f[3] = PAN_ID & 0xFF; f[4] = PAN_ID >> 8; f[5] = 0xFF; f[6] = 0xFF;
    f[7] = (uint8_t)src; f[8] = (uint8_t)(src >> 8);
    uint8_t *p = f + MAC_HDR_LEN;
    p[0] = TYPE_ANCHOR;
    p[1] = a->cfg.cfg_ver;
    p[2] = (uint8_t)me;
    p[3] = a->next_seq;
    for (int i = 0; i < 5; i++)
        p[4 + i] = (uint8_t)(tx_ts >> (8 * i));
    p[9] = (uint8_t)((a->is_master ? FLAG_MASTER : 0) | (a->is_master || a->sf_without_master == 0 ? 0 : FLAG_SYNC_LOST));
    int n = 0;
    cal_rx_t own_rx[CAL_RX_MAX];
    for (int i = 0; i < ANCHOR_MAX_IDS; i++) {
        if (i == me || !a->last_rx[i].valid)
            continue;
        int64_t age = anchor_ts_diff(a->next_tx, a->last_rx[i].ts);
        if (age <= 0 || age >= (int64_t)a->sf_ticks)
            continue;            /* 直近1スーパーフレーム以内のものだけ */
        if (n < CAL_RX_MAX) {
            own_rx[n].id = (uint8_t)i;
            own_rx[n].seq = a->last_rx[i].seq;
            own_rx[n].rx_ts = a->last_rx[i].ts;
        }
        uint8_t *e = p + 11 + 7 * n++;
        e[0] = (uint8_t)i;
        e[1] = a->last_rx[i].seq;
        for (int b = 0; b < 5; b++)
            e[2 + b] = (uint8_t)(a->last_rx[i].ts >> (8 * b));
    }
    p[10] = (uint8_t)n;
    int len = MAC_HDR_LEN + 11 + 7 * n;

    dw3k_trx_off(a->dw);                      /* 受信を止めてから送信を予約する */
    dw3k_tx_prepare(a->dw, f, (size_t)len);
    int r = dw3k_tx_delayed(a->dw, a->next_tx);
    if (r == DW3K_OK) {
        /* 送信完了を確かめてから数える（以前は確かめずに数えていて、電波が出ていないのに
         * 送信レートが正常に見えた。2026-11-24 実機） */
        uint64_t got;
        int done = 0;
        for (int i = 0; i < 400 && !(done = dw3k_tx_done(a->dw, &got)); i++)
            a->dw->hal.delay_us(a->dw->hal.ctx, 5);
        if (done) {
            a->st.tx_ok++;
            /* 校正用: 実際に送れた自分のパケットも渡す（自分が関わる組み合わせの距離に要る） */
            anchor_cal_feed(&a->cal, me, a->next_seq, tx_ts, n, own_rx, chip_now(a));
            a->st.tx_ts = got;
            a->st.tx_ts_err = (int32_t)anchor_ts_diff(got, tx_ts);
        } else {
            a->st.tx_nodone++;
        }
    } else {
        a->st.tx_late++;
    }
    dw3k_clear_status(a->dw, DW3K_ST_ALL_RX);
    dw3k_rx_enable(a->dw);
    a->st.seq = a->next_seq;

    /* 次のスーパーフレームの予定（マスターを受信すれば合わせ直す） */
    a->next_tx = ts_add(a->next_tx, (int64_t)a->sf_ticks);
    a->next_seq++;
    if (!a->is_master) {
        a->sf_without_master++;
        if (a->sf_without_master > 3u + (uint32_t)me) {
            become_master(a, chip_now(a));   /* マスターが見えない → 引き継ぐ */
        }
    }
}

uint32_t anchor_poll(anchor_t *a)
{
    process_rx(a);
    uint64_t now = chip_now(a);
    a->st.now_ts = now;

    if (!a->have_next) {
        /* まだ送信の予定がない: 起動後しばらくは聞くだけにする（ID 0 は 2、それ以外は 3+ID スーパーフレーム）。
         * その間にマスターが聞こえたら、on_master でスロットをそろえて予定が決まる。
         * 聞こえなければ自分がマスターになる */
        int64_t since_boot = anchor_ts_diff(now, a->boot_chip);
        uint32_t wait_sf = a->cfg.anchor_id == 0 ? 2u : 3u + a->cfg.anchor_id;
        if (since_boot > (int64_t)(wait_sf * a->sf_ticks))
            become_master(a, now);
        else
            return 1000;
    }

    int64_t rem = anchor_ts_diff(a->next_tx, now);
    if (rem < (int64_t)a->lead_ticks / 2) {
        /* 準備が間に合わない: このスーパーフレームは見送る */
        a->st.tx_skipped++;
        while (anchor_ts_diff(a->next_tx, now) < (int64_t)a->lead_ticks) {
            a->next_tx = ts_add(a->next_tx, (int64_t)a->sf_ticks);
            a->next_seq++;
        }
        if (!a->is_master)
            a->sf_without_master++;
        rem = anchor_ts_diff(a->next_tx, now);
    }
    if (rem <= (int64_t)a->lead_ticks) {
        do_tx(a);
        rem = anchor_ts_diff(a->next_tx, chip_now(a));
    }
    a->st.is_master = a->is_master;
    a->st.master_id = a->master_id;
    /* 同期の表示: 自分が送信すると sf_without_master は 1 になり、マスターを受信すると 0 に戻る。
     * 「0 のときだけ同期」だと、送信からマスター受信までの大半の時間が「外れている」になる（2026-11-24 実機）。
     * 1 までは、直近のスーパーフレームでマスターを受信できている */
    a->st.synced = a->is_master || a->sf_without_master <= 1;

    /* 次に呼ぶまでの待ち時間: 送信準備の 2.5ms 前までは長めに、それ以降は細かく */
    int64_t until = rem - (int64_t)a->lead_ticks;
    int64_t us = (int64_t)((double)until / DW3K_TICK_HZ * 1e6);
    if (us > 2500)
        return (uint32_t)(us - 2000 > 1000 ? 1000 : us - 2000);
    return us > 100 ? 50 : 10;
}
