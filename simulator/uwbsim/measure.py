"""L2 測定: 観測（observation.RxEvent）から、TDoA の測定（Measurement）を作る

Anchor の座標・基準点・位置の推定器は知らない（知っているのは、Anchor の座標から設計上の距離を出すことと、
Anchor 同士の DS-TWR の距離だけ）。上の層（基準点補正・校正・EKF）は Measurement だけを受け取る。

処理（TDoA3 方式。docs/ARCHITECTURE.md の「サーバの計算」）
  1. 受信時刻を 40bit から連続した時刻に展開する（ノードごと）
  2. クロック比 α_j = Anchor j の送信間隔 / 受信ノードの受信間隔（平滑化）
  3. 直前に受信した Anchor i のパケットを j が聞いていれば（同じ seq）、TDoA の測定を作る
       value = c·[α·(t_j − t_i) − (T_j − R_j(i))] − (d_link)
     d_link: リンクの補正があるときは、Anchor 間の DS-TWR 距離（直近数秒の中央値）。なければ設計上の距離 D_ij
  4. Anchor ごとの距離のオフセット f_k（自己校正）を引く: value −= f_j − f_i（リンクの補正があるときだけ）
  q_link = c·[…] − d_TWR は、Anchor の座標に依存しない値（自己校正の入力）。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import protocol as P

K_M_PER_TICK = P.C * P.TICK_S      # 1tick あたりの距離 ≒ 4.69mm


class Unwrapper:
    """40bit のタイムスタンプを、連続したローカル時刻 [tick, int] に展開する。"""

    def __init__(self):
        self.last = None

    def __call__(self, ts: int) -> int:
        if self.last is None:
            self.last = ts
        else:
            self.last += P.ts_diff(ts, self.last & P.TS_MASK)
        return self.last


@dataclass
class LinkState:
    """受信ノード 1 台ぶんの、測定を作るための状態"""
    unwrap: Unwrapper = field(default_factory=Unwrapper)
    last_pkt: dict = field(default_factory=dict)     # anchor_id -> (t_rx_unwrapped, AnchorFrame, nlos_db)
    alpha: dict = field(default_factory=dict)        # anchor_id -> クロック比（Anchor の tick / 受信ノードの tick）
    last_any: tuple | None = None                    # 直前に受信した Anchor パケット (anchor_id, seq, t_rx, nlos_db)


@dataclass(frozen=True)
class Measurement:
    """TDoA の測定 1 本。「Anchor i の次に Anchor j を受信したときの、受信ノードから見た距離の差 r_j − r_i」の推定"""
    node: tuple               # 受信ノード (種別, ID)
    i: int                    # 先に受信した Anchor
    j: int                    # 次に受信した Anchor
    t: float                  # j を受信した時刻 [s]（受信ノード自身の時計）
    dt_ij: float              # i と j を受信した時刻の差 [s]（その間の移動の補正に使う）
    value: float              # 距離の差 [m]（リンクの補正・距離のオフセットを引いたあと）
    nlos_db: float            # 受信電力 − 第 1 到来波の電力 [dB]（i, j の大きいほう）。大きいと遮られた疑い
    server_t: float           # サーバが受け取った時刻 [s]
    q_link: float | None = None    # 自己校正用: c·[…] − d_TWR（j 自身が NLOS の疑いなし、かつ DS-TWR があるときだけ）


class MeasurementBuilder:
    def __init__(self, anchors: dict, twr, solver: dict, range_offsets: dict | None = None, counters: dict | None = None):
        """anchors: id -> 座標（設計上の距離を出すため）。twr: calib.AnchorTWR。solver: server.yaml の solver
        counters: link_uncorrected を数えるための辞書（なければ自分で持つ）"""
        self.anc = {int(k): np.asarray(v, float) for k, v in anchors.items()}
        self.twr = twr
        self.s = solver
        self.link_corr = bool(solver.get("link_correction", True))
        self.range_offsets = dict(range_offsets or {}) if self.link_corr else {}
        self.counters = counters if counters is not None else {"link_uncorrected": 0}
        self.states: dict[tuple, LinkState] = {}

    def state(self, node: tuple) -> LinkState:
        st = self.states.get(node)
        if st is None:
            st = self.states[node] = LinkState()
        return st

    def process(self, ev) -> Measurement | None:
        """観測 1 つから、できれば測定を 1 本作る。パケットの中身が読めない観測や、知らない Anchor は None"""
        pkt = ev.frame
        if pkt is None:
            return None
        j = pkt.anchor_id
        if j not in self.anc:
            return None
        ls = self.state(ev.node)
        t_j = ls.unwrap(ev.rx_ts)
        nlos_db = ev.rx_pwr - ev.fp_pwr

        # クロック比 α_j = ΔT_j / Δt
        prev = ls.last_pkt.get(j)
        if prev is not None:
            dT = P.ts_diff(pkt.tx_ts, prev[1].tx_ts)
            dt = t_j - prev[0]
            if 0 < dt < 0.5 * P.TICK_HZ and dT > 0:
                a_new = dT / dt
                a_old = ls.alpha.get(j)
                if a_old is None or abs(a_new - a_old) > 50e-6:
                    ls.alpha[j] = a_new
                else:
                    ls.alpha[j] = a_old + self.s["alpha_ema"] * (a_new - a_old)

        out = None
        # 隣接ペア：直前に受信した Anchor i で、j の受信記録に同じ seq があるもの
        if ls.last_any is not None and j in ls.alpha:
            i, seq_i, t_i, nlos_i = ls.last_any
            ent = next((e for e in pkt.rx if e.anchor_id == i and e.seq == seq_i), None)
            if ent is not None and i != j and i in self.anc and 0 < t_j - t_i < 0.06 * P.TICK_HZ:
                a = ls.alpha[j]
                d_anchor_ticks = P.ts_diff(pkt.tx_ts, ent.rx_ts)
                Dij = np.linalg.norm(self.anc[i] - self.anc[j])
                meas = K_M_PER_TICK * (a * (t_j - t_i) - d_anchor_ticks) - Dij
                dtij = (t_j - t_i) * P.TICK_S
                link_ok = True
                d_twr = self.twr.link_distance(i, j, self.s.get("link_twr_min_samples", 10))
                q_link = None
                if d_twr is not None and nlos_db <= self.s["nlos_db_threshold"]:
                    q_link = float(meas + Dij - d_twr)
                if self.link_corr:
                    # Anchor 間リンクの偏りの補正: R_j(i) に乗った余分な遅れ（DS-TWR 距離 − 設計上の距離）を引く
                    if d_twr is None:
                        link_ok = False          # まだ DS-TWR が無い（起動直後など）。補正なしの値は混ぜない
                        self.counters["link_uncorrected"] = self.counters.get("link_uncorrected", 0) + 1
                    else:
                        meas -= d_twr - Dij
                if link_ok:
                    if self.range_offsets:
                        meas -= self.range_offsets.get(j, 0.0) - self.range_offsets.get(i, 0.0)
                    out = Measurement(ev.node, i, j, t_j * P.TICK_S, dtij, float(meas), max(nlos_db, nlos_i), ev.server_t, q_link)

        ls.last_pkt[j] = (t_j, pkt, nlos_db)
        ls.last_any = (j, pkt.seq, t_j, nlos_db)
        return out
