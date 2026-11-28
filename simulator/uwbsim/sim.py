"""物理シミュレータ：Anchor / Tag / 基準点の動作を真値の世界で再現し、
サーバが受信するUDP報告（バイト列）と、評価用の真値を出力する。

モデル化しているもの
- 各ノードのクロック（初期オフセット・周波数ずれ・ランダムウォーク）、40bitタイムスタンプ
- 遅延送信の量子化（512tick）とアンテナ遅延の校正残差
- マスター基準のTDMAスロット同期（粗い同期）
- 3D距離による伝搬、受信タイムスタンプ雑音
- 他ロボット・構造物によるNLOS（正のバイアス、第1到来波電力の低下、取りこぼし増加）
- フィールドのまわりに立つ・歩く人（scenario の nlos.people。Anchor からの見通しと Anchor 同士の見通しを遮る）
- UWBの取りこぼし、UDPの欠落と遅延
"""
from __future__ import annotations

import numpy as np

from . import field as field_map
from . import protocol as P


# ---------------------------------------------------------------------------
class Clock:
    """真の時刻 t[s] → ローカル時刻[s]（ラップなし）。周波数はスーパーフレームごとに区分線形。"""

    def __init__(self, rng, ppm_sigma, rw_ppm, seg_s, n_seg):
        self.seg_s = seg_s
        ppm0 = rng.normal(0, ppm_sigma)
        steps = rng.normal(0, rw_ppm * np.sqrt(seg_s), n_seg)
        self.rate = 1.0 + 1e-6 * (ppm0 + np.cumsum(steps))           # 各区間の速度
        self.offset = rng.uniform(0, P.TS_WRAP * P.TICK_S)            # 0〜17.2秒
        self.L = self.offset + np.concatenate([[0.0], np.cumsum(self.rate * seg_s)])  # 区間開始時のローカル時刻

    def _seg(self, t):
        return int(np.clip(t // self.seg_s, 0, len(self.rate) - 1))

    def to_local(self, t):
        k = self._seg(t)
        return self.L[k] + self.rate[k] * (t - k * self.seg_s)

    def to_true(self, local):
        k = int(np.clip(np.searchsorted(self.L, local) - 1, 0, len(self.rate) - 1))
        return k * self.seg_s + (local - self.L[k]) / self.rate[k]


def to_ticks(local_s: float) -> int:
    return int(round(local_s * P.TICK_HZ))


# ---------------------------------------------------------------------------
def make_trajectory(rng, field, margin, speed, amax, duration, dt=0.005, pause_s=0.0):
    """ランダムなウェイポイントへ、加速度制限付きで向かう2D軌跡。
    pause_s > 0 なら、ウェイポイントで止まって pause_s 秒じっとしてから次へ向かう（止まっては動くロボット）"""
    n = int(duration / dt) + 2
    pos = np.zeros((n, 2))
    lo, hi = np.array([margin, margin]), np.array(field) - margin
    p = rng.uniform(lo, hi)
    v = np.zeros(2)
    wp = rng.uniform(lo, hi)
    hold = 0
    for k in range(n):
        if hold > 0:
            hold -= 1
            pos[k] = p
            continue
        d = wp - p
        dist = np.linalg.norm(d)
        if pause_s > 0 and dist < 0.01:
            p, v = wp.copy(), np.zeros(2)          # 着いた: 止まる
            hold = int(pause_s / dt)
            wp = rng.uniform(lo, hi)
            pos[k] = p
            continue
        if pause_s <= 0 and dist < 0.3:
            wp = rng.uniform(lo, hi)
            d = wp - p
            dist = np.linalg.norm(d)
        vdes = d / max(dist, 1e-9) * min(speed, np.sqrt(2 * amax * dist))
        dv = vdes - v
        dvn = np.linalg.norm(dv)
        if dvn > amax * dt:
            dv *= amax * dt / dvn
        v = v + dv
        p = np.clip(p + v * dt, lo, hi)
        pos[k] = p
    return dt, pos


def seg_intersect(a, b, c, d):
    """2D線分 ab と cd の交点のパラメータ s（ab上、0..1）を返す。交わらなければ None。"""
    r, s_ = b - a, d - c
    den = r[0] * s_[1] - r[1] * s_[0]
    if abs(den) < 1e-12:
        return None
    ac = c - a
    t = (ac[0] * s_[1] - ac[1] * s_[0]) / den
    u = (ac[0] * r[1] - ac[1] * r[0]) / den
    if 0 <= t <= 1 and 0 <= u <= 1:
        return t
    return None


def perimeter_point(u, w, h, off):
    """フィールドを off だけ外へ広げた長方形のまわりを反時計回りに u [m] 進んだ点。左下の角が u = 0。"""
    u = u % (2 * (w + h + 4 * off))
    x0, y0, x1, y1 = -off, -off, w + off, h + off
    if u < x1 - x0:
        return np.array([x0 + u, y0])
    u -= x1 - x0
    if u < y1 - y0:
        return np.array([x1, y0 + u])
    u -= y1 - y0
    if u < x1 - x0:
        return np.array([x1 - u, y1])
    u -= x1 - x0
    return np.array([x0, y1 - u])


def make_people(scenario, anchor_pos, dt=0.05):
    """フィールドのまわりの人（審判・操作する人・観客）のリスト。scenario["nlos"]["people"] がなければ空。
    人は円柱（height_m, radius_m）。static は立ちっぱなしの位置 [[x, y], ...]。
    walkers は、フィールドのまわり（ring_m 以内の外側）を歩く人の数で、speed_range の速さで歩き、
    pause_s 秒ほど立ち止まっては次へ向かう。次の行き先は、near_anchor_prob の確率で Anchor のそば（角で立ち話をする人）、
    そうでなければまわりのどこか。フィールドの中には入らない（人は決まった線の上を歩くので、ここでは経路を横切らせない）。
    乱数は本体と別の列を使う（人を足しても、人がいないときの結果は 1 バイトも変わらない）。"""
    cfg = scenario["nlos"].get("people")
    if not cfg:
        return []
    h, r = float(cfg.get("height_m", 1.75)), float(cfg.get("radius_m", 0.25))
    out = [dict(kind="static", pos=np.array(p, float), height=h, radius=r) for p in cfg.get("static") or []]
    nwalk = int(cfg.get("walkers", 0))
    if nwalk <= 0:
        return out
    w, hh = scenario["field"]
    rng = np.random.default_rng([int(scenario["seed"]), 7919])
    ring = float(cfg.get("ring_m", 1.0))
    sp = cfg.get("speed_range", [0.3, 1.0])
    pause = float(cfg.get("pause_s", 4.0))
    p_near = float(cfg.get("near_anchor_prob", 0.3))
    n = int((scenario["duration_s"] + 1.0) / dt) + 2
    for _ in range(nwalk):
        off = rng.uniform(0.4, max(0.4, ring))
        per = 2 * (w + hh + 4 * off)
        grid = np.array([perimeter_point(u, w, hh, off) for u in np.linspace(0, per, 2000, endpoint=False)])
        u = rng.uniform(0, per)
        target, v, hold = u, rng.uniform(*sp), 0
        pos = np.zeros((n, 2))
        for k in range(n):
            if hold > 0:
                hold -= 1
            else:
                delta = (target - u + per / 2) % per - per / 2
                step = v * dt
                if abs(delta) <= step:
                    u, hold = target, int(pause * rng.uniform(0.5, 1.5) / dt)
                    if anchor_pos and rng.random() < p_near:
                        a = np.array(anchor_pos[rng.integers(len(anchor_pos))][:2], float)
                        target = (np.argmin(np.linalg.norm(grid - a, axis=1)) * per / 2000 + rng.normal(0, 0.3)) % per
                    else:
                        target = rng.uniform(0, per)
                    v = rng.uniform(*sp)
                else:
                    u += step * np.sign(delta)
            pos[k] = perimeter_point(u, w, hh, off)
        out.append(dict(kind="walker", dt=dt, traj=pos, height=h, radius=r))
    return out


# ---------------------------------------------------------------------------
class Simulator:
    def __init__(self, scenario: dict, server_cfg: dict):
        self.sc = scenario
        self.cfg = server_cfg
        self.rng = np.random.default_rng(scenario["seed"])
        rng = self.rng
        nz = scenario["noise"]
        self.SF = server_cfg["timing"]["superframe_s"]
        self.SLOT = server_cfg["timing"]["slot_s"]
        self.dur = scenario["duration_s"]
        self.n_sf = int(self.dur / self.SF)
        nseg = self.n_sf + 4

        def mk_clock():
            return Clock(rng, nz["clock_ppm_sigma"], nz["clock_rw_ppm_per_sqrt_s"], self.SF, nseg)

        m2s = 1.0 / P.C
        # Anchor（真値）
        na = scenario["num_anchors"]
        self.anchors = []
        for a in server_cfg["anchors"][:na]:
            self.anchors.append(dict(
                id=a["id"],
                pos=np.array(a["pos"]) + rng.normal(0, nz["anchor_survey_sigma_m"], 3) * [1, 1, 0.5],
                clock=mk_clock(),
                tx_err=rng.normal(0, nz["ant_delay_err_sigma_m"]) * m2s,
                rx_err=rng.normal(0, nz["ant_delay_err_sigma_m"]) * m2s,
            ))
        # 受信ノード（Tag と 基準点）
        field = scenario["field"]
        mo = scenario["motion"]
        self.rx_nodes = []
        for t in server_cfg["tags"]:
            dt, traj = make_trajectory(rng, field, mo["margin_m"], rng.uniform(*mo["speed_range"]),
                                       mo["accel_max"], self.dur + 1.0, pause_s=mo.get("pause_s", 0.0))
            self.rx_nodes.append(dict(
                type=P.NODE_TAG, id=t["id"], dt=dt, traj=traj,
                z=t["antenna_z"] + rng.normal(0, nz["tag_height_err_sigma_m"]),
                clock=mk_clock(), rx_err=rng.normal(0, nz["tag_ant_delay_err_sigma_m"]) * m2s,
            ))
        ref = server_cfg["reference"]
        rp = np.array(ref["pos"]) + rng.normal(0, nz["ref_survey_sigma_m"], 3) * [1, 1, 0.5]
        self.rx_nodes.append(dict(type=P.NODE_REF, id=ref["id"], dt=None, traj=rp[:2], z=rp[2],
                                  clock=mk_clock(), rx_err=rng.normal(0, nz["tag_ant_delay_err_sigma_m"]) * m2s))
        # 電波を遮る構造物: scenario の nlos.obstacles があればそれ、なければ field.yaml（ルールブック図3-1）の構造物の辺
        obs = scenario["nlos"].get("obstacles")
        if obs is None:
            obs = field_map.obstacles(field_map.load())
        self.obstacles = [(np.array(o["p0"], float), np.array(o["p1"], float), o["height"]) for o in obs]
        self.people = make_people(scenario, [a["pos"] for a in self.anchors])

    # ---- 幾何 ------------------------------------------------------------
    def node_pos(self, node, t):
        if node["dt"] is None:
            return np.array([*node["traj"], node["z"]])
        k = t / node["dt"]
        i = int(np.clip(k, 0, len(node["traj"]) - 2))
        f = k - i
        xy = node["traj"][i] * (1 - f) + node["traj"][i + 1] * f
        return np.array([xy[0], xy[1], node["z"]])

    def blocked(self, rx_node, p_rx, p_anc, t):
        """受信ノードとAnchorの間の経路が、他ロボットか構造物で遮られているか。"""
        nl = self.sc["nlos"]
        a2, b2 = p_rx[:2], p_anc[:2]
        ab = b2 - a2
        L2 = ab @ ab
        for q in self.rx_nodes:
            if q is rx_node or q["type"] != P.NODE_TAG:
                continue
            pq = self.node_pos(q, t)
            s = np.clip((pq[:2] - a2) @ ab / L2, 0, 1)
            if np.linalg.norm(a2 + s * ab - pq[:2]) < nl["robot_body_radius_m"] and 0.02 < s < 0.98:
                z_ray = p_rx[2] + s * (p_anc[2] - p_rx[2])
                if z_ray < q["z"] + nl["robot_body_extra_h_m"]:
                    return True
        if self.people and self.blocked_by_people(p_rx, p_anc, t):
            return True
        for c, d, h in self.obstacles:
            s = seg_intersect(a2, b2, c, d)
            if s is not None and p_rx[2] + s * (p_anc[2] - p_rx[2]) < h:
                return True
        return False

    def person_pos(self, person, t):
        """人の位置（x, y）[m]"""
        if person["kind"] == "static":
            return person["pos"]
        k = t / person["dt"]
        i = int(np.clip(k, 0, len(person["traj"]) - 2))
        f = k - i
        return person["traj"][i] * (1 - f) + person["traj"][i + 1] * f

    def blocked_by_people(self, p_a, p_b, t):
        """2 点（3D）の見通しが、人（円柱）に遮られているか。Tag と Anchor の間にも、Anchor 同士にも使う。"""
        a2, b2 = p_a[:2], p_b[:2]
        ab = b2 - a2
        L2 = ab @ ab
        if L2 < 1e-12:
            return False
        for pe in self.people:
            pq = self.person_pos(pe, t)
            s = np.clip((pq - a2) @ ab / L2, 0, 1)
            if np.linalg.norm(a2 + s * ab - pq) < pe["radius"] and 0.02 < s < 0.98:
                if p_a[2] + s * (p_b[2] - p_a[2]) < pe["height"]:
                    return True
        return False

    def link_excess(self, id_a, id_b, t) -> float:
        """Anchor 同士のリンクの余分な飛行距離 [m]（両方向で同じ）。
        机の上の試験（2026-11-24）で、人の動きなどで Anchor 間の距離が数分のうちに 10〜27cm 変わったのを再現する。
        scenario の anchor_link_excess: [{anchors: [i, j], start_s, end_s（省略可）, extra_m}]"""
        e = 0.0
        for x in self.sc.get("anchor_link_excess") or []:
            if {id_a, id_b} == set(x["anchors"]) and x.get("start_s", 0.0) <= t < x.get("end_s", float("inf")):
                e += float(x["extra_m"])
        return e

    # ---- 実行 -------------------------------------------------------------
    def run(self):
        rng, nz, nl = self.rng, self.sc["noise"], self.sc["nlos"]
        toa_s = nz["toa_sigma_m"] / P.C
        cfg_ver = self.cfg["cfg_ver"]
        na = len(self.anchors)
        # Anchor の状態
        last_rx = [dict() for _ in range(na)]          # j -> {i: (seq, rx_ticks, local_s)}
        last_master = [None] * na                       # (master_rx_local_s, sf_index)
        reports = []                                    # (server_time, bytes)
        udp_seq = {id(n): 0 for n in self.rx_nodes}
        stats = dict(uwb_tx=0, uwb_rx=0, nlos=0, lost=0, udp_lost=0, anchor_link_nlos=0)
        anchor_link_people = bool((nl.get("people") or {}).get("anchor_links", True))
        master_base = self.anchors[0]["clock"].to_local(0.01)

        for k in range(self.n_sf):
            node_recs = {id(n): [] for n in self.rx_nodes}
            for j, A in enumerate(self.anchors):
                clk = A["clock"]
                flags = 0
                # 送信時刻（ローカル）を決める
                if j == 0:
                    tx_local_nom = master_base + k * self.SF
                    flags |= P.AnchorPacket.FLAG_MASTER
                else:
                    lm = last_master[j]
                    if lm is None:
                        continue
                    base, kk = lm
                    if kk != k:
                        flags |= P.AnchorPacket.FLAG_SYNC_LOST
                    tx_local_nom = base + (k - kk) * self.SF + j * self.SLOT
                tx_ticks = (to_ticks(tx_local_nom) // P.DX_TIME_RES) * P.DX_TIME_RES
                tx_local = tx_ticks * P.TICK_S
                t_emit = clk.to_true(tx_local) + A["tx_err"]           # 実際にアンテナから出る時刻
                if t_emit > self.dur + 0.5:
                    continue
                # パケットの中身（受信記録は直近1スーパーフレーム以内）
                rx_entries = []
                for i, (sq, rts, rloc) in sorted(last_rx[j].items()):
                    if tx_local - rloc < self.SF:
                        rx_entries.append(P.RxEntry(self.anchors[i]["id"], sq, rts))
                pkt = P.AnchorPacket(cfg_ver, A["id"], k & 0xFF, tx_ticks & P.TS_MASK, flags, rx_entries)
                frame = P.build_frame(k, 0x1000 + A["id"], pkt.encode())
                stats["uwb_tx"] += 1

                # 他のAnchorでの受信（Anchor間は見通しありと仮定。anchor_link_excess で余分な遅れを足せる）
                for i, B in enumerate(self.anchors):
                    if i == j or rng.random() < nz["link_loss"]:
                        continue
                    blk = bool(self.people) and anchor_link_people and self.blocked_by_people(A["pos"], B["pos"], t_emit)
                    if blk:
                        stats["anchor_link_nlos"] += 1
                        if rng.random() < nl["extra_loss"]:
                            continue
                    t_arr = t_emit + (np.linalg.norm(B["pos"] - A["pos"]) + self.link_excess(A["id"], B["id"], t_emit)
                                      + (rng.exponential(nl["bias_mean_m"]) if blk else 0.0)) / P.C
                    loc = B["clock"].to_local(t_arr) + B["rx_err"] + rng.normal(0, toa_s)
                    last_rx[i][j] = (k & 0xFF, to_ticks(loc) & P.TS_MASK, loc)
                    if j == 0:
                        last_master[i] = (loc - B["rx_err"], k)   # スロット同期用（粗い同期なので誤差は無視できる）

                # Tag・基準点での受信
                for n in self.rx_nodes:
                    p_rx = self.node_pos(n, t_emit)
                    d = np.linalg.norm(A["pos"] - p_rx)
                    is_nlos = self.blocked(n, p_rx, A["pos"], t_emit)
                    loss = nz["link_loss"] + (nl["extra_loss"] if is_nlos else 0.0)
                    if rng.random() < loss:
                        stats["lost"] += 1
                        continue
                    bias = rng.exponential(nl["bias_mean_m"]) if is_nlos else 0.0
                    t_arr = t_emit + (d + bias) / P.C
                    loc = n["clock"].to_local(t_arr) + n["rx_err"] + rng.normal(0, toa_s)
                    rx_pwr = -45.0 - 20 * np.log10(max(d, 0.3)) + rng.normal(0, 1.0)
                    drop = rng.uniform(*nl["fp_drop_db"]) if is_nlos else abs(rng.normal(0, 1.2))
                    fp_pwr = rx_pwr - drop
                    # RPi側：フレームを検証してペイロードを取り出す
                    _, _, payload = P.parse_frame(frame)
                    node_recs[id(n)].append(P.RxRecord(to_ticks(loc) & P.TS_MASK, fp_pwr, rx_pwr,
                                                       int(np.clip(255 - 12 * drop, 0, 255)), 0, payload))
                    stats["uwb_rx"] += 1
                    stats["nlos"] += int(is_nlos)

            # スーパーフレームの終わりに、各RPiが報告をUDPで送る
            t_send = (k + 1) * self.SF
            for n in self.rx_nodes:
                recs = node_recs[id(n)]
                if not recs:
                    continue
                rep = P.Report(n["type"], n["id"], udp_seq[id(n)], int(t_send * 1000), recs)
                udp_seq[id(n)] += 1
                if rng.random() < nz["udp_loss"]:
                    stats["udp_lost"] += 1
                    continue
                reports.append((t_send + rng.uniform(*nz["udp_latency_ms"]) / 1000, rep.encode()))

        reports.sort(key=lambda x: x[0])
        return reports, self.truth(), stats

    def truth(self):
        """評価用の真値。Tagごとに、真の時刻・Tagのローカル時刻・位置の対応表。"""
        out = {}
        ts = np.arange(0, self.dur, 0.01)
        for n in self.rx_nodes:
            if n["type"] != P.NODE_TAG:
                continue
            loc = np.array([n["clock"].to_local(t) for t in ts])
            xy = np.array([self.node_pos(n, t)[:2] for t in ts])
            out[n["id"]] = dict(t=ts, local=loc, xy=xy, z=n["z"])
        return out
