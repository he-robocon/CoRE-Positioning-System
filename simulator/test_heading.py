"""向き（進行方向）の推定のテスト（実機なし、約 1 秒）
    python3 simulator/test_heading.py

UWB が測るのは位置だけなので、向きは「最近の動きの方向」から求める（uwbsim/heading.py）。
これは進行方向であって、機体の向きではない（全方向に動ける足回りは、向いている方向と動く方向が違う）。
確かめること:
  1. まっすぐ動く: 向きの誤差が小さい（位置の雑音 6cm、5Hz、速さ 1 m/s）
  2. 止まる: しばらく直前の向きを保ち（held）、そのあと不明（unknown）になる
  3. 遅すぎるときは向きを出さない（雑音で向きがばらばらになるのを避ける）
  4. 曲がる: 窓の長さ（約 1 秒）のうちに新しい向きに追いつく
  5. 向きの不確かさ（heading_sigma_deg）が、速いほど小さい
"""
import math
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from uwbsim.heading import HeadingEstimator  # noqa: E402

bad = 0
rng = np.random.default_rng(1)
HZ, NOISE = 5.0, 0.06


def check(cond, msg):
    global bad
    print(("  ok   " if cond else "  FAIL ") + msg)
    bad += not cond


def angdiff(a, b):
    return (a - b + 180.0) % 360.0 - 180.0


def run(segments):
    """segments: [(秒, vx, vy)]。位置に雑音を足して流す。[(t, 真の向き, 推定の dict)] を返す"""
    est = HeadingEstimator()
    t, p, out = 0.0, np.array([3.0, 3.0]), []
    for dur, vx, vy in segments:
        for _ in range(int(dur * HZ)):
            t += 1 / HZ
            p = p + np.array([vx, vy]) / HZ
            r = est.update(t, p[0] + rng.normal(0, NOISE), p[1] + rng.normal(0, NOISE))
            truth = math.degrees(math.atan2(vy, vx)) if math.hypot(vx, vy) > 0 else None
            out.append((t, truth, r))
    return out


print("[まっすぐ]")
v = 1.0
out = run([(6, v * math.cos(math.radians(30)), v * math.sin(math.radians(30)))])
errs = [abs(angdiff(r["heading_deg"], tr)) for t, tr, r in out if t > 2.0 and r["heading_deg"] is not None]
check(len(errs) == len([1 for t, *_ in out if t > 2.0]), "2 秒以降はずっと向きが出る")
check(np.median(errs) < 6 and max(errs) < 20, f"1 m/s の向きの誤差: 中央値 {np.median(errs):.1f}°、最大 {max(errs):.1f}°")
check(all(abs(r["speed_mps"] - 1.0) < 0.25 for t, tr, r in out if t > 2.0), "速さも出る（1 m/s ± 0.25）")

print("[止まる]")
out = run([(4, 1.0, 0.0), (6, 0.0, 0.0)])
after = [(t - 4.0, r) for t, tr, r in out if t > 4.0]
check(all(r["quality"] in ("held", "moving") and r["heading_deg"] is not None for dt, r in after if dt < 1.0),
      "止まった直後（1 秒以内）は向きを保つ")
check(any(r["quality"] == "held" for dt, r in after), "止まったら held になる")
check(all(r["heading_deg"] is None and r["quality"] == "unknown" for dt, r in after if dt > 5.0), "5 秒たつと不明（unknown）になる")
held = [r["heading_deg"] for dt, r in after if r["quality"] == "held"]
check(held and max(abs(angdiff(h, 0.0)) for h in held) < 20, "held の向きは止まる直前の向き（0°）に近い")

print("[遅すぎる]")
out = run([(8, 0.1, 0.0)])
check(sum(r["heading_deg"] is not None for t, tr, r in out if t > 2) < 0.3 * len([1 for t, *_ in out if t > 2]),
      "0.1 m/s ではほとんど向きを出さない（雑音で向きがばらばらになるため）")

print("[止まっているのに動いて見える（配信する速さを 0 にする）]")
out = run([(30, 0.0, 0.0)])
st = [r for t, tr, r in out if t > 2]
check(np.mean([r["speed_mps"] == 0.0 and r["vx"] == 0.0 and r["vy"] == 0.0 for r in st]) > 0.98,
      f"位置の雑音（6 cm）だけで止まっているロボットは、速さ 0 を出す（{100 * np.mean([r['speed_mps'] == 0.0 for r in st]):.1f}%）")
check(all(r["still"] for r in st[:5]), "止まっているときは still = True")
out = run([(8, 1.0, 0.0)])
check(all(r["speed_mps"] > 0.5 and not r["still"] for t, tr, r in out if t > 2.5), "1 m/s で動いているときは still = False で、速さを下げない")
out = run([(6, 0.0, 0.0), (6, 0.6, 0.0)])
mv = [r for t, tr, r in out if t > 6 + 2.0]
check(all(not r["still"] and r["speed_mps"] > 0.3 for r in mv), "止まっていたロボットが動き出したら、2 秒以内に still が外れて速さが出る")
out = run([(5, 1.0, 0.0), (8, 0.0, 0.0)])
check(all(r["still"] and r["speed_mps"] == 0.0 for t, tr, r in out if t > 5 + 3.0), "動いていたロボットが止まったら、3 秒以内に still になり速さ 0")

print("[曲がる]")
out = run([(4, 1.0, 0.0), (4, 0.0, 1.0)])
e = [abs(angdiff(r["heading_deg"], 90.0)) for t, tr, r in out if t > 4.0 + 1.4 and r["heading_deg"] is not None]
check(e and np.median(e) < 8, f"90° 曲がって 1.4 秒後からは新しい向き（誤差の中央値 {np.median(e):.1f}°）")

print("[不確かさ]")
s_slow = np.median([r["heading_sigma_deg"] for t, tr, r in run([(8, 0.4, 0.0)]) if t > 3 and r["heading_sigma_deg"] is not None])
s_fast = np.median([r["heading_sigma_deg"] for t, tr, r in run([(8, 2.0, 0.0)]) if t > 3 and r["heading_sigma_deg"] is not None])
check(s_fast < s_slow, f"速いほど向きの不確かさが小さい（0.4 m/s: {s_slow:.1f}° → 2.0 m/s: {s_fast:.1f}°）")

print("\nALL OK" if not bad else f"\n{bad} FAILED")
sys.exit(1 if bad else 0)
