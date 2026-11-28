#!/usr/bin/env python3
"""実機試験の「練習用ログ」を作る（RPi 1台・Anchor 4台の試験日をシミュレーションで再現）

RPi を REF → P1 → P2 … と順番に置き、置いたらマーカー（ラベル）、持ち上げる前に MOVE を入れる。
出力（実機と同じ形式なので、そのまま calib_antenna.py / evaluate_points.py に渡せる）:
  OUT/session.log                 サーバが受信した UDP の生データ
  OUT/session.log.markers.jsonl   マーカー
  OUT/truth.yaml                  シミュレーションの真値（Anchor のアンテナ遅延のずれ δ など）

  python3 simulate_session.py --points points.example.yaml --out sim_session
"""
from __future__ import annotations

import argparse
import copy
import os
import sys

import numpy as np

import ftcommon as F
from uwbsim.sim import Simulator

SCENARIO = os.path.join(F.ROOT, "simulator", "config", "scenario.yaml")


def build(points, cfg, num_anchors=4, dwell_ref=40.0, dwell=20.0, move_s=5.0, seed=7,
          ant_err_m=0.08, survey_m=0.005, mark_delay=1.5, structures=False):
    """structures: フィールドの構造物（simulator/config/field.yaml）で見通しが遮られる世界にするか。既定は遮りなし。
    これは「評価の手順（校正・基準点補正・静止点の評価）が、真値を取り戻せるか」を確かめるためのシミュレーションなので、
    構造物による系統的なずれ（2026-11-28 に図どおりの構造物にしたら、構造物のそばの点で 10〜24cm のずれが出た）を混ぜない。
    構造物の影響は simulator/test_motion.py・test_field.py で見る"""
    sc = F.load_yaml(SCENARIO)
    sc = copy.deepcopy(sc)
    if not structures:
        sc["nlos"]["obstacles"] = []
    sc["seed"] = seed
    sc["num_anchors"] = num_anchors
    sc["noise"]["ant_delay_err_sigma_m"] = ant_err_m
    sc["noise"]["anchor_survey_sigma_m"] = survey_m
    sc["noise"]["tag_height_err_sigma_m"] = 0.005
    sc["noise"]["ref_survey_sigma_m"] = 0.0

    tag_id = int(points["tag_id"])
    cfg = F.with_tag(cfg, tag_id, points["antenna_z"])
    cfg["tags"] = [t for t in cfg["tags"] if t["id"] == tag_id]

    # 置く順番と滞在時間
    ref = points["reference"]
    stops = [(str(ref.get("label", "REF")).upper(), np.array(ref["pos"][:2], float), dwell_ref, float(ref["pos"][2]))]
    for p in points["points"]:
        stops.append((str(p["label"]).upper(), np.array([p["x"], p["y"]], float), dwell, float(points["antenna_z"])))

    dt = 0.005
    t0 = 2.0                    # 最初の 2 秒は持って歩いている
    total = t0 + sum(s[2] + move_s for s in stops) + 2.0
    sc["duration_s"] = total
    sim = Simulator(sc, cfg)
    node = next(n for n in sim.rx_nodes if n["type"] == F.P.NODE_TAG)
    sim.rx_nodes = [node]       # RPi は1台だけ（別の基準点ノードはない）

    # 区分的に静止する軌跡（キーフレームを直線でつなぐ）と、マーカー
    kt, kp, z_sched, markers = [0.0], [stops[0][1] + [0.8, 0.8]], [], []
    t = t0
    for label, p, dwell_s, z in stops:
        kt += [t, t + dwell_s]
        kp += [p, p]
        markers.append((t + mark_delay, label))          # 置いてから MARK を押す
        markers.append((t + dwell_s - 0.5, "MOVE"))      # 持ち上げる前に MOVE
        z_sched.append((t - move_s, t + dwell_s, z))
        t += dwell_s + move_s
    kt.append(total + 1.0)
    kp.append(kp[-1])
    kp = np.array(kp)
    ts = np.arange(int(total / dt) + 2) * dt
    traj = np.c_[np.interp(ts, kt, kp[:, 0]), np.interp(ts, kt, kp[:, 1])]
    node["dt"] = dt
    node["traj"] = traj

    # 高さは REF の間だけ別にする（Simulator は1ノード1高さなので、時刻で切り替える）
    base_pos = sim.node_pos

    def node_pos(nd, tt):
        p = base_pos(nd, tt)
        for a, b, z in z_sched:
            if a <= tt < b + 0.01:
                p[2] = z
                break
        return p
    sim.node_pos = node_pos

    log, _, stats = sim.run()
    truth = dict(
        anchors={a["id"]: dict(pos=[round(float(v), 4) for v in a["pos"]],
                               delta_mm=round(float((a["tx_err"] + a["rx_err"]) / 2 * F.P.C * 1000), 1))
                 for a in sim.anchors},
        stops=[dict(label=l, x=float(p[0]), y=float(p[1]), z=z) for l, p, _, z in stops],
        stats={k: int(v) for k, v in stats.items()},
    )
    return log, markers, truth, cfg


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--points", default=os.path.join(F.HERE, "points.example.yaml"))
    ap.add_argument("--config", default=F.DEFAULT_CFG)
    ap.add_argument("--anchors", type=int, default=4)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default="sim_session")
    a = ap.parse_args(argv)
    pts = F.load_yaml(a.points)
    cfg = F.load_yaml(a.config)
    cfg["anchors"] = cfg["anchors"][:a.anchors]
    log, markers, truth, _ = build(pts, cfg, a.anchors, seed=a.seed)
    os.makedirs(a.out, exist_ok=True)
    lp = os.path.join(a.out, "session.log")
    F.P.write_log(lp, log)
    F.write_markers(F.default_marker_path(lp), markers)
    F.save_yaml(os.path.join(a.out, "truth.yaml"), truth)
    print(f"{len(log)} reports, {len(markers)} markers, {log[-1][0]:.0f} s -> {lp}")
    for i, v in truth["anchors"].items():
        print(f"  A{i}: true δ = {v['delta_mm']:+.1f} mm")
    return 0


if __name__ == "__main__":
    sys.exit(main())
