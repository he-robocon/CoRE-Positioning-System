#!/usr/bin/env python3
"""静止点の精度評価（RPi 1台で、基準点 → 測定点 を順番に測ったログ）

UWB 付きの RPi が1台しかないので、同じ RPi を
  1. 基準点（REF）に置いて数十秒 → 基準点として扱う（ペアごとのバイアスを推定）
  2. 測定点 P1, P2, ... に順番に置いて各数十秒 → Tag として扱う
という順で測り、ダッシュボードの MARK（または mark.py）で区切りを入れておく。

評価は2回の再生で行う（REF を最初に測っても最後に測っても同じ結果になる）。
  1回目: REF 区間の報告だけを「基準点」として流し、バイアスを求める
  2回目: それ以外の報告を Tag として流す（補正あり／なしの2通り）

使い方:
  python3 evaluate_points.py LOG --points points.yaml [--markers LOG.markers.jsonl] [--out report_dir]
"""
from __future__ import annotations

import argparse
import copy
import os
import sys

import numpy as np

import ftcommon as F


def split_reports(log, markers, ref_label):
    """REF 区間の報告と、それ以外の報告に分ける。"""
    t_end = log[-1][0] + 1.0 if log else 0.0
    segs = F.segments(markers, t_end)
    ref_iv = [(s, e) for lab, s, e in segs if lab == ref_label]
    ref, other = [], []
    for t, b in log:
        (ref if any(s <= t < e for s, e in ref_iv) else other).append((t, b))
    return ref, other, segs


def run(cfg, pts, log, markers):
    tag_id = int(pts["tag_id"])
    ref_label = str(pts["reference"].get("label", "REF")).upper()
    settle, tail = float(pts.get("settle_s", 3.0)), float(pts.get("tail_s", 1.0))
    cfg = F.with_tag(cfg, tag_id, pts["antenna_z"])
    cfg = copy.deepcopy(cfg)
    cfg["reference"] = dict(id=cfg["reference"]["id"], pos=[float(v) for v in pts["reference"]["pos"]])
    ref_id = cfg["reference"]["id"]

    ref_reports, other, segs = split_reports(log, markers, ref_label)
    # 1回目：基準点として流してバイアスを求める（REF 区間の置いた直後・動かす直前は使わない）
    s1 = F.Server(cfg)
    ref_win = [F.stable_window(s, e, settle, tail) for lab, s, e in segs if lab == ref_label]
    ref_win = [w for w in ref_win if w]
    n_ref = 0
    for t, b in ref_reports:
        node = F.report_node(b)
        if node is None or node[1] != tag_id or not any(a <= t < bb for a, bb in ref_win):
            continue
        s1.feed(t, F.relabel_report(b, F.P.NODE_REF, ref_id))
        n_ref += 1
    bias = {k: list(v) for k, v in s1.bias.items()}

    # 2回目：Tag として流す（補正あり・なし）
    out = {}
    for name, corr in (("corrected", True), ("raw", False)):
        s2 = F.Server(cfg, reference_correction=corr)
        s2.bias = copy.deepcopy(bias)
        for t, b in other:
            node = F.report_node(b)
            if node is not None and node[1] == tag_id:
                s2.feed(t, b)
        out[name] = np.array(s2.outputs.get(tag_id, []))

    # 測定点ごとの集計
    plist = {str(p["label"]).upper(): p for p in pts["points"]}
    rows = []
    for label, p in plist.items():
        wins = [F.stable_window(s, e, settle, tail) for lab, s, e in segs if lab == label]
        wins = [w for w in wins if w]
        row = dict(label=label, x=float(p["x"]), y=float(p["y"]), windows=len(wins))
        for name, o in out.items():
            if len(o) == 0 or not wins:
                row[name] = None
                continue
            m = np.zeros(len(o), bool)
            for a, bb in wins:
                m |= (o[:, 3] >= a) & (o[:, 3] < bb)
            est = o[m, 1:3]
            if len(est) == 0:
                row[name] = None
                continue
            err = est - [row["x"], row["y"]]
            e = np.linalg.norm(err, axis=1)
            mean = err.mean(axis=0)
            row[name] = dict(n=len(e), mean_dx=float(mean[0]), mean_dy=float(mean[1]),
                             bias=float(np.linalg.norm(mean)), rms=float(np.sqrt(np.mean(e ** 2))),
                             std=float(np.sqrt(np.mean(np.sum((est - est.mean(axis=0)) ** 2, axis=1)))),
                             p95=float(np.percentile(e, 95)), max=float(e.max()), est=est)
        rows.append(row)
    info = dict(tag_id=tag_id, ref_label=ref_label, ref_reports=n_ref, bias_pairs=len(bias),
                bias_ready=sum(v[1] >= cfg["solver"]["bias_min_samples"] for v in bias.values()),
                bias=bias, segments=segs, settle_s=settle, tail_s=tail)
    return rows, info, cfg


def overall(rows, name):
    es = [r[name] for r in rows if r.get(name)]
    if not es:
        return None
    n = sum(e["n"] for e in es)
    rms = np.sqrt(sum(e["rms"] ** 2 * e["n"] for e in es) / n)
    return dict(points=len(es), n=n, rms=float(rms), worst_bias=max(e["bias"] for e in es),
                worst_p95=max(e["p95"] for e in es))


def fmt_mm(v):
    return f"{v*1000:6.0f}" if v is not None else "     -"


