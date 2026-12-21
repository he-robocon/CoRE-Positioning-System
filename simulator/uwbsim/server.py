"""測位サーバ：Tag・基準点からの観測だけを入力に位置を推定する。層の分け方は docs/UPPER_LAYER.md。

実機のサーバでもそのまま使える構成にしてある（入力は UDP の生バイト列と受信時刻のみ。feed）。

層とこのファイルの役割
  L1 観測   observation.py   UDP の報告（バイト列）→ RxEvent。Server.feed が使う。無線を取り替えるときはここのアダプタだけ書く
                             （観測を直接渡すなら Server.feed_events）
  L2 測定   measure.py       RxEvent → Measurement（クロック比 α・TDoA3・Anchor 間リンクの補正・距離のオフセット）
  L3 校正   このファイル      基準点ならペアごとのバイアス b_ij を推定、Tag なら補正（自己校正の観測集めは selfcal.py）
  L4 推定   TagEKF           補正した TDoA を EKF に入れて、5Hz で出力
Server は、この 4 つをつなぐだけ（監視用の数え上げと、保存・読み込みもここ）。
"""
from __future__ import annotations

import collections
import math
from dataclasses import dataclass, field

import numpy as np

from . import observation as O
from . import protocol as P
from .calib import AnchorTWR
from .measure import K_M_PER_TICK, MeasurementBuilder, Unwrapper  # noqa: F401  （Unwrapper は以前ここにあった）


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

    def _limit_speed(self):
        """推定する速さに上限をかける（solver.max_speed_mps。0 や未設定は上限なし）。上限をこえた速度は、向きを保ったまま上限の速さにする。
        加速度の想定（accel_sigma）は速度の変わりやすさで、これは速さそのものの上限。動いている間に設定を変えても、次の予測からすぐ効く"""
        cap = float(self.cfg.get("max_speed_mps", 0.0) or 0.0)
        if cap > 0.0 and self.x is not None:
            sp = math.hypot(self.x[2], self.x[3])
            if sp > cap:
                self.x[2:] *= cap / sp

    # 予測
    def predict(self, t):
        dt = t - self.t
        if dt <= 0:
            return
        self._limit_speed()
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
        self._limit_speed()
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
    link: object = None                              # measure.LinkState（クロック比などの測定の状態）。Server が入れる
    ekf: TagEKF | None = None
    next_out: float | None = None
    # 監視用（リアルタイムサーバで使う）
    reports: int = 0
    records: int = 0
    last_server_t: float = 0.0
    last_udp_seq: int | None = None
    udp_lost: int = 0
    nlos_records: int = 0

    @property
    def alpha(self) -> dict:
        """Anchor ごとのクロック比（デバッグ表示用）"""
        return self.link.alpha if self.link is not None else {}


