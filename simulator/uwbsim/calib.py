"""Anchor同士のDS-TWRによるAnchor座標の校正。

Anchorパケットには「自分の送信時刻 tx_ts」と「他のAnchorから受信した時刻 rx[]」が
両方入っているので、サーバはAnchor同士の DS-TWR（非対称型）を外から計算できる。

  i: T_i[n] 送信 ──→ j: R_j(i,n) 受信
  j: T_j[m] 送信 ──→ i: R_i(j,m) 受信
  i: T_i[n'] 送信 ──→ j: R_j(i,n') 受信

  Round1 = R_i(j,m) − T_i[n]     Reply1 = T_j[m] − R_j(i,n)
  Round2 = R_j(i,n') − T_j[m]    Reply2 = T_i[n'] − R_i(j,m)
  ToF = (Round1·Round2 − Reply1·Reply2) / (Round1 + Round2 + Reply1 + Reply2)

求めた距離には、両Anchorのアンテナ遅延の校正残差 δ_i + δ_j が乗る。
そこで「座標（x, y）＋アンテナ遅延 δ」を未知数にして、測量値と事前の不確かさを
拘束条件（事前分布）にした重み付き最小二乗で解く。高さ z は固定。
"""
from __future__ import annotations

from collections import defaultdict, deque

import numpy as np

from . import protocol as P


class AnchorTWR:
    def __init__(self, max_interval_s=0.2, max_samples=20000, recent_n=200, window_s=5.0):
        self.hist = defaultdict(lambda: deque(maxlen=64))   # anchor_id -> (server_t, pkt)
        self.samples = defaultdict(lambda: deque(maxlen=max_samples))   # (min_id, max_id) -> 距離 [m]
        # 直近 window_s 秒の距離（Anchor 間リンクの偏りの補正用）。(min_id, max_id) -> [(server_t, 距離)]
        # 新しい測定が来たときだけ古いものを捨てる。リンクが途切れたら、最後の値を持ち続ける
        self.window_s = window_s
        self.timed = defaultdict(deque)
        self._median = {}                                   # (min_id, max_id) -> (中央値, 個数)
        self.recent = defaultdict(lambda: deque(maxlen=recent_n))       # 直近の距離（移動の検知用）
        self.baseline = {}                                  # (i, j) -> 基準の距離 [m]
        self.recent_n = recent_n
        self.max_ticks = max_interval_s * P.TICK_HZ

    def _find(self, aid, seq, near_t):
        for t, p in reversed(self.hist[aid]):
            if p.seq == seq and abs(t - near_t) < 2.0:
                return p
        return None

    @staticmethod
    def _rx(pkt, aid):
        return next((e for e in pkt.rx if e.anchor_id == aid), None)

    def add(self, pkt, server_t):
        """新しい（重複していない）Anchorパケットを受け取るたびに呼ぶ。
        pkt を「最後の R_j(i,n')」を含む j のパケットとみなして、成立するチェーンを探す。"""
        j = pkt.anchor_id
        self.hist[j].append((server_t, pkt))
        for e_last in pkt.rx:                       # R_j(i,n')
            i = e_last.anchor_id
            pi2 = self._find(i, e_last.seq, server_t)   # T_i[n'], R_i(j,m)
            if pi2 is None:
                continue
            e_ij = self._rx(pi2, j)
            if e_ij is None:
                continue
            pj1 = self._find(j, e_ij.seq, server_t)     # T_j[m], R_j(i,n)
            if pj1 is None or pj1 is pkt:
                continue
            e_ji = self._rx(pj1, i)
            if e_ji is None:
                continue
            pi1 = self._find(i, e_ji.seq, server_t)     # T_i[n]
            if pi1 is None or pi1 is pi2:
                continue
            round1 = P.ts_diff(e_ij.rx_ts, pi1.tx_ts)
            reply1 = P.ts_diff(pj1.tx_ts, e_ji.rx_ts)
            round2 = P.ts_diff(e_last.rx_ts, pj1.tx_ts)
            reply2 = P.ts_diff(pi2.tx_ts, e_ij.rx_ts)
            if min(round1, reply1, round2, reply2) <= 0 or max(round1, round2) > self.max_ticks:
                continue
            tof = (round1 * round2 - reply1 * reply2) / (round1 + round2 + reply1 + reply2)
            d = tof * P.TICK_S * P.C
            if 0 < d < 50:
                k = (min(i, j), max(i, j))
                self.samples[k].append(d)
                self.recent[k].append(d)
                q = self.timed[k]
                q.append((server_t, d))
                while q[0][0] < server_t - self.window_s:
                    q.popleft()
                self._median[k] = (float(np.median([v for _, v in q])), len(q))

    def link_distance(self, i, j, min_samples=10):
        """Anchor i–j の直近 window_s 秒の距離の中央値 [m]。測定が min_samples 未満なら None。
        アンテナ遅延の校正残差やマルチパスの遅れも含んだ「電波で見た距離」"""
        m = self._median.get((min(i, j), max(i, j)))
        return m[0] if m is not None and m[1] >= min_samples else None

    def pair_distances(self, min_samples=50):
        """ペアごとの距離（外れ値に強い中央値）と標準偏差。"""
        out = {}
        for k, v in self.samples.items():
            if len(v) >= min_samples:
                v = np.array(v)
                out[k] = (float(np.median(v)), float(np.std(v)), len(v))
        return out


    def move_check(self, threshold_m=0.05):
        """Anchor が動いていないかを調べる。
        ペアごとに、最初に十分なデータが集まった時点の距離（中央値）を基準にして、
        直近 recent_n 回の中央値との差が threshold_m を超えたら moved=True。"""
        out = {}
        for k, r in self.recent.items():
            if len(r) < self.recent_n:
                continue
            cur = float(np.median(r))
            if k not in self.baseline:
                self.baseline[k] = cur
            d = cur - self.baseline[k]
            out[k] = dict(baseline=self.baseline[k], current=cur, delta=d, moved=abs(d) > threshold_m)
        return out

    def reset_baseline(self):
        self.baseline.clear()


