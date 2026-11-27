"""測位サーバ：Tag・基準点からのUDP報告（バイト列）だけを入力に位置を推定する。

実機のサーバでもそのまま使える構成にしてある（入力は UDP の生バイト列と受信時刻のみ）。

処理の流れ
  報告をデコード → Anchorパケットを解析・重複を確認 → ノードごとに
  クロック比 α を推定 → 隣接ペアで TDoA（TDoA3方式）→
  基準点ならペアごとのバイアスを推定 / Tagなら補正して EKF に入れる → 5Hzで出力
"""
from __future__ import annotations

import collections
from dataclasses import dataclass, field

import numpy as np

from . import protocol as P
from .calib import AnchorTWR

K_M_PER_TICK = P.C * P.TICK_S      # 1tick あたりの距離 ≒ 4.69mm


# ---------------------------------------------------------------------------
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


# ---------------------------------------------------------------------------
class TagEKF:
    """状態 [x, y, vx, vy]。TDoA を1本ずつ直接入れる（tightly coupled）。

    観測モデル: h = |P(t_j) - A_j| - |P(t_i) - A_i|,  P(t_i) = P(t_j) - v (t_j - t_i)
    → ペアの2回の受信の間にロボットが動いた分も補正される。

    間違った解にはまらないための仕組み（移動中の安定性。simulator/test_motion.py で確かめる）
      - 外れ値の判定（NIS ゲート）は、NLOS の疑いがあっても「ふつうの雑音」で行う。雑音を大きく
        見積もるのは、受け入れたときの重みだけ（以前は判定までゆるくなり、0.9m ずれた NLOS の測定が通って
        推定を引っ張り、そのあと正しい測定をはじき続けていた）
      - 初期化の直後もゆるいゲートをかける（gate_chi2_warm）
      - 直近の測定の多く（reinit_reject_ratio 以上）をはじいていたら、初期化からやり直す。「連続 N 回」
        だけだと、遠い解でも合ってしまう 1 本のペアがときどき通るたびに数え直しになり、抜けられなかった
      - 位置は Anchor を囲む四角形 ＋ bound_margin_m の中だけ
    """

    def __init__(self, z, cfg, anchors=None):
        self.z = z
        self.cfg = cfg
        # 位置として受け入れる範囲: Anchor を囲む四角形 ＋ bound_margin_m。
        # 測定がどの点にも合わない（NLOS などで一定のずれがある）と、最小二乗は無限遠へ逃げる
        # （遠くでは時刻差が方向の情報しか持たないので、残差は小さく見える）。それを受け入れない
        margin = float(cfg.get("bound_margin_m", 1.0))
        if anchors:
            pts = np.array([np.asarray(v, float)[:2] for v in anchors.values()])
            self.center = pts.mean(axis=0)
            self.lo, self.hi = pts.min(axis=0) - margin, pts.max(axis=0) + margin
        else:
            self.center = np.array([6.0, 4.0])
            self.lo, self.hi = np.full(2, -1e3), np.full(2, 1e3)
        self.recent = collections.deque(maxlen=int(cfg.get("reinit_window", 40)))   # 直近の測定: True = はじいた
        self.x = None
        self.P = None
        self.t = None
        self.rejects = 0
        self.init_buf = []          # 初期化用の測定
        self.n_upd = 0
        # 固定ラグのスムージング（solver.output_lag_s）用の記録。1 回の予測ごとに
        # [t, 予測した状態 xp, その共分散 Pp, 更新後の状態 xf, その共分散 Pf, 後ろ向きのゲイン C]
        self.lag = float(cfg.get("output_lag_s", 0.0))
        self.hist = collections.deque()

    # 予測
    def predict(self, t):
        dt = t - self.t
        if dt <= 0:
            return
        F = np.eye(4)
        F[0, 2] = F[1, 3] = dt
        q = self.cfg["accel_sigma"] ** 2
        G = np.array([[dt * dt / 2, 0], [0, dt * dt / 2], [dt, 0], [0, dt]])
        x_prev, P_prev = self.x, self.P
        self.x = F @ self.x
        self.P = F @ self.P @ F.T + G @ G.T * q
        self.t = t
        if self.lag > 0 and self.hist:
            # RTS スムーザの後ろ向きのゲイン C = Pf_k F^T Pp_{k+1}^-1（Pf_k はこの時点で確定している）
            self.hist[-1][5] = P_prev @ F.T @ np.linalg.inv(self.P)
            self.hist.append([t, self.x.copy(), self.P.copy(), self.x.copy(), self.P.copy(), None])
            while self.hist[0][0] < t - self.lag - 0.5:
                self.hist.popleft()

    def state_at(self, t):
        dt = t - self.t
        return self.x[:2] + self.x[2:] * dt

    def _h(self, x, Ai, Aj, dtij):
        pj = np.array([x[0], x[1], self.z])
        pi = np.array([x[0] - x[2] * dtij, x[1] - x[3] * dtij, self.z])
        ri, rj = np.linalg.norm(pi - Ai), np.linalg.norm(pj - Aj)
        ui, uj = (pi - Ai)[:2] / ri, (pj - Aj)[:2] / rj
        H = np.zeros(4)
        H[:2] = uj - ui
        H[2:] = ui * dtij
        return rj - ri, H

    def in_bounds(self, p) -> bool:
        return bool(np.all(np.isfinite(p)) and np.all(p >= self.lo) and np.all(p <= self.hi))

    def _reset(self):
        self.x = None
        self.init_buf = []
        self.rejects = 0
        self.recent.clear()
        self.hist.clear()

    def _record_update(self):
        """更新（またははじいた）後の状態を、最後の記録の「更新後」として残す"""
        if self.lag > 0 and self.hist and self.x is not None:
            self.hist[-1][3] = self.x.copy()
            self.hist[-1][4] = self.P.copy()

    def smoothed_at(self, tau):
        """時刻 tau の位置を、そのあと（tau + output_lag_s まで）の測定も使って求め直す（固定ラグの RTS スムーザ）。
        前後の測定を使うので、止まっているときも動いているときも雑音が減る（2026-11-27 の評価: 実機ログで
        静止時の 0.2 秒ごとの動き 2.9 → 1.1cm、シミュレーションで RMS 10.6 → 7.1cm。simulator/test_smoothing.py）。
        tau が記録の始まり（初期化した時刻）より前なら、始まりの状態から戻して求める（ラグなしのときと同じ扱い）"""
        h = self.hist
        if not h:
            return None
        k = len(h) - 1
        while k > 0 and h[k][0] > tau:
            k -= 1
        xs = h[-1][3]
        for i in range(len(h) - 2, k - 1, -1):
            xs = h[i][3] + h[i][5] @ (xs - h[i + 1][1])
        return xs[:2] + xs[2:] * (tau - h[k][0])

    def update(self, t, Ai, Aj, dtij, meas, sigma, gate_sigma=None):
        """sigma: 重みに使う雑音（NLOS の疑いがあれば大きい）。gate_sigma: 外れ値の判定に使う雑音（既定は sigma）"""
        if self.x is None:
            self.init_buf.append((t, Ai, Aj, meas, sigma))
            self._try_init()
            return "init"
        self.predict(t)
        h, H = self._h(self.x, Ai, Aj, dtij)
        y = meas - h
        hph = H @ self.P @ H
        gs = sigma if gate_sigma is None else gate_sigma
        nis = y * y / (hph + gs ** 2)
        warm = self.n_upd < 40
        gate = self.cfg.get("gate_chi2_warm", 25.0) if warm else self.cfg["gate_chi2"]
        if nis > gate:
            self.rejects += 1
            self.recent.append(True)
            n = len(self.recent)
            if self.rejects > self.cfg["reinit_after_rejects"] or (
                    n == self.recent.maxlen and sum(self.recent) >= self.cfg.get("reinit_reject_ratio", 0.6) * n):
                self._reset()
            return "reject"     # はじいたときは状態が予測のまま（最後の記録も予測のまま）
        S = hph + sigma ** 2
        K = self.P @ H / S
        self.x = self.x + K * y
        self.P = (np.eye(4) - np.outer(K, H)) @ self.P
        if not self.in_bounds(self.x[:2]) or not np.all(np.isfinite(self.x)):
            # 範囲の外へ流れた: 初期化からやり直す
            self._reset()
            return "reject"
        self.rejects = 0
        self.recent.append(False)
        self.n_upd += 1
        self._record_update()
        return "ok"

    def _try_init(self):
        """直近の測定（約1スーパーフレーム分）で、静止を仮定したガウス・ニュートン法。"""
        t_last = self.init_buf[-1][0]
        buf = [m for m in self.init_buf if t_last - m[0] < 0.06]
        self.init_buf = buf
        if len(buf) < 4:
            return
        p = self.center.copy()   # Anchor の中心から始める（以前はフィールド中央 (6, 4) に固定）
        for _ in range(15):
            Hs, ys = [], []
            for _, Ai, Aj, meas, _s in buf:
                pp = np.array([p[0], p[1], self.z])
                ri, rj = np.linalg.norm(pp - Ai), np.linalg.norm(pp - Aj)
                Hs.append((pp - Aj)[:2] / rj - (pp - Ai)[:2] / ri)
                ys.append(meas - (rj - ri))
            Hs, ys = np.array(Hs), np.array(ys)
            dp = np.linalg.lstsq(Hs, ys, rcond=None)[0]
            p = p + dp
            if np.linalg.norm(dp) < 1e-4:
                break
        res = ys - Hs @ dp
        if np.sqrt(np.mean(res ** 2)) > 0.5 or not np.all(np.isfinite(p)):
            return
        if not self.in_bounds(p):
            return   # 測定がどの点にも合わず、遠くへ逃げた答え
        self.x = np.array([p[0], p[1], 0.0, 0.0])
        self.P = np.diag([0.3, 0.3, 4.0, 4.0])
        self.t = t_last
        self.n_upd = 0
        self.hist.clear()
        if self.lag > 0:
            self.hist.append([t_last, self.x.copy(), self.P.copy(), self.x.copy(), self.P.copy(), None])