class Server:
    def __init__(self, cfg: dict, reference_correction: bool | None = None):
        self.cfg = cfg
        s = cfg["solver"]
        self.s = s
        self.ref_corr = s["reference_correction"] if reference_correction is None else reference_correction
        self.anc = {a["id"]: np.array(a["pos"], float) for a in cfg["anchors"]}
        # 基準点（複数でもよい）。設定の references（なければ reference 1 つ）。node_id → 位置
        refs = cfg.get("references") or [cfg["reference"]]
        self.refs: dict[int, np.ndarray] = {int(r["id"]): np.array(r["pos"], float) for r in refs}
        self.ref_pos = next(iter(self.refs.values()))         # 互換: 最初の基準点の位置
        # フィールドの構造物で遮られると予想した測定は、雑音を大きく見積もる（solver.map_nlos_sigma_scale。0 で無効）。
        # 電波の強さの差（nlos_db_threshold）だけでは見分けられない遮りも、地図から予想できる
        self.map_scale = float(s.get("map_nlos_sigma_scale", 0.0))
        self.occluder = None
        if self.map_scale > 0:
            from . import field as _field
            # リーグ（CoRE-1 / CoRE-2）で違うフィールドの形。設定に field_file がなければ config/field.yaml
            self.occluder = _field.Occluder.from_field(_field.load(cfg.get("field_file")))
        self.bias_by_ref: dict[int, dict] = {rid: {} for rid in self.refs}    # 基準点ごとの (i, j) -> [推定値, 標本数]
        self.tag_z = {t["id"]: t["antenna_z"] for t in cfg["tags"] if t.get("enabled", True)}      # 使わない Tag（enabled: false）は追跡しない
        self.nodes: dict[tuple, NodeState] = {}
        self.bias: dict[tuple, list] = {}                 # (i, j) -> [推定値, 標本数]。基準点ごとの値を合わせたもの（Tag の補正に使う）
        self.anchor_seen: dict[tuple, float] = {}         # 重複除去・監視用 (anchor_id, seq) -> 最初に受信した時刻
        self.bias_dropped: list[int] = []
        self.anchor_status: dict[int, dict] = {}
        # Anchor 間リンクの偏りの補正（2026-11-24 の机の上の試験で、Anchor 間の距離が数分で 10〜27cm 変わり、
        # TDoA のずれの主な原因だった。simulator/test_link_bias.py）
        self.link_corr = bool(s.get("link_correction", True))
        self.rx_hook = None          # 受信 1 件ごとに rx_hook(ノード, RxEvent) を呼ぶ（電波強度のマップ用。見るだけで、測位には使わない）
        self.collector = None        # 自己校正の観測（selfcal.EpochCollector）。使うときだけ入れる
        # Anchor ごとの距離のオフセット f_k [m]（自己校正で求める。TDoA(i→j) から f_j − f_i を引く）。リンクの補正と一緒のときだけ使える
        # （f はリンクの補正をかけた TDoA に対して定義している）。基準点補正で学習する b_ij は、これを引いたあとの残り
        self.range_offsets = {int(k): float(v) for k, v in (cfg.get("range_offsets") or {}).items()} if self.link_corr else {}
        # Anchor同士のDS-TWR（座標の校正・移動の検知・リンクの偏りの補正）
        self.twr = AnchorTWR(window_s=float(s.get("link_twr_window_s", 5.0)))
        self.outputs: dict[int, list] = {}                # tag_id -> [(tag_local_s, x, y, server_t)]
        self.counters = dict(reports=0, records=0, bad=0, tdoa=0, tdoa_ref=0, ok=0, reject=0, init=0, nlos_flag=0,
                             dup_anchor_pkts=0, uniq_anchor_pkts=0, link_uncorrected=0)
        # L2: 観測 → 測定。リンクの補正（DS-TWR）と距離のオフセットも、ここで掛ける
        self.meas = MeasurementBuilder(self.anc, self.twr, s, self.range_offsets, self.counters)

    # ---- 基準点補正の値（保存・読み込み）------------------------------------
    BIAS_WEIGHT_CAP = 200      # 合わせるときの 1 つの基準点の重みの上限（長く動いた 1 台が他を押しのけないように）

    def _combine_pair(self, k):
        """基準点ごとの b_ij を合わせて self.bias[k] にする。使える（標本数が bias_min_samples 以上の）基準点があれば
        その平均（標本数の重み、上限 BIAS_WEIGHT_CAP）、なければ全部の平均。標本数は合計"""
        ents = [t[k] for t in self.bias_by_ref.values() if k in t]
        if not ents:
            self.bias.pop(k, None)
            return
        use = [e for e in ents if e[1] >= self.s["bias_min_samples"]] or ents
        w = [max(min(e[1], self.BIAS_WEIGHT_CAP), 1) for e in use]
        self.bias[k] = [sum(wi * e[0] for wi, e in zip(w, use)) / sum(w), sum(e[1] for e in use)]

    def _combine_all(self):
        self.bias = {}
        for k in {k for t in self.bias_by_ref.values() for k in t}:
            self._combine_pair(k)

    def set_references(self, refs: list[dict]):
        """基準点の一覧を入れ替える（[{id, pos}]）。位置が変わった（または新しい）基準点の学習済みの値は捨て、
        位置が同じものは残す。測位の状態（Tag の EKF など）は作り直さない"""
        new = {int(r["id"]): np.array(r["pos"], float) for r in refs}
        tabs = {}
        for rid, pos in new.items():
            old = self.refs.get(rid)
            same = old is not None and bool(np.linalg.norm(old - pos) <= 0.001)
            tabs[rid] = self.bias_by_ref.get(rid, {}) if same else {}
        self.refs, self.bias_by_ref = new, tabs
        self.ref_pos = next(iter(new.values()))
        self._combine_all()

    def bias_state(self) -> dict:
        """学習したペアごとのバイアスを、保存できる形で返す。前提にした Anchor 座標・基準点の位置も入れる"""
        return dict(
            anchors={str(k): [float(x) for x in v] for k, v in self.anc.items()},
            ref_pos=[float(x) for x in self.ref_pos],       # 互換（基準点 1 つだった頃の形）
            link_correction=self.link_corr,
            range_offsets={str(k): float(v) for k, v in sorted(self.range_offsets.items())},
            pairs=[[int(i), int(j), float(b[0]), int(b[1])] for (i, j), b in sorted(self.bias.items())],
            references={str(rid): dict(pos=[float(x) for x in self.refs[rid]],
                                       pairs=[[int(i), int(j), float(b[0]), int(b[1])] for (i, j), b in sorted(t.items())])
                        for rid, t in self.bias_by_ref.items()},
        )

    def load_bias(self, state: dict, tol_m: float = 0.001) -> str | None:
        """bias_state() で保存した値を読み込む。Anchor 座標が今の設定と違えば読み込まず、理由を返す（置き直したあとの
        古い補正値を使わないため）。基準点は 1 つずつ見て、位置が今の設定と同じものだけ読み込む（違うものは捨てる。
        1 つも読み込めなければ理由を返す）。読み込めたら None"""
        anchors = {int(k): np.array(v, float) for k, v in state.get("anchors", {}).items()}
        # NaN でも「違う」になるよう、<= の否定で比べる
        if set(anchors) != set(self.anc) or any(not np.linalg.norm(anchors[k] - self.anc[k]) <= tol_m for k in anchors):
            return "anchors differ from the config"
        # 距離のオフセットを引いたあとの残りを学習した値なので、オフセットが違えば使えない（書かれていなければ「なし」）
        saved_off = {int(k): float(v) for k, v in (state.get("range_offsets") or {}).items()}
        if any(not abs(saved_off.get(k, 0.0) - self.range_offsets.get(k, 0.0)) <= tol_m for k in set(saved_off) | set(self.range_offsets)):
            return "range offsets differ from the config"
        # リンクの偏りの補正の有無で、学習される値が違う。書かれていない値は、補正を入れる前に保存したもの
        if bool(state.get("link_correction", False)) != self.link_corr:
            return f"learned with link_correction={bool(state.get('link_correction', False))}, the config has {self.link_corr}"
        saved = state.get("references")
        if saved is None:       # 基準点が 1 つだった頃の形: 最初の基準点の値として読む
            saved = {str(next(iter(self.refs))): dict(pos=state.get("ref_pos", [np.nan] * 3), pairs=state.get("pairs", []))}
        tabs, dropped = {rid: {} for rid in self.refs}, []
        for rid_s, ent in saved.items():
            rid = int(rid_s)
            pos = np.array(ent.get("pos", [np.nan] * 3), float)
            if rid in self.refs and np.linalg.norm(pos - self.refs[rid]) <= tol_m:
                tabs[rid] = {(int(i), int(j)): [float(v), int(n)] for i, j, v, n in ent.get("pairs", [])}
            else:
                dropped.append(rid)
        if dropped and not any(tabs.values()):
            return "reference position differs from the config"
        self.bias_by_ref = tabs
        self._combine_all()
        self.bias_dropped = dropped          # 位置が違って読み込まなかった基準点
        return None

    def reset_bias(self, ref_id: int | None = None):
        """学習した値を消す。ref_id を指定すればその基準点だけ"""
        if ref_id is None:
            self.bias_by_ref = {rid: {} for rid in self.refs}
        elif int(ref_id) in self.bias_by_ref:
            self.bias_by_ref[int(ref_id)] = {}
        self._combine_all()

    # ---- Tag の高さ（ライブで入力する）--------------------------------------
    def set_tag(self, tag_id: int, z: float | None):
        """Tag の高さ z [m] を入れる（z = None でその Tag の登録を消す）。すでに報告してきている Tag は、
        高さが変わったときだけ推定器（TagEKF）を作り直す（高さが違えば幾何が違うので、以前の推定は使えない。
        同じ高さなら何もしない）。まだ登録のなかった Tag（報告は来ていた）には、推定器を作って測位を始める"""
        tag_id = int(tag_id)
        ns = self.nodes.get((P.NODE_TAG, tag_id))
        if z is None:
            self.tag_z.pop(tag_id, None)
            if ns is not None:
                ns.ekf = None
            self.outputs.pop(tag_id, None)
            return
        z = float(z)
        changed = self.tag_z.get(tag_id) != z
        self.tag_z[tag_id] = z
        if ns is not None and (ns.ekf is None or changed):
            ns.ekf = TagEKF(z, self.s, self.anc)
            ns.next_out = None

    def reset_tag(self, tag_id: int) -> bool:
        """その Tag の測位をやり直す（推定器 TagEKF を作り直し、出力の記録を捨てる）。高さ・登録はそのまま。
        基準点バイアス・Anchor の校正には触らない。推定器のない Tag（未登録・使わない）は何もせず False"""
        tag_id = int(tag_id)
        z = self.tag_z.get(tag_id)
        ns = self.nodes.get((P.NODE_TAG, tag_id))
        if z is None or ns is None or ns.ekf is None:
            return False
        ns.ekf = TagEKF(z, self.s, self.anc)
        ns.next_out = None
        self.outputs.pop(tag_id, None)
        return True

    # ---- 入力 -------------------------------------------------------------
    def feed(self, server_t: float, data: bytes):
        """UDP の報告のバイト列を 1 つ入れる（L1 のアダプタで観測にしてから feed_events）"""
        rep = O.decode_report(server_t, data)
        if rep is None:
            self.counters["bad"] += 1
            return
        self.feed_events(rep.info, rep.events)

    def feed_events(self, info: O.ReportInfo, events):
        """観測（報告 1 つぶん）を入れる。無線のアダプタは、バイト列ではなく観測をここへ渡せばよい"""
        self.counters["reports"] += 1
        key = info.node
        if key not in self.nodes:
            ns = NodeState(key[0], key[1], link=self.meas.state(key))
            if key[0] == P.NODE_TAG and key[1] in self.tag_z:
                ns.ekf = TagEKF(self.tag_z[key[1]], self.s, self.anc)
            self.nodes[key] = ns
        ns = self.nodes[key]
        ns.reports += 1
        ns.records += info.n_records
        ns.last_server_t = info.server_t
        if ns.last_udp_seq is not None:
            gap = (info.udp_seq - ns.last_udp_seq - 1) & 0xFFFF
            if gap < 1000:
                ns.udp_lost += gap
        ns.last_udp_seq = info.udp_seq
        for ev in events:
            if ev.rx_pwr - ev.fp_pwr > self.s["nlos_db_threshold"]:
                ns.nlos_records += 1
            if ev.frame is None:
                self.counters["bad"] += 1
                continue
            self.counters["records"] += 1
            if self.rx_hook is not None:
                self.rx_hook(key, ev)
            self._anchor_monitor(ev.frame, ev.server_t)
            m = self.meas.process(ev)
            if m is not None:
                self._on_measurement(ns, m)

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
        st["sync_lost"] += bool(pkt.flags & O.FLAG_SYNC_LOST)
        st["cfg_mismatch"] += pkt.cfg_ver != self.cfg["cfg_ver"]
        self.twr.add(pkt, server_t)

    # ---- 測定 1 本ごとの処理（L3 校正・L4 推定）-----------------------------------
    def _on_measurement(self, ns: NodeState, m):
        if self.collector is not None and m.q_link is not None:
            # 自己校正（selfcal.py）用に、Anchor の座標に依存しない値 q = c·(α·Δt − 返信時間) − d_TWR を貯める
            z = ns.ekf.z if ns.ekf is not None else (self.refs[ns.node_id][2] if ns.node_id in self.refs else None)
            if z is not None:
                self.collector.add((ns.node_type, ns.node_id), float(z), m.i, m.j, m.t, m.q_link)
        self._on_tdoa(ns, m.i, m.j, m.t, m.dt_ij, m.value, m.nlos_db, m.server_t)

    def _on_tdoa(self, ns, i, j, t, dtij, meas, nlos_db, server_t):
        self.counters["tdoa"] += 1
        Ai, Aj = self.anc[i], self.anc[j]
        if ns.node_type == P.NODE_REF:
            self.counters["tdoa_ref"] += 1
            rid = ns.node_id
            if rid not in self.refs:
                if len(self.refs) != 1:
                    self.counters["ref_unknown"] = self.counters.get("ref_unknown", 0) + 1     # 設定にない基準点
                    return
                rid = next(iter(self.refs))        # 基準点が 1 つなら、node_id が違っても（以前と同じく）その基準点として扱う
            if nlos_db > self.s["nlos_db_threshold"]:
                return
            ref_pos = self.refs[rid]
            expect = np.linalg.norm(ref_pos - Aj) - np.linalg.norm(ref_pos - Ai)
            res = meas - expect
            b = self.bias_by_ref[rid].setdefault((i, j), [0.0, 0])
            if b[1] == 0:
                b[0] = res
            elif abs(res - b[0]) < 0.5:   # 外れ値は無視
                w = max(self.s["bias_ema"], 1.0 / (b[1] + 1))
                b[0] += w * (res - b[0])
            b[1] += 1
            self._combine_pair((i, j))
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
        if self.occluder is not None and ns.ekf.x is not None:
            pe = (ns.ekf.x[0], ns.ekf.x[1], ns.ekf.z)
            if self.occluder.blocked(pe, Ai) or self.occluder.blocked(pe, Aj):
                self.counters["map_nlos"] = self.counters.get("map_nlos", 0) + 1
                sigma = max(sigma, self.s["meas_sigma_m"] * self.map_scale)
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
