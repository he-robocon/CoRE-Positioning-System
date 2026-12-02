#!/usr/bin/env python3
"""Anchor のアンテナ遅延の校正（Anchor 同士の DS-TWR から）

Anchor を「位置を正確に測った場所」（レーザー距離計など）に置いて数分間動かし、
そのログから各 Anchor のアンテナ遅延のずれ δ_i を求める。

  測った距離 − 真の距離 = δ_i + δ_j      （ペアごと。4台なら6本の式で4個の未知数）

δ_i > 0（距離が長く出る）なら、アンテナ遅延の設定値が小さすぎる。
送信・受信の両方の設定値に Δ = δ_i / (c · 1tick) を足す（1tick ≒ 4.69mm）。

使い方:
  python3 calib_antenna.py LOG --anchors anchors_measured.yaml [--current 16385] [--current-file cur.yaml]
          [--pos-sigma 0.005] [--out antenna_delay.yaml]

  anchors_measured.yaml は server.yaml と同じ形式（anchors: [{id, pos}]）。server.yaml をそのまま渡してもよい。
  --current-file は {0: 16385, 1: 16390, ...} の形式（Anchor ごとに今の設定値が違うとき）。
"""
from __future__ import annotations

import argparse
import sys

import numpy as np

import ftcommon as F
from uwbsim.calib import AnchorTWR, solve_anchor_positions


def collect_twr(log):
    """ログに入っている Anchor パケットから DS-TWR を計算する（重複は除く）。"""
    twr = AnchorTWR()
    seen = {}
    for t, b in log:
        try:
            rep = F.P.Report.decode(b)
        except Exception:
            continue
        for r in rep.records:
            try:
                pkt = F.P.AnchorPacket.decode(r.payload)
            except Exception:
                continue
            k = (pkt.anchor_id, pkt.seq)
            if k in seen and t - seen[k] < 5.0:
                continue
            seen[k] = t
            twr.add(pkt, t)
    return twr


def solve_delays(anchors, dists, pos_sigma=0.005):
    """座標はほぼ固定（pos_sigma）、δ は自由にして解く。"""
    pos, delay, resid = solve_anchor_positions(anchors, dists, prior_pos_sigma=pos_sigma,
                                               prior_delay_sigma=1.0, meas_sigma=0.01)
    return pos, delay, resid


def main(argv=None):
    ap = argparse.ArgumentParser(description="Solve the antenna delay of each Anchor from the DS-TWR distances in a raw log")
    ap.add_argument("log", help="raw log recorded by the positioning server")
    ap.add_argument("--anchors", default=F.DEFAULT_CFG, help="measured Anchor positions (server.yaml format)")
    ap.add_argument("--current", type=int, default=16385, help="current antenna delay setting [tick] (same for all Anchors)")
    ap.add_argument("--current-file", help="current setting per Anchor {id: tick}")
    ap.add_argument("--pos-sigma", type=float, default=0.005, help="uncertainty of the measured positions [m]")
    ap.add_argument("--min-samples", type=int, default=200)
    ap.add_argument("--out", default="antenna_delay.yaml")
    a = ap.parse_args(argv)

    cfg = F.load_yaml(a.anchors)
    anchors = {x["id"]: x["pos"] for x in cfg["anchors"]}
    cur = {i: a.current for i in anchors}
    if a.current_file:
        cur.update({int(k): int(v) for k, v in F.load_yaml(a.current_file).items()})

    log = F.P.read_log(a.log)
    twr = collect_twr(log)
    dists = twr.pair_distances(a.min_samples)
    seen_ids = sorted({i for k in dists for i in k})
    anchors = {i: p for i, p in anchors.items() if i in seen_ids}
    if len(anchors) < 3 or len(dists) < len(anchors):
        print(f"ERROR: not enough DS-TWR pairs (pairs {len(dists)}, anchors {sorted(anchors)}) "
              f"-> check the log length ({len(log)} reports) and the Anchor power")
        return 2

    _, delay, resid = solve_delays(anchors, dists, a.pos_sigma)

    print(f"log: {a.log}  {len(log)} reports")
    print("\nDistance per pair (median of DS-TWR)")
    print("  pair    measured   true(tape)   error    std    n     resid")
    for k, (m, sd, n) in sorted(dists.items()):
        true = float(np.linalg.norm(np.array(anchors[k[0]]) - np.array(anchors[k[1]])))
        print(f"  A{k[0]}-A{k[1]}  {m:8.4f}   {true:8.4f}  {(m-true)*1000:+7.1f}mm {sd*1000:5.1f}mm {n:6d} "
              f"{resid[k]*1000:+6.1f}mm")

    rms_res = float(np.sqrt(np.mean([r * r for r in resid.values()])))
    print(f"\nresidual RMS: {rms_res*1000:.1f} mm   (if above 10 mm -> check the measured positions and line of sight)")

    print("\nAntenna delay per Anchor")
    print("  anchor   δ [mm]   Δ [tick]   current   new")
    result = {}
    cmds = []
    for i in sorted(delay):
        d = delay[i]
        dt = int(round(d / F.TICK_M))
        new = cur[i] + dt
        result[i] = dict(delta_mm=round(d * 1000, 1), delta_ticks=dt, current=cur[i], new=new)
        print(f"  A{i}      {d*1000:+7.1f}   {dt:+5d}      {cur[i]:6d}   {new:6d}")
        cmds.append(f"# A{i}\nset tx_ant {new}\nset rx_ant {new}\nsave\n")

    F.save_yaml(a.out, dict(log=a.log, residual_rms_mm=round(rms_res * 1000, 1),
                            anchors={int(k): v for k, v in result.items()}))
    print(f"\n-> {a.out}")
    print("\nOn the serial console of each Tab5:")
    print("".join(cmds))
    print("After setting them, record a log again. Done when δ is within ±10 mm for every Anchor.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