def solve_anchor_positions(anchors: dict, dists: dict, prior_pos_sigma=0.15, prior_delay_sigma=0.05,
                           meas_sigma=0.01, iters=20):
    """anchors: id -> 測量座標 (x,y,z)。dists: (i,j) -> (距離, std, n)。
    返り値: (校正後の座標 dict, 推定したアンテナ遅延 δ dict, ペアの残差 dict)"""
    ids = sorted(anchors)
    idx = {a: k for k, a in enumerate(ids)}
    n = len(ids)
    A0 = np.array([anchors[a] for a in ids], float)
    # 未知数: [x0,y0, x1,y1, ..., δ0, δ1, ...]
    x = np.concatenate([A0[:, :2].ravel(), np.zeros(n)])
    x_prior = x.copy()
    w_prior = np.concatenate([np.full(2 * n, 1 / prior_pos_sigma), np.full(n, 1 / prior_delay_sigma)])
    pairs = [k for k in dists if k[0] in idx and k[1] in idx]
    for _ in range(iters):
        rows, res = [], []
        for (a, b) in pairs:
            ia, ib = idx[a], idx[b]
            pa = np.array([x[2 * ia], x[2 * ia + 1], A0[ia, 2]])
            pb = np.array([x[2 * ib], x[2 * ib + 1], A0[ib, 2]])
            r = np.linalg.norm(pa - pb)
            u = (pa - pb)[:2] / r
            h = np.zeros(3 * n)
            h[2 * ia:2 * ia + 2] = u
            h[2 * ib:2 * ib + 2] = -u
            h[2 * n + ia] = h[2 * n + ib] = 1.0
            rows.append(h / meas_sigma)
            res.append((dists[(a, b)][0] - (r + x[2 * n + ia] + x[2 * n + ib])) / meas_sigma)
        rows.append(np.diag(w_prior))
        res.append(-(x - x_prior) * w_prior)
        J = np.vstack([np.atleast_2d(np.array(rows[:-1])), rows[-1]]) if pairs else rows[-1]
        y = np.concatenate([np.array(res[:-1]), res[-1]]) if pairs else res[-1]
        dx = np.linalg.lstsq(J, y, rcond=None)[0]
        x += dx
        if np.linalg.norm(dx) < 1e-6:
            break
    pos = {a: np.array([x[2 * idx[a]], x[2 * idx[a] + 1], A0[idx[a], 2]]) for a in ids}
    delay = {a: float(x[2 * n + idx[a]]) for a in ids}
    resid = {}
    for (a, b) in pairs:
        resid[(a, b)] = dists[(a, b)][0] - (np.linalg.norm(pos[a] - pos[b]) + delay[a] + delay[b])
    return pos, delay, resid
