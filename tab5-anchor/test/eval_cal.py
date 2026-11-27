#!/usr/bin/env python3
"""校正の配置（A0 を 0 m として 1 m ごとに一直線）のシミュレーションを評価する。
  eval_cal.py DIR            アンテナの本当の遅延（6, -4, 10, 0 tick）を、各 Anchor が自分で解けたか。結果を DIR/apply.txt に書く
  eval_cal.py DIR --verify   その結果を設定したあと、距離が真値（1, 2, 3 m）に戻ったか"""
import os
import sys

C = 299792458.0
TICK_M = C / 63897600000.0           # 1 tick の距離 ≒ 4.69 mm
LINE_X = [6.0, -4.0, 10.0, 0.0]      # sim_anchors.c の本当の遅延の、設定値からのずれ [tick]（送信・受信とも）

out = sys.argv[1]
verify = "--verify" in sys.argv
fails = 0


def check(cond, msg):
    global fails
    print(("  ok   " if cond else "  FAIL ") + msg)
    fails += not cond


sols, pairs = {}, {}
for line in open(os.path.join(out, "cal.txt")):
    v = line.split()
    if v[0] == "solution":
        sols[int(v[1])] = dict(status=int(v[2]), n=int(v[3]), scale_valid=int(v[4]), scale=float(v[5]),
                               delta=[float(x) for x in v[6:10]], resid=float(v[10]))
    else:
        pairs[(int(v[1]), int(v[2]), int(v[3]))] = dict(n=int(v[4]), med=float(v[5]), sd=float(v[6]),
                                                       drift=float(v[7]), truth=float(v[8]))

truth_delta = [x * TICK_M for x in LINE_X]       # δ_i = 本当の遅延 − 設定値（距離にした値）。設定値が 16385 のとき
if verify:
    print("[校正の結果を設定したあと]")
    worst = 0.0
    for (a, p, q), d in pairs.items():
        if d["n"] >= 100:
            worst = max(worst, abs(d["med"] - d["truth"]))
    check(worst < 0.004, f"どの Anchor から見ても、全ペアの距離の誤差が 4 mm 未満（最大 {worst * 1000:.1f} mm）")
    for a in range(4):
        s = sols[a]
        check(s["status"] == 3 and max(abs(x) for x in s["delta"]) < 0.0035,
              f"A{a} の解: δ の残りが 3.5 mm 未満（{', '.join('%+.1f' % (x * 1000) for x in s['delta'])} mm）")
    sd = max(d["sd"] for d in pairs.values() if d["n"] >= 100)
    check(sd < 0.003, f"測定の標準偏差が 3 mm 未満（最大 {sd * 1000:.2f} mm）")
else:
    print("[各 Anchor が自分で集めた距離から、アンテナ遅延を解く]")
    for a in range(4):
        s = sols[a]
        check(s["status"] == 3 and s["n"] == 6 and s["scale_valid"], f"A{a}: 6 組から解けた（目盛りのずれも）")
    ref = sols[0]["delta"]
    spread = max(abs(sols[a]["delta"][k] - ref[k]) for a in range(4) for k in range(4))
    check(spread < 0.001, f"4 台が同じ答えを出す（違い 最大 {spread * 1000:.2f} mm）")
    err = max(abs(ref[k] - truth_delta[k]) for k in range(4))
    check(err < 0.003, f"δ が真値（{', '.join('%+.1f' % (x * 1000) for x in truth_delta)} mm）と 3 mm 以内で合う（誤差 最大 {err * 1000:.2f} mm）")
    check(abs(sols[0]["scale"]) < 0.002, f"目盛りのずれ s = {sols[0]['scale'] * 100:+.3f}%（真値 0）")
    check(sols[0]["resid"] < 0.002, f"当てはめの残り 最大 {sols[0]['resid'] * 1000:.2f} mm")
    ticks = [int(round(x / TICK_M)) for x in ref]
    check(ticks == [int(x) for x in LINE_X], f"設定値に足す tick 数: {ticks}（真値 {[int(x) for x in LINE_X]}）")
    with open(os.path.join(out, "apply.txt"), "w") as f:
        f.write(",".join(str(t) for t in ticks))
    sd = max(d["sd"] for d in pairs.values() if d["n"] >= 100)
    dr = max(d["drift"] for d in pairs.values() if d["n"] >= 100)
    print(f"     測定の標準偏差 最大 {sd * 1000:.2f} mm、時間変化 最大 {dr * 1000:.2f} mm")
print(f"\n{'OK' if not fails else 'NG'}: {fails} 件失敗")
sys.exit(1 if fails else 0)
