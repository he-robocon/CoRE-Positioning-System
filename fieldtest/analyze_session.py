#!/usr/bin/env python3
"""大会のログ（server/logs/raw_*.log）の解析と、設定を変えた再生の比較

真の位置がない本番のログでは、精度は直接測れない。代わりに「悪くなると必ず現れる兆候」を数える:
  受信   ノードごとの報告レート・途切れ（0.5 秒超）。Anchor / Tag の電波が欠けていないか
  追跡   Tag ごとの出力率・最大の途切れ・追跡できなかった時間
  なめらかさ  出力 1 回ごとの動きの大きさ（静止中の揺れの目安）、速すぎる飛び（> 8 m/s）の数
  棄却   測定を捨てた割合・初期化し直した回数・NLOS の疑いの数
  範囲   位置がフィールド（Anchor の外側 + 余白）の外に出た割合

設定を変えて同じログを流し直し、兆候がどう変わるかを並べて比べられる（--set は何回でも。値を , で並べると総当たり）。

使い方:
  python3 analyze_session.py server/logs/raw_20261220_093000.log
  python3 analyze_session.py LOG --calib server/logs/calibration.json         # 本番の校正（Anchor 座標・基準点・Tag の高さ）で流す
  python3 analyze_session.py LOG --calib CAL --set solver.output_lag_s=0,0.3,0.5 --set solver.gate_chi2=9,16
  python3 analyze_session.py LOG --json out.json                              # 結果を JSON でも保存する
  python3 analyze_session.py LOG --start 120 --end 900                        # ログの 120〜900 秒だけ

注意: Anchor の座標・基準点・Tag の高さは --calib（なければ simulator/config/server.yaml の値）。
Tag が設定にないと測位されないので、ログにいる Tag で設定にないものは --default-z の高さで仮に足す（警告を出す）。
"""
from __future__ import annotations

import argparse
import copy
import itertools
import json
import os
import sys

import numpy as np

import ftcommon as F

P = F.P
GAP_S = 0.5
JUMP_MPS = 8.0
MARGIN_M = 1.0


def load_cfg(path: str, calib: str | None) -> dict:
    cfg = F.load_yaml(path)
    if calib:
        with open(calib, encoding="utf-8") as f:
            c = json.load(f)
        if c.get("anchors"):
            cfg["anchors"] = [{"id": int(k), "pos": [float(x) for x in v]} for k, v in c["anchors"].items()]
        if c.get("references"):
            cfg["references"] = [{"id": int(r["id"]), "pos": [float(x) for x in r["pos"]]} for r in c["references"]]
        if c.get("tags"):
            cfg["tags"] = [{"id": int(k), "robot": v.get("robot", f"T{k}"), "antenna_z": float(v.get("antenna_z", 1.0)),
                            **({"enabled": False} if v.get("enabled") is False else {})} for k, v in c["tags"].items()]
        for k, v in (c.get("solver") or {}).items():
            cfg["solver"][k] = v
        if c.get("offsets"):
            print("WARNING: antenna delays in the calibration file are not applied by this tool", file=sys.stderr)
    return cfg


def set_dotted(cfg: dict, key: str, value):
    d = cfg
    parts = key.split(".")
    for p in parts[:-1]:
        d = d.setdefault(p, {})
    d[parts[-1]] = value


def parse_sets(items: list[str]) -> list[tuple[str, list]]:
    import yaml
    out = []
    for it in items or []:
        k, _, v = it.partition("=")
        out.append((k.strip(), [yaml.safe_load(x) for x in v.split(",")]))
    return out


def node_stats(log, t0):
    """ノード (種別, id) ごとの報告数・平均レート・途切れ（GAP_S 超）の数と最大"""
    seen: dict[tuple, list] = {}
    for t, b in log:
        key = P.peek_node(b)
        if key is not None:
            seen.setdefault(key, []).append(t)
    res = {}
    for key, ts in sorted(seen.items()):
        a = np.array(ts)
        dt = np.diff(a) if len(a) > 1 else np.array([0.0])
        span = max(a[-1] - a[0], 1e-9)
        res[key] = dict(n=len(a), rate=len(a) / span, gaps=int((dt > GAP_S).sum()), max_gap=float(dt.max()),
                        first=float(a[0] - t0), last=float(a[-1] - t0))
    return res


def replay(cfg: dict, log, default_z: float, warn: bool):
    """ログを測位計算に流して、Tag ごとの出力 [(t, x, y)] とカウンタを返す"""
    known = {t["id"] for t in cfg["tags"]}
    for _, b in log:
        key = P.peek_node(b)
        if key is not None and key[0] == P.NODE_TAG and key[1] not in known:
            known.add(key[1])
            cfg["tags"].append({"id": key[1], "robot": f"TAG{key[1]}", "antenna_z": default_z})
            if warn:
                print(f"WARNING: tag {key[1]} is not in the config; assuming antenna_z={default_z} m", file=sys.stderr)
    s = F.Server(cfg)
    for t, b in log:
        s.feed(t, b)
    return s, {k: [(o[3], o[1], o[2]) for o in v] for k, v in s.outputs.items()}


