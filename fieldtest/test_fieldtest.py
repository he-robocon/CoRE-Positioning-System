#!/usr/bin/env python3
"""fieldtest のテスト：シミュレーションで試験日を再現し、ツールが真値を当てられるかを確かめる
  python3 test_fieldtest.py
"""
import os
import sys
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "server"))
import ftcommon as F  # noqa: E402
import calib_antenna  # noqa: E402
import evaluate_points as E  # noqa: E402
import simulate_session as S  # noqa: E402

fails = 0


def check(c, msg):
    global fails
    print(("  ok   " if c else "  FAIL ") + msg)
    fails += 0 if c else 1


print("[マーカーと区間]")
mk = [(1.0, "REF"), (10.0, "MOVE"), (12.0, "P1"), (20.0, "MOVE")]
segs = F.segments(mk, 25.0)
check(segs == [("REF", 1.0, 10.0), ("MOVE", 10.0, 12.0), ("P1", 12.0, 20.0), ("MOVE", 20.0, 25.0)], f"区間 {segs}")
check(F.stable_window(12.0, 20.0, 3.0, 1.0) == (15.0, 19.0) and F.stable_window(0, 3, 3, 1) is None, "評価区間")
rep = F.P.Report(F.P.NODE_TAG, 1, 5, 123, [])
r2 = F.P.Report.decode(F.relabel_report(rep.encode(), F.P.NODE_REF, 100))
check((r2.node_type, r2.node_id, r2.udp_seq) == (F.P.NODE_REF, 100, 5), "報告のノード書き換え")

print("[試験日のシミュレーション（RPi 1台・Anchor 4台）]")
pts = F.load_yaml(os.path.join(HERE, "points.example.yaml"))
cfg = F.load_yaml(F.DEFAULT_CFG)
cfg["anchors"] = cfg["anchors"][:4]
log, markers, truth, _ = S.build(pts, cfg, 4, seed=3)
check(len(log) > 3000 and len(markers) == 2 * (1 + len(pts["points"])), f"ログ {len(log)} 件、マーカー {len(markers)} 個")

print("[アンテナ遅延の校正]")
twr = calib_antenna.collect_twr(log)
dists = twr.pair_distances(200)
check(len(dists) == 6, f"4台で6ペアの DS-TWR（{len(dists)}）")
_, delay, resid = calib_antenna.solve_delays({a["id"]: a["pos"] for a in cfg["anchors"]}, dists)
errs = [delay[i] * 1000 - truth["anchors"][i]["delta_mm"] for i in delay]
check(max(abs(e) for e in errs) < 15, f"δ の推定誤差 < 15mm: {[round(e, 1) for e in errs]}")
check(max(abs(r) for r in resid.values()) < 0.01, "ペアの残差 < 10mm")

with tempfile.TemporaryDirectory() as d:
    lp = os.path.join(d, "s.log")
    F.P.write_log(lp, log)
    F.write_markers(F.default_marker_path(lp), markers)
    ap = os.path.join(d, "a.yaml")
    F.save_yaml(ap, cfg)
    rc = calib_antenna.main([lp, "--anchors", ap, "--out", os.path.join(d, "ant.yaml")])
    out = F.load_yaml(os.path.join(d, "ant.yaml"))
    check(rc == 0 and len(out["anchors"]) == 4 and all("new" in v for v in out["anchors"].values()), "CLI と YAML 出力")

    print("[静止点の評価]")
    rows, info, _ = E.run(cfg, pts, log, F.read_markers(F.default_marker_path(lp)))
    oc, orw = E.overall(rows, "corrected"), E.overall(rows, "raw")
    check(info["bias_ready"] >= 4, f"基準点のバイアスができている（{info['bias_ready']} ペア）")
    check(all(r["corrected"] and r["corrected"]["n"] > 50 for r in rows), "全測定点で 50 回以上の出力")
    check(oc["rms"] < 0.10, f"補正あり RMS < 100mm（{oc['rms']*1000:.0f}）")
    check(oc["worst_bias"] < 0.04, f"補正あり 最大の系統誤差 < 40mm（{oc['worst_bias']*1000:.0f}）")
    check(orw["worst_bias"] > 2 * oc["worst_bias"], f"補正なしより系統誤差が小さい（{orw['worst_bias']*1000:.0f} → {oc['worst_bias']*1000:.0f}）")

    # REF を最後に測っても結果が同じになる（2回再生なので順番に依存しない）
    mk2 = [(t, ("P9" if l == "REF" else l)) for t, l in markers]
    rows2, info2, _ = E.run(cfg, pts, log, mk2)
    check(info2["bias_ready"] == 0, "REF のマーカーがないと補正値はできない（警告の条件）")

    rc = E.main([lp, "--points", os.path.join(HERE, "points.example.yaml"), "--config", ap, "--out", os.path.join(d, "ev")])
    check(rc == 0 and os.path.exists(os.path.join(d, "ev", "points.png")), "CLI（report.md と points.png）")

print("[測位サーバのマーカー]")
import live_server as L  # noqa: E402
with tempfile.TemporaryDirectory() as d:
    live = L.Live(cfg, d, "TEST")
    live.add_marker("ref")
    t, lab = live.add_marker("p1\n")
    live.marker_file.close()
    live.log.close()
    files = [f for f in os.listdir(d) if f.endswith(".markers.jsonl")]
    got = F.read_markers(os.path.join(d, files[0])) if files else []
    check([l for _, l in got] == ["REF", "P1"] and lab == "p1", f"マーカーをログと同じ名前で保存 {got}")
    live.sample()
    check([m["label"] for m in live.snapshot()["markers"]] == ["ref", "p1"], "ダッシュボードに表示するマーカー")

print(f"\n{'OK' if not fails else 'NG'}: {fails} 件失敗")
sys.exit(1 if fails else 0)
