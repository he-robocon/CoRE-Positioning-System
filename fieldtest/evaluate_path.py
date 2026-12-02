#!/usr/bin/env python3
"""移動中の安定性の評価（RPi を、床や机に引いた線の上で動かしたログ）

RPi を決めた通り道（折れ線）の上で動かし、ダッシュボードの MARK（または mark.py）で
動かし始めに GO、止めたら STOP（ほかのラベルでもよい。次のマーカーまでが 1 回分）を入れる。
基準点補正も見たいときは、最初に RPi を基準点に置いて REF のマーカーを入れておく（evaluate_points.py と同じ）。

測るもの（simulator/test_motion.py と同じ基準）
  線からのずれ   出力と通り道（折れ線）との距離。RMS・95 %・最大と、50 cm を超える割合（基準 2 % 以下）
  横の飛び       出力 1 回の間の「線からのずれ（符号つき）」の変化が 30 cm を超える割合（基準 2 % 以下）。
                 線に沿って動いている間、本当の横の動きはほぼ 0 なので、飛びの目安になる
  出力率・途切れ 5 Hz に対する出力の割合（99 % 以上）、出力の間隔の最大（0.5 s 以下）
シミュレータと違い真の位置の時刻が分からないので、線に沿った方向の遅れ・飛びは測らない。

使い方:
  python3 evaluate_path.py LOG --path path.yaml [--markers LOG.markers.jsonl] [--config server.yaml]
                           [--bias server/logs/bias.json]   # 測位サーバが保存した基準点補正の値で「補正あり」も出す

GO と STOP の間は、線に沿って行ったり来たりしてよい（一番近い線分からの距離で測る）。
"""
from __future__ import annotations

import argparse
import copy
import json
import sys

import numpy as np

import ftcommon as F

JUMP_M, JUMP_MAX_PCT = 0.30, 2.0
OUTLIER_M, OUTLIER_MAX_PCT = 0.50, 2.0
AVAIL_MIN, GAP_MAX_S = 0.99, 0.5


def signed_cross_track(xy: np.ndarray, path: np.ndarray) -> np.ndarray:
    """各点から折れ線への距離（左側を正）。一番近い線分で測る"""
    out = np.empty(len(xy))
    for k, p in enumerate(xy):
        best = None
        for a, b in zip(path[:-1], path[1:]):
            ab = b - a
            L2 = float(ab @ ab)
            u = 0.0 if L2 == 0 else float(np.clip((p - a) @ ab / L2, 0.0, 1.0))
            q = a + u * ab
            d = float(np.linalg.norm(p - q))
            if best is None or d < best[0]:
                side = np.sign(ab[0] * (p - a)[1] - ab[1] * (p - a)[0]) or 1.0
                best = (d, side * d)
        out[k] = best[1]
    return out


def path_metrics(t: np.ndarray, xy: np.ndarray, path, out_hz: float = 5.0, span=None) -> dict:
    """1 回分（または全部）の出力 t [s]・xy [m] と通り道 path（[[x, y], ...]）から指標を出す。
    span: 評価する区間 (開始, 終了) [s]。出力率と、最初・最後の途切れの計算に使う"""
    path = np.asarray(path, float)
    t = np.asarray(t, float)
    xy = np.asarray(xy, float).reshape(-1, 2)
    a, b = span if span else ((t[0], t[-1]) if len(t) else (0.0, 0.0))
    dur = max(b - a, 1e-9)
    if len(t) == 0:
        return dict(n=0, avail=0.0, gap=dur, rms=np.nan, p95=np.nan, max=np.nan, outlier_pct=100.0,
                    jump_pct=100.0, jump_max=np.nan)
    ct = signed_cross_track(xy, path)
    e = np.abs(ct)
    gaps = np.diff(np.r_[a, t, b])
    jumps = np.abs(np.diff(ct))
    return dict(
        n=int(len(t)), avail=float(min(1.0, len(t) / (dur * out_hz))), gap=float(gaps.max()),
        rms=float(np.sqrt(np.mean(e ** 2))), p95=float(np.percentile(e, 95)), max=float(e.max()),
        outlier_pct=100.0 * float(np.mean(e > OUTLIER_M)),
        jump_pct=100.0 * float(np.mean(jumps > JUMP_M)) if len(jumps) else 0.0,
        jump_max=float(jumps.max()) if len(jumps) else 0.0,
    )


def passes(m: dict) -> bool:
    return (m["n"] > 0 and m["outlier_pct"] <= OUTLIER_MAX_PCT and m["jump_pct"] <= JUMP_MAX_PCT
            and m["avail"] >= AVAIL_MIN and m["gap"] <= GAP_MAX_S)


