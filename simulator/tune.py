#!/usr/bin/env python3
"""測位計算の評価（複数の seed の平均と最悪）

測位計算（uwbsim/server.py、config/server.yaml の solver）を変えたときに、
「たまたま良い seed だった」を避けるため、複数の seed で Anchor 4 台・6 台の精度を測る。
シミュレータ側（sim.py）は変えない（真値の世界を甘くしない）。

使い方:
  python3 tune.py                      # seed 1〜5 で 4 台・6 台（補正あり）を測って表にする
  python3 tune.py --seeds 1,2,3,4,5,6,7,8
  python3 tune.py --check              # 目標（下）を満たさなければ終了コード 1（test_all.sh 用）
  python3 tune.py --set solver.nis_gate=9.0 --set solver.output_lag_s=0.2   # 設定の値を一時的に変えて試す
  python3 tune.py --no-ref             # 補正なしも測る

目標（docs/tasks/T03）: seed の平均で
  Anchor 4 台・補正あり  RMS < 10cm、95% < 15cm
  Anchor 6 台・補正あり  RMS ≤ 7.7cm（悪化していない）
  出力率 99% 以上
"""
from __future__ import annotations

import argparse
import copy
import multiprocessing as mp
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import run_sim as R  # noqa: E402

GOALS = dict(rms4=0.10, p95_4=0.15, rms6=0.077, avail=0.99)


def apply_sets(cfg, sets):
    """--set a.b.c=value を設定に当てる（値は YAML として読む）"""
    import yaml
    for s in sets or []:
        key, _, val = s.partition("=")
        node = cfg
        parts = key.split(".")
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = yaml.safe_load(val)
    return cfg


def run_seed(args):
    """1 つの seed で、4 台・6 台（と必要なら補正なし）を測る。プロセスを分けて並列に回す"""
    seed, scenario_path, server_path, sets, with_ref_off = args
    sc, cfg = R.load_yaml(scenario_path), R.load_yaml(server_path)
    apply_sets(cfg, sets)
    sc["seed"] = int(seed)
    out = {}
    for n in (6, 4):
        s = copy.deepcopy(sc)
        s["num_anchors"] = n
        _sim, log, truth, _stats = R.run_scenario(s, cfg)
        modes = [("on", True)] + ([("off", False)] if with_ref_off else [])
        for label, rc in modes:
            _pt, o, _e = R.evaluate(R.replay(cfg, log, rc), truth, s["duration_s"])
            out[(n, label)] = dict(rms=float(o["rms"]), p95=float(o["p95"]), max=float(o["max"]),
                                   median=float(o["median"]), avail=float(o["avail"]))
    return seed, out


def main():
    ap = argparse.ArgumentParser(description="Evaluate the solver over several seeds")
    ap.add_argument("--seeds", default="1,2,3,4,5", help="comma separated (at least 5 for the goal)")
    ap.add_argument("--scenario", default=os.path.join(HERE, "config/scenario.yaml"))
    ap.add_argument("--server", default=os.path.join(HERE, "config/server.yaml"))
    ap.add_argument("--set", action="append", metavar="KEY=VALUE", help="override a value of the server config, e.g. solver.nis_gate=9")
    ap.add_argument("--no-ref", action="store_true", help="also measure without reference correction")
    ap.add_argument("--check", action="store_true", help="exit 1 if the goals are not met")
    ap.add_argument("--jobs", type=int, default=0, help="parallel processes (default: min(seeds, CPUs))")
    a = ap.parse_args()

    seeds = [int(x) for x in a.seeds.split(",") if x.strip()]
    jobs = a.jobs or min(len(seeds), os.cpu_count() or 1)
    work = [(s, a.scenario, a.server, a.set, a.no_ref) for s in seeds]
    if jobs > 1:
        with mp.Pool(jobs) as pool:
            res = dict(pool.map(run_seed, work))
    else:
        res = dict(map(run_seed, work))

    keys = [(6, "on"), (4, "on")] + ([(6, "off"), (4, "off")] if a.no_ref else [])
    print(f"seeds: {seeds}" + (f"   overrides: {a.set}" if a.set else ""))
    print(f"\n{'anchors / ref':<16}{'seed':>5} {'RMS':>8} {'median':>8} {'p95':>8} {'max':>8} {'output':>8}")
    mean = {}
    for k in keys:
        name = f"{k[0]} anchors, ref {k[1].upper()}"
        for s in seeds:
            r = res[s][k]
            print(f"{name:<16}{s:>5} {r['rms']*100:7.1f}c {r['median']*100:7.1f}c {r['p95']*100:7.1f}c "
                  f"{r['max']*100:7.1f}c {r['avail']*100:7.1f}%")
        m = {f: float(np.mean([res[s][k][f] for s in seeds])) for f in ("rms", "median", "p95", "max", "avail")}
        w = max(seeds, key=lambda s: res[s][k]["rms"])
        mean[k] = m
        print(f"{name:<16}{'mean':>5} {m['rms']*100:7.1f}c {m['median']*100:7.1f}c {m['p95']*100:7.1f}c "
              f"{m['max']*100:7.1f}c {m['avail']*100:7.1f}%   (worst seed {w}: RMS {res[w][k]['rms']*100:.1f}c)\n")

    m4, m6 = mean[(4, "on")], mean[(6, "on")]
    checks = [
        (m4["rms"] < GOALS["rms4"], f"4 anchors RMS {m4['rms']*100:.1f} cm (goal < {GOALS['rms4']*100:g})"),
        (m4["p95"] < GOALS["p95_4"], f"4 anchors p95 {m4['p95']*100:.1f} cm (goal < {GOALS['p95_4']*100:g})"),
        (m6["rms"] <= GOALS["rms6"], f"6 anchors RMS {m6['rms']*100:.1f} cm (goal <= {GOALS['rms6']*100:g})"),
        (min(m4["avail"], m6["avail"]) >= GOALS["avail"], f"output rate {min(m4['avail'], m6['avail'])*100:.1f} % (goal >= {GOALS['avail']*100:g})"),
        (len(seeds) >= 5, f"{len(seeds)} seeds (goal >= 5)"),
    ]
    for ok, msg in checks:
        print(("PASS: " if ok else "FAIL: ") + msg)
    ok_all = all(ok for ok, _ in checks)
    return 0 if (ok_all or not a.check) else 1


if __name__ == "__main__":
    sys.exit(main())