def report_md(rows, info, cfg, log_path):
    L = [f"# Static point evaluation", "", f"- log: `{log_path}`", f"- tag id: {info['tag_id']}",
         f"- reference: {info['ref_label']} at {cfg['reference']['pos']}  "
         f"(reports used {info['ref_reports']}, pairs {info['bias_ready']}/{info['bias_pairs']} ready)",
         f"- window: {info['settle_s']} s after placing, {info['tail_s']} s before moving are excluded", ""]
    for name, title in (("corrected", "With reference correction"), ("raw", "Without correction")):
        L += [f"## {title}", "", "| point | x | y | n | bias dx | bias dy | bias | std | RMS | p95 | max |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in rows:
            e = r.get(name)
            if not e:
                L.append(f"| {r['label']} | {r['x']:.3f} | {r['y']:.3f} | 0 | | | | | | | |")
                continue
            L.append(f"| {r['label']} | {r['x']:.3f} | {r['y']:.3f} | {e['n']} | {e['mean_dx']*1000:+.0f} | "
                     f"{e['mean_dy']*1000:+.0f} | {e['bias']*1000:.0f} | {e['std']*1000:.0f} | {e['rms']*1000:.0f} | "
                     f"{e['p95']*1000:.0f} | {e['max']*1000:.0f} |")
        o = overall(rows, name)
        if o:
            L += ["", f"Overall: RMS {o['rms']*1000:.0f} mm over {o['points']} points ({o['n']} fixes), "
                      f"worst bias {o['worst_bias']*1000:.0f} mm, worst p95 {o['worst_p95']*1000:.0f} mm"]
        L.append("")
    L += ["All values in mm. bias = |mean error| (systematic), std = spread around the mean (noise).", ""]
    return "\n".join(L)


def plot(rows, cfg, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(15, 5.6), gridspec_kw=dict(width_ratios=[1.7, 1]))
    ax = axes[0]
    ax.add_patch(plt.Rectangle((0, 0), 12, 8, fill=False, ec="#888", lw=1))
    for a in cfg["anchors"]:
        ax.plot(a["pos"][0], a["pos"][1], "s", color="#E8A33D", ms=9)
        ax.annotate(f"A{a['id']}", a["pos"][:2], xytext=(6, 6), textcoords="offset points", fontsize=9)
    rp = cfg["reference"]["pos"]
    ax.plot(rp[0], rp[1], "D", color="#7FB3FF", ms=8)
    ax.annotate("REF", rp[:2], xytext=(6, -12), textcoords="offset points", fontsize=9)
    for r in rows:
        ax.plot(r["x"], r["y"], "+", color="k", ms=12, mew=1.5)
        ax.annotate(r["label"], (r["x"], r["y"]), xytext=(8, 8), textcoords="offset points", fontsize=10)
        for name, c in (("raw", "#D9534F"), ("corrected", "#2E8B57")):
            e = r.get(name)
            if e:
                ax.plot(e["est"][:, 0], e["est"][:, 1], ".", color=c, ms=2, alpha=.5)
    ax.plot([], [], ".", color="#D9534F", label="without correction")
    ax.plot([], [], ".", color="#2E8B57", label="with correction")
    ax.set_aspect("equal")
    ax.set_xlim(-1, 13)
    ax.set_ylim(-1, 9)
    ax.set_xlabel("x [m]")
    ax.set_ylabel("y [m]")
    ax.legend(loc="upper center", fontsize=9, ncol=2)
    ax.set_title("Estimated positions at each test point")

    ax = axes[1]
    labs = [r["label"] for r in rows]
    x = np.arange(len(rows))
    for k, (name, c) in enumerate((("raw", "#D9534F"), ("corrected", "#2E8B57"))):
        rms = [r[name]["rms"] * 1000 if r.get(name) else 0 for r in rows]
        bias = [r[name]["bias"] * 1000 if r.get(name) else 0 for r in rows]
        ax.bar(x + (k - 0.5) * 0.38, rms, 0.36, color=c, alpha=.35)
        ax.bar(x + (k - 0.5) * 0.38, bias, 0.36, color=c, label=f"{'with' if name == 'corrected' else 'without'} correction")
    ax.set_xticks(x, labs)
    ax.set_ylabel("error [mm]  (solid = bias, light = RMS)")
    ax.legend(fontsize=9)
    ax.set_title("Error per point")
    ax.grid(axis="y", alpha=.3)
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Evaluate the accuracy at known static points (bias, spread, RMS) from a raw log")
    ap.add_argument("log", help="raw log recorded by the positioning server")
    ap.add_argument("--points", required=True, help="point definition (see points.example.yaml)")
    ap.add_argument("--markers", help="marker file (default: <log>.markers.jsonl)")
    ap.add_argument("--config", default=F.DEFAULT_CFG, help="server config (Anchor positions, reference node)")
    ap.add_argument("--out", default="eval_out", help="output directory for report.md and points.png")
    a = ap.parse_args(argv)

    cfg = F.load_yaml(a.config)
    pts = F.load_yaml(a.points)
    markers = F.read_markers(a.markers or F.default_marker_path(a.log))
    log = F.P.read_log(a.log)
    labels = {lab for _, lab in markers}
    need = {str(pts["reference"].get("label", "REF")).upper()} | {str(p["label"]).upper() for p in pts["points"]}
    miss = sorted(need - labels)
    if miss:
        print(f"WARNING: labels not found in the markers: {miss} -> check the marker file")

    rows, info, cfg2 = run(cfg, pts, log, markers)
    os.makedirs(a.out, exist_ok=True)
    md = report_md(rows, info, cfg2, a.log)
    with open(os.path.join(a.out, "report.md"), "w", encoding="utf-8") as f:
        f.write(md)
    plot(rows, cfg2, os.path.join(a.out, "points.png"))
    print(md)
    print(f"-> {a.out}/report.md, {a.out}/points.png")
    if info["bias_ready"] == 0:
        print("WARNING: no reference bias pair was learned -> check that the REF marker exists and the REF interval is long enough")
    return 0


if __name__ == "__main__":
    sys.exit(main())