def run(cfg, spec, log, markers, bias_state=None):
    tag_id = int(spec["tag_id"])
    move_label = str(spec.get("move_label", "GO")).upper()
    settle = float(spec.get("settle_s", 0.5))
    path = np.asarray(spec["path"], float)
    cfg = F.with_tag(cfg, tag_id, spec.get("antenna_z", 0.0))
    ref = spec.get("reference")
    t_end = log[-1][0] + 1.0 if log else 0.0
    segs = F.segments(markers, t_end)

    # 基準点（REF 区間があれば）: その間の報告を基準点として流してバイアスを求める
    bias = {}
    if bias_state is not None and not ref:
        # 測位サーバが保存した補正値（server/logs/bias.json）。保存したときの座標と設定が違えば使わない
        s0 = F.Server(cfg)
        note = s0.load_bias(bias_state)
        if note:
            print(f"bias file not used: {note}")
        else:
            bias = {k: list(v) for k, v in s0.bias.items()}
    if ref:
        cfg = copy.deepcopy(cfg)
        cfg["reference"] = dict(id=cfg["reference"]["id"], pos=[float(v) for v in ref["pos"]])
        ref_label = str(ref.get("label", "REF")).upper()
        ref_win = [w for w in (F.stable_window(s, e, 3.0, 1.0) for lab, s, e in segs if lab == ref_label) if w]
        s1 = F.Server(cfg)
        for t, b in log:
            node = F.report_node(b)
            if node and node[1] == tag_id and any(a <= t < bb for a, bb in ref_win):
                s1.feed(t, F.relabel_report(b, F.P.NODE_REF, cfg["reference"]["id"]))
        bias = {k: list(v) for k, v in s1.bias.items()}

    runs = [(s + settle, e) for lab, s, e in segs if lab == move_label and e - s - settle > 1.0]
    results = {}
    variants = (("corrected", True), ("raw", False)) if bias else (("raw", False),)
    for name, corr in variants:
        s2 = F.Server(cfg, reference_correction=corr)
        s2.bias = copy.deepcopy(bias)
        for t, b in log:
            node = F.report_node(b)
            if node and node[1] == tag_id and node[0] == F.P.NODE_TAG and not (
                    ref and any(lab == str(ref.get("label", "REF")).upper() and s <= t < e for lab, s, e in segs)):
                s2.feed(t, b)
        o = np.array(s2.outputs.get(tag_id, []))
        per_run = []
        for a, bb in runs:
            m = (o[:, 3] >= a) & (o[:, 3] < bb) if len(o) else np.zeros(0, bool)
            per_run.append(path_metrics(o[m, 3] if len(o) else [], o[m, 1:3] if len(o) else [],
                                        path, cfg["solver"]["output_hz"], span=(a, bb)))
        results[name] = per_run
    return runs, results, bias


def main(argv=None):
    ap = argparse.ArgumentParser(description="Evaluate a moving Tag against a known path (lateral error, lag, overshoot)")
    ap.add_argument("log", help="raw log recorded by the positioning server")
    ap.add_argument("--path", required=True, help="path definition (see path.example.yaml)")
    ap.add_argument("--markers", help="marker file (default: <log>.markers.jsonl)")
    ap.add_argument("--config", default=F.DEFAULT_CFG, help="server config (Anchor positions, reference node)")
    ap.add_argument("--json", help="also save the result as JSON")
    ap.add_argument("--bias", help="reference-correction values saved by the server (server/logs/bias.json)")
    args = ap.parse_args(argv)
    cfg = F.load_yaml(args.config)
    spec = F.load_yaml(args.path)
    log = F.P.read_log(args.log)
    markers = F.read_markers(args.markers or F.default_marker_path(args.log))
    bias_state = None
    if args.bias:
        with open(args.bias, encoding="utf-8") as f:
            bias_state = json.load(f)
    runs, results, bias = run(cfg, spec, log, markers, bias_state)
    if not runs:
        print("no moving runs found (marker label %s)" % spec.get("move_label", "GO"))
        return 2
    print(f"runs: {len(runs)}  bias pairs: {len(bias)}")
    all_ok = True
    for name, per_run in results.items():
        for k, (m, (a, b)) in enumerate(zip(per_run, runs)):
            ok = passes(m)
            all_ok &= ok if name == list(results)[0] else True
            print(f"  {'PASS' if ok else 'FAIL'} {name:<9} run {k + 1} ({b - a:4.1f} s): "
                  f"cross-track RMS {m['rms'] * 100:5.1f} cm  95% {m['p95'] * 100:5.1f} cm  max {m['max'] * 100:5.1f} cm  "
                  f">{OUTLIER_M * 100:.0f}cm {m['outlier_pct']:4.1f} %  jump>{JUMP_M * 100:.0f}cm {m['jump_pct']:4.1f} % "
                  f"(max {m['jump_max'] * 100:5.1f} cm)  avail {m['avail'] * 100:5.1f} %  gap {m['gap']:.2f} s")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(dict(runs=runs, results=results), f, indent=1)
    print("RESULT:", "PASS" if all_ok else "FAIL", "(judged on", list(results)[0] + ")")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
