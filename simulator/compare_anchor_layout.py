#!/usr/bin/env python3
"""Anchor の高さ・配置と、人による遮蔽の比較（シミュレーション。実機なし）

    python3 simulator/compare_anchor_layout.py            # 全部（3 seed × 40 秒。数分かかる）
    python3 simulator/compare_anchor_layout.py --quick    # 動作確認だけ（1 seed × 15 秒、2 高さ）
    python3 simulator/compare_anchor_layout.py --heights 2.0,2.5 --seeds 4,5,6 --person-height 2.0   # 条件を変えて確かめる

比べるもの
  配置   corners4 = 四隅 4 台（いまの実機）／ corners4+center = 四隅 + フィールド中央 1 台（計 5 台）／
         corners4+long2 = 四隅 + 長辺の中央 2 台（計 6 台。server.yaml にある 6 台構成）
  高さ   Anchor の高さ（全台同じ）。1.5 / 2.0 / 2.5 / 3.0 m
  人     none = 人なし（ロボットと構造物の遮りだけ）／ crowd = フィールドのまわりを歩く人 8 人（Anchor のそばでも立ち止まる）
         ＋ 角の Anchor の約 1m 前に立ちっぱなしの人 2 人
結果は simulator/out/compare_anchor_layout.txt にも書く（out は git に入れない）。
同じ seed どうしで比べる（軌跡・人の動きが同じ）ので、差は配置・高さによるものが大きい。
遮りのモデル（scenario.yaml の nlos）は仮の値なので、数字は目安。順位と傾向を見る。
"""
from __future__ import annotations

import argparse
import copy
import os
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import run_sim as R  # noqa: E402

W, H = 12.0, 8.0
CORNERS = [(-0.3, -0.3), (W + 0.3, -0.3), (W + 0.3, H + 0.3), (-0.3, H + 0.3)]
LAYOUTS = {
    "corners4": CORNERS,
    "corners4+center": CORNERS + [(W / 2, H / 2)],
    "corners4+long2": CORNERS + [(W / 2, -0.3), (W / 2, H + 0.3)],
}
CROWD = dict(height_m=1.75, radius_m=0.25, walkers=8, ring_m=1.0, speed_range=[0.3, 1.0], pause_s=8.0,
             near_anchor_prob=0.5, near_anchor_radius_m=1.2, static=[[0.4, 0.4], [W - 0.4, H - 0.4]])
PEOPLE = {"none": None, "crowd": CROWD}


def one(args):
    layout, z, people, seed, duration, person_h = args
    sc = R.load_yaml(os.path.join(HERE, "config/scenario.yaml"))
    cfg = R.load_yaml(os.path.join(HERE, "config/server.yaml"))
    sc = copy.deepcopy(sc)
    pts = LAYOUTS[layout]
    cfg["anchors"] = [dict(id=i, pos=[x, y, z]) for i, (x, y) in enumerate(pts)]
    sc.update(num_anchors=len(pts), seed=seed, duration_s=duration)
    if PEOPLE[people] is not None:
        sc["nlos"]["people"] = dict(PEOPLE[people], height_m=person_h)
    _sim, log, truth, stats = R.run_scenario(sc, cfg)
    srv = R.replay(cfg, log)
    per, overall, e = R.evaluate(srv, truth, duration)
    return dict(e=e, avail=overall["avail"], nlos=stats["nlos"] / max(1, stats["uwb_rx"]),
                link=stats["anchor_link_nlos"], rejects=srv.counters["reject"], tdoa=srv.counters["tdoa"])


def summarize(rs):
    e = np.concatenate([r["e"] for r in rs])
    return dict(rms=np.sqrt(np.mean(e ** 2)), med=np.median(e), p95=np.percentile(e, 95), out50=100 * np.mean(e > 0.5),
                mx=e.max(), avail=100 * np.mean([r["avail"] for r in rs]), nlos=100 * np.mean([r["nlos"] for r in rs]),
                link=int(np.mean([r["link"] for r in rs])))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--heights", help="Anchor の高さ [m] をカンマ区切りで（既定 1.5,2.0,2.5,3.0）")
    ap.add_argument("--seeds", help="seed をカンマ区切りで（既定 1,2,3）")
    ap.add_argument("--person-height", type=float, default=1.75, help="人の体の高さ [m]（既定 1.75。背の高い人・帽子・上げた腕を想定して上げてみる）")
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 1)
    a = ap.parse_args()
    heights = [float(x) for x in a.heights.split(",")] if a.heights else ([1.5, 2.5] if a.quick else [1.5, 2.0, 2.5, 3.0])
    seeds = [int(x) for x in a.seeds.split(",")] if a.seeds else ([1] if a.quick else [1, 2, 3])
    duration = 15.0 if a.quick else 40.0
    cells = [(l, z, p) for p in PEOPLE for l in LAYOUTS for z in heights]
    jobs = [(l, z, p, s, duration, a.person_height) for (l, z, p) in cells for s in seeds]
    with ProcessPoolExecutor(a.jobs) as ex:
        res = list(ex.map(one, jobs))
    by = {c: [] for c in cells}
    for (l, z, p, s, _, _ph), r in zip(jobs, res):
        by[(l, z, p)].append(r)
    lines = [f"Anchor の高さ・配置と人による遮蔽（seed {','.join(map(str, seeds))} × {duration:.0f} 秒、人の高さ {a.person_height:.2f}m、Tag 10 台。誤差は水平 [cm]）", ""]
    hdr = f"{'配置':<16}{'高さ':>5}  {'RMS':>6}{'中央値':>7}{'95%':>7}{'50cm超':>8}{'最大':>7}{'出力率':>7}{'NLOS受信':>9}{'A間遮り':>8}"
    for p in PEOPLE:
        lines += [f"[人: {p}]", hdr]
        for l in LAYOUTS:
            for z in heights:
                m = summarize(by[(l, z, p)])
                lines.append(f"{l:<16}{z:>4.1f}m  {m['rms']*100:6.1f}{m['med']*100:7.1f}{m['p95']*100:7.1f}{m['out50']:7.1f}%"
                             f"{m['mx']*100:7.0f}{m['avail']:6.1f}%{m['nlos']:8.1f}%{m['link']:8d}")
            lines.append("")
    txt = "\n".join(lines)
    print(txt)
    os.makedirs(os.path.join(HERE, "out"), exist_ok=True)
    with open(os.path.join(HERE, "out", "compare_anchor_layout.txt"), "w", encoding="utf-8") as f:
        f.write(txt + "\n")


if __name__ == "__main__":
    main()