def tag_metrics(outs, bounds, dur):
    res = {}
    for tid, rows in sorted(outs.items()):
        a = np.array(rows)
        if len(a) < 3:
            res[tid] = dict(n=len(a), rate=len(a) / max(dur, 1e-9), max_gap=dur, step_med_cm=float("nan"),
                            step_p95_cm=float("nan"), jumps=0, outside_pct=0.0)
            continue
        t, xy = a[:, 0], a[:, 1:3]
        dt = np.diff(t)
        step = np.linalg.norm(np.diff(xy, axis=0), axis=1)
        ok = dt > 1e-6
        sp = np.where(ok, step / np.where(ok, dt, 1), 0)
        x0, x1, y0, y1 = bounds
        out = ((xy[:, 0] < x0) | (xy[:, 0] > x1) | (xy[:, 1] < y0) | (xy[:, 1] > y1)).mean() * 100
        res[tid] = dict(n=len(a), rate=len(a) / max(t[-1] - t[0], 1e-9), max_gap=float(dt.max()),
                        step_med_cm=float(np.median(step) * 100), step_p95_cm=float(np.percentile(step, 95) * 100),
                        jumps=int((sp > JUMP_MPS).sum()), outside_pct=float(out))
    return res


def summarize(m: dict) -> dict:
    rows = list(m.values())
    if not rows:
        return dict(tags=0)
    return dict(tags=len(rows), min_rate=min(r["rate"] for r in rows), max_gap=max(r["max_gap"] for r in rows),
                step_p95_cm=float(np.nanmean([r["step_p95_cm"] for r in rows])), jumps=sum(r["jumps"] for r in rows),
                outside_pct=float(np.mean([r["outside_pct"] for r in rows])))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("log")
    ap.add_argument("--config", default=F.DEFAULT_CFG)
    ap.add_argument("--calib", help="calibration.json saved by the server (anchors, references, tag heights)")
    ap.add_argument("--set", action="append", metavar="KEY=V1[,V2..]", help="override a config value; commas make a sweep")
    ap.add_argument("--default-z", type=float, default=1.0, help="antenna height for tags missing in the config [m]")
    ap.add_argument("--start", type=float, default=0.0, help="start [s from the first packet]")
    ap.add_argument("--end", type=float, default=None, help="end [s from the first packet]")
    ap.add_argument("--json", help="also write the results here")
    a = ap.parse_args()

    log = P.read_log(a.log)
    if not log:
        print("ERROR: the log is empty")
        return 1
    t0 = log[0][0]
    log = [(t, b) for t, b in log if t >= t0 + a.start and (a.end is None or t <= t0 + a.end)]
    if not log:
        print("ERROR: no packets in the selected range")
        return 1
    dur = log[-1][0] - log[0][0]
    print(f"Log: {a.log}  {len(log)} packets, {dur:.0f} s")
    side = a.log + ".session.json"
    if os.path.exists(side):
        print(f"Session: {json.load(open(side, encoding='utf-8'))}")

    print("\n[Reception per node]  (gaps = intervals over 0.5 s)")
    kind = {P.NODE_TAG: "tag", getattr(P, "NODE_REF", 1): "ref", getattr(P, "NODE_ANCHOR", 2): "anchor"}
    for (k, i), r in node_stats(log, log[0][0]).items():
        print(f"  {kind.get(k, k)} {i:<4} {r['n']:>7} pkts  {r['rate']:6.1f} Hz  gaps {r['gaps']:>4}  max gap {r['max_gap']:6.2f} s")

    cfg0 = load_cfg(a.config, a.calib)
    xs = [x["pos"][0] for x in cfg0["anchors"]]
    ys = [x["pos"][1] for x in cfg0["anchors"]]
    bounds = (min(xs) - MARGIN_M, max(xs) + MARGIN_M, min(ys) - MARGIN_M, max(ys) + MARGIN_M)

    sweeps = parse_sets(a.set)
    combos = list(itertools.product(*[[(k, v) for v in vs] for k, vs in sweeps])) if sweeps else [()]
    results = []
    for n, combo in enumerate(combos):
        cfg = copy.deepcopy(cfg0)
        for k, v in combo:
            set_dotted(cfg, k, v)
        s, outs = replay(cfg, log, a.default_z, warn=(n == 0))
        m = tag_metrics(outs, bounds, dur)
        label = ", ".join(f"{k}={v}" for k, v in combo) or "(as configured)"
        results.append(dict(label=label, summary=summarize(m), tags=m, counters=dict(s.counters)))
        if n == 0:
            print(f"\n[Tracking per tag]  ({label})")
            print("  tag   outputs   rate   max gap  step med  step p95  jumps  outside")
            for tid, r in m.items():
                print(f"  {tid:<4} {r['n']:>8} {r['rate']:6.1f} {r['max_gap']:8.2f}s {r['step_med_cm']:8.1f}cm {r['step_p95_cm']:8.1f}cm"
                      f" {r['jumps']:6d} {r['outside_pct']:7.1f}%")
            c = s.counters
            tot = max(c["ok"] + c["reject"], 1)
            print(f"\n[Solver]  accepted {c['ok']}  rejected {c['reject']} ({100 * c['reject'] / tot:.1f} %)  re-initialised {c['init']}"
                  f"  NLOS-suspect {c['nlos_flag']}  uncorrected links {c['link_uncorrected']}")

    if len(results) > 1 or sweeps:
        print("\n[Comparison]  lower is better except rate; look at jumps and rejects first")
        print(f"  {'setting':<46} {'minrate':>7} {'maxgap':>7} {'p95step':>8} {'jumps':>6} {'outside':>8} {'reject%':>8}")
        for r in results:
            s_, c = r["summary"], r["counters"]
            tot = max(c["ok"] + c["reject"], 1)
            print(f"  {r['label']:<46} {s_.get('min_rate', 0):7.1f} {s_.get('max_gap', 0):6.2f}s {s_.get('step_p95_cm', 0):6.1f}cm"
                  f" {s_.get('jumps', 0):6d} {s_.get('outside_pct', 0):7.1f}% {100 * c['reject'] / tot:8.1f}")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=1, default=str)
        print(f"\nWrote {a.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