# ---------------------------------------------------------------------------
@dataclass
class NodeState:
    node_type: int
    node_id: int
    unwrap: Unwrapper = field(default_factory=Unwrapper)
    last_pkt: dict = field(default_factory=dict)     # anchor_id -> (t_rx_unwrapped, AnchorPacket, nlos_db)
    alpha: dict = field(default_factory=dict)        # anchor_id -> クロック比（Anchorのtick / Tagのtick）
    last_any: tuple | None = None                    # 直前に受信したAnchorパケット (anchor_id, seq, t_rx)
    ekf: TagEKF | None = None
    next_out: float | None = None
    # 監視用（リアルタイムサーバで使う）
    reports: int = 0
    records: int = 0
    last_server_t: float = 0.0
    last_udp_seq: int | None = None
    udp_lost: int = 0
    nlos_records: int = 0


class Server:
    def __init__(self, cfg: dict, reference_correction: bool | None = None):
        self.cfg = cfg
        s = cfg["solver"]
        self.s = s
        self.ref_corr = s["reference_correction"] if reference_correction is None else reference_correction
        self.anc = {a["id"]: np.array(a["pos"], float) for a in cfg["anchors"]}
        self.ref_pos = np.array(cfg["reference"]["pos"], float)
        self.tag_z = {t["id"]: t["antenna_z"] for t in cfg["tags"]}
        self.nodes: dict[tuple, NodeState] = {}
        self.bias: dict[tuple, list] = {}                 # (i, j) -> [推定値, サンプル数]
        self.anchor_seen: dict[tuple, float] = {}         # 重複除去・監視用 (anchor_id, seq) -> 最初に受信した時刻
        self.anchor_status: dict[int, dict] = {}
        # Anchor 間リンクの偏りの補正（2026-11-24 の机の上の試験で、Anchor 間の距離が数分で 10〜27cm 変わり、
        # TDoA のずれの主な原因だった。simulator/test_link_bias.py）
        self.link_corr = bool(s.get("link_correction", True))
        # Anchor同士のDS-TWR（座標の校正・移動の検知・リンクの偏りの補正）
        self.twr = AnchorTWR(window_s=float(s.get("link_twr_window_s", 5.0)))
        self.outputs: dict[int, list] = {}                # tag_id -> [(tag_local_s, x, y, server_t)]
        self.counters = dict(reports=0, records=0, bad=0, tdoa=0, tdoa_ref=0, ok=0, reject=0, init=0, nlos_flag=0,
                             dup_anchor_pkts=0, uniq_anchor_pkts=0, link_uncorrected=0)

    # ---- 基準点補正の値（保存・読み込み）------------------------------------
    def bias_state(self) -> dict:
        """学習したペアごとのバイアスを、保存できる形で返す。前提にした Anchor 座標・基準点の位置も入れる"""
        return dict(
            anchors={str(k): [float(x) for x in v] for k, v in self.anc.items()},
            ref_pos=[float(x) for x in self.ref_pos],
            link_correction=self.link_corr,
            pairs=[[int(i), int(j), float(b[0]), int(b[1])] for (i, j), b in sorted(self.bias.items())],
        )

    def load_bias(self, state: dict, tol_m: float = 0.001) -> str | None:
        """bias_state() で保存した値を読み込む。Anchor 座標か基準点の位置が今の設定と違えば読み込まず、
        理由を返す（置き直したあとの古い補正値を使わないため）。読み込めたら None"""
        anchors = {int(k): np.array(v, float) for k, v in state.get("anchors", {}).items()}
        # NaN でも「違う」になるよう、<= の否定で比べる
        if set(anchors) != set(self.anc) or any(not np.linalg.norm(anchors[k] - self.anc[k]) <= tol_m for k in anchors):
            return "anchors differ from the config"
        if not np.linalg.norm(np.array(state.get("ref_pos", [np.nan] * 3), float) - self.ref_pos) <= tol_m:
            return "reference position differs from the config"
        # リンクの偏りの補正の有無で、学習される値が違う。書かれていない値は、補正を入れる前に保存したもの
        if bool(state.get("link_correction", False)) != self.link_corr:
            return f"learned with link_correction={bool(state.get('link_correction', False))}, the config has {self.link_corr}"
        self.bias = {(int(i), int(j)): [float(v), int(n)] for i, j, v, n in state.get("pairs", [])}
        return None

    def reset_bias(self):
        self.bias = {}

    # ---- 入力 -------------------------------------------------------------
    def feed(self, server_t: float, data: bytes):
        try:
            rep = P.Report.decode(data)
        except Exception:
            self.counters["bad"] += 1
            return
        self.counters["reports"] += 1
        key = (rep.node_type, rep.node_id)
        if key not in self.nodes:
            ns = NodeState(rep.node_type, rep.node_id)
            if rep.node_type == P.NODE_TAG and rep.node_id in self.tag_z:
                ns.ekf = TagEKF(self.tag_z[rep.node_id], self.s, self.anc)
            self.nodes[key] = ns
        ns = self.nodes[key]
        ns.reports += 1
        ns.records += len(rep.records)
        ns.last_server_t = server_t
        if ns.last_udp_seq is not None:
            gap = (rep.udp_seq - ns.last_udp_seq - 1) & 0xFFFF
            if gap < 1000:
                ns.udp_lost += gap
        ns.last_udp_seq = rep.udp_seq
        for r in rep.records:
            if r.rx_pwr - r.fp_pwr > self.s["nlos_db_threshold"]:
                ns.nlos_records += 1
            try:
                pkt = P.AnchorPacket.decode(r.payload)
            except Exception:
                self.counters["bad"] += 1
                continue
            self.counters["records"] += 1
            self._anchor_monitor(pkt, server_t)
            self._process(ns, r, pkt, server_t)

    def _anchor_monitor(self, pkt, server_t):
        k = (pkt.anchor_id, pkt.seq)
        if k in self.anchor_seen and server_t - self.anchor_seen[k] < 5.0:
            self.counters["dup_anchor_pkts"] += 1
            return
        self.anchor_seen[k] = server_t
        self.counters["uniq_anchor_pkts"] += 1
        st = self.anchor_status.setdefault(pkt.anchor_id, dict(count=0, sync_lost=0, cfg_mismatch=0))
        st["count"] += 1
        st["last_t"] = server_t
        st["flags"] = pkt.flags
        st["cfg_ver"] = pkt.cfg_ver
        st["n_rx"] = len(pkt.rx)
        st["sync_lost"] += bool(pkt.flags & P.AnchorPacket.FLAG_SYNC_LOST)
        st["cfg_mismatch"] += pkt.cfg_ver != self.cfg["cfg_ver"]
        self.twr.add(pkt, server_t)

    # ---- 1受信ごとの処理 -----------------------------------------------------
    def _process(self, ns: NodeState, r: P.RxRecord, pkt: P.AnchorPacket, server_t):
        j = pkt.anchor_id
        if j not in self.anc:
            return
        t_j = ns.unwrap(r.rx_ts)
        nlos_db = r.rx_pwr - r.fp_pwr

        # クロック比 α_j = ΔT_j / Δt
        prev = ns.last_pkt.get(j)
        if prev is not None:
            dT = P.ts_diff(pkt.tx_ts, prev[1].tx_ts)
            dt = t_j - prev[0]
            if 0 < dt < 0.5 * P.TICK_HZ and dT > 0:
                a_new = dT / dt
                a_old = ns.alpha.get(j)
                if a_old is None or abs(a_new - a_old) > 50e-6:
                    ns.alpha[j] = a_new
                else:
                    ns.alpha[j] = a_old + self.s["alpha_ema"] * (a_new - a_old)

        # 隣接ペア：直前に受信した Anchor i で、j の受信記録に同じ seq があるもの
        if ns.last_any is not None and j in ns.alpha:
            i, seq_i, t_i, nlos_i = ns.last_any
            ent = next((e for e in pkt.rx if e.anchor_id == i and e.seq == seq_i), None)
            if ent is not None and i != j and i in self.anc and 0 < t_j - t_i < 0.06 * P.TICK_HZ:
                a = ns.alpha[j]
                d_anchor_ticks = P.ts_diff(pkt.tx_ts, ent.rx_ts)
                Dij = np.linalg.norm(self.anc[i] - self.anc[j])
                meas = K_M_PER_TICK * (a * (t_j - t_i) - d_anchor_ticks) - Dij
                dtij = (t_j - t_i) * P.TICK_S
                link_ok = True
                if self.link_corr:
                    # Anchor 間リンクの偏りの補正: R_j(i) に乗った余分な遅れ（DS-TWR 距離 − 設計上の距離）を引く
                    d_twr = self.twr.link_distance(i, j, self.s.get("link_twr_min_samples", 10))
                    if d_twr is None:
                        link_ok = False          # まだ DS-TWR が無い（起動直後など）。補正なしの値は混ぜない
                        self.counters["link_uncorrected"] += 1
                    else:
                        meas -= d_twr - Dij
                if link_ok:
                    self._on_tdoa(ns, i, j, t_j * P.TICK_S, dtij, meas, max(nlos_db, nlos_i), server_t)

        ns.last_pkt[j] = (t_j, pkt, nlos_db)
        ns.last_any = (j, pkt.seq, t_j, nlos_db)

    def _on_tdoa(self, ns, i, j, t, dtij, meas, nlos_db, server_t):
        self.counters["tdoa"] += 1
        Ai, Aj = self.anc[i], self.anc[j]
        if ns.node_type == P.NODE_REF:
            self.counters["tdoa_ref"] += 1
            if nlos_db > self.s["nlos_db_threshold"]:
                return
            expect = np.linalg.norm(self.ref_pos - Aj) - np.linalg.norm(self.ref_pos - Ai)
            res = meas - expect
            b = self.bias.setdefault((i, j), [0.0, 0])
            if b[1] == 0:
                b[0] = res
            elif abs(res - b[0]) < 0.5:   # 外れ値は無視
                w = max(self.s["bias_ema"], 1.0 / (b[1] + 1))
                b[0] += w * (res - b[0])
            b[1] += 1
            return
        if ns.ekf is None:
            return
        if self.ref_corr:
            b = self.bias.get((i, j))
            if b is not None and b[1] >= self.s["bias_min_samples"]:
                meas -= b[0]
        sigma = self.s["meas_sigma_m"]
        if nlos_db > self.s["nlos_db_threshold"]:
            self.counters["nlos_flag"] += 1
            if self.s.get("nlos_drop", False):
                return            # NLOS の疑いがある測定は使わない
            sigma *= self.s["nlos_sigma_scale"]
        res = ns.ekf.update(t, Ai, Aj, dtij, meas, sigma, gate_sigma=self.s["meas_sigma_m"])
        self.counters[res] += 1
        # 5Hz で出力（Tag のローカル時刻で刻む）。output_lag_s > 0 なら、その時間だけ待ってから、
        # あとの測定も使ってなめらかにした位置を出す（出力の時刻は刻みの時刻。届くのは output_lag_s 遅れる）
        ekf = ns.ekf
        if ekf.x is not None:
            period = 1.0 / self.s["output_hz"]
            lag = float(self.s.get("output_lag_s", 0.0))
            if ns.next_out is None:
                ns.next_out = (np.floor(t / period) + 1) * period
            while ns.next_out + lag <= t:
                xy = ekf.smoothed_at(ns.next_out) if lag > 0 else ekf.state_at(ns.next_out)
                if xy is not None:
                    self.outputs.setdefault(ns.node_id, []).append((ns.next_out, xy[0], xy[1], server_t))
                ns.next_out += period
