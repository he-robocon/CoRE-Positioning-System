"""フィールドの形（config/field.yaml）のテスト（実機なし、約 1 秒）
    python3 simulator/test_field.py

出典のルールブック図3-1（V27.2.3）の寸法と合っているか、赤青が点対称か、シミュレータがこの形を使っているかを確かめる。
図の寸法の値はこのテストに直接書いてある（field.yaml を直したときに、図とずれていないことを確かめるため）。
"""
import math
import sys
from pathlib import Path

import numpy as np
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from uwbsim import field as F  # noqa: E402
from uwbsim import sim as S    # noqa: E402

bad = 0


def check(cond, msg):
    global bad
    print(("  ok   " if cond else "  FAIL ") + msg)
    bad += not cond


def area(poly):
    p = np.asarray(poly, float)
    x, y = p[:, 0], p[:, 1]
    return abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 2


def bbox(poly):
    p = np.asarray(poly, float)
    return p.min(axis=0), p.max(axis=0)


fm = F.load()
W, H = fm["size"]
zs, sts = F.zones(fm), F.structures(fm)
by = lambda lst, name, team: next(x for x in lst if x["name"] == name and x["team"] == team)  # noqa: E731

print("[図3-1 の寸法]")
check((W, H) == (12.0, 8.0), "フィールドは 12000 × 8000 mm")
red_start = by(zs, "start zone", "red")
check(abs(area(red_start["poly"]) - (2.4 * 1.2 + 1.2 * 2.4)) < 1e-9, "スタートゾーンの面積 = 2400×1200 + 1200×2400 mm")
lo, hi = bbox(red_start["poly"])
check(np.allclose(lo, [0.0, 8.0 - 3.6]) and np.allclose(hi, [2.4, 8.0]), "スタートゾーンは角から 2400 × 3600 の範囲（赤サイド左上）")
wall = by(sts, "wall", "red")
lo, hi = bbox(wall["poly"])
check(abs((hi[1] - lo[1]) - 2.4) < 1e-9 and wall["height"] == 0.84, "壁: 長さ 2400mm・高さ 840mm")
spot = by(sts, "spot", "red")
lo, hi = bbox(spot["poly"])
check(abs((hi[1] - lo[1]) - 0.9) < 1e-9 and abs(lo[1] - 0.2) < 1e-9, "スポット: 幅 900mm・角の側の端から 200mm")
check(abs(hi[0] - 1.95) < 1e-9 and abs((hi[0] - lo[0]) - 0.25) < 1e-9 and spot["height"] == 1.075,
      "スポット: 前面は端から 1950mm・奥行き 250mm・高さ 1075mm")
shelf = by(sts, "mini RP container shelf", "red")
lo, hi = bbox(shelf["poly"])
check(abs((hi[1] - lo[1]) - 1.1) < 1e-9 and abs((hi[0] - lo[0]) - 0.18) < 1e-9 and abs(hi[0] - 1.95) < 1e-9,
      "ミニRPコンテナ置き場: 長さ 1100mm・奥行き 180mm・前面は端から 1950mm")
plat = by(sts, "platform", "red")
lo, hi = bbox(plat["poly"])
check(np.allclose(lo, [1.5, 0.0]) and np.allclose(hi, [1.95, 2.4]) and not plat["blocks"],
      "土台: 幅 450 × 長さ 2400mm、端から 1500mm（高さ 40mm なので電波は遮らない）")
def oriented(st):
    """中央の部品の 4 隅 → (長さ、幅、角度[度]、中心)"""
    p = np.asarray(st["poly"])
    return (np.linalg.norm(p[1] - p[0]), np.linalg.norm(p[2] - p[1]), math.degrees(math.atan2(*(p[1] - p[0])[::-1])), p.mean(axis=0))


for nm, L, Wd, ht in (("common zone base", 2.4, 0.45, 0.04), ("common mini RP container shelf", 2.4, 0.42, 0.544),
                      ("common zone wall", 1.6, 0.085, 0.84)):
    st = by(sts, nm, "neutral")
    l, wd, ang, cen = oriented(st)
    check(abs(l - L) < 1e-4 and abs(wd - Wd) < 1e-4 and abs(ang - 45) < 1e-3 and np.allclose(cen, [6.0, 4.0], atol=1e-4) and abs(st["height"] - ht) < 1e-9,
          f"中央の {nm}: {L*1000:.0f} × {Wd*1000:.0f}mm、45°、フィールドの中心、高さ {ht*1000:.0f}mm（CAD）")

print("[赤青は点対称]")
for r in [x for x in zs + sts if x["team"] == "red"]:
    b = next(x for x in zs + sts if x["team"] == "blue" and x["name"] == r["name"] and
             np.allclose(np.asarray(x["poly"]), [[W - px, H - py] for px, py in r["poly"]]))
    check(b is not None, f"{r['name']}: 青は (12−x, 8−y)")
check(all(0 <= px <= W and 0 <= py <= H for x in zs + sts if x["team"] != "neutral" for px, py in x["poly"]),
      "ゾーンと端の構造物はフィールドの中に収まる")

print("[電波を遮る線分]")
ob = F.obstacles(fm)
n_blocking = sum(1 for s in sts if s["blocks"])
check(len(ob) == 4 * n_blocking, f"遮る構造物 {n_blocking} 個 × 4 辺 = {len(ob)} 線分（土台は含まない）")
check(all(o["height"] > 0.5 for o in ob), "土台（40mm）は線分に入っていない")
check(F.in_structure(fm, 6.0, 4.0) and not F.in_structure(fm, 3.0, 4.0), "中央は構造物の中、(3, 4) は外")
check(F.in_structure(fm, 1.8, 0.6) and F.in_structure(fm, W - 1.8, H - 0.6), "スポットの中（赤・青）")
check(not F.in_structure(fm, 6.0, 4.0 + 1.0), "中央の構造物から 1 m 離れた点は外")

print("[シミュレータが使う]")
sc = yaml.safe_load(open(HERE / "config" / "scenario.yaml", encoding="utf-8"))
cfg = yaml.safe_load(open(HERE / "config" / "server.yaml", encoding="utf-8"))
sc["duration_s"] = 1.0
sim = S.Simulator(sc, cfg)
check(len(sim.obstacles) == len(ob), f"Simulator.obstacles が field.yaml の線分と同じ数（{len(sim.obstacles)}）")
tag = next(n for n in sim.rx_nodes if n["type"] == S.P.NODE_TAG)
anc_pos = np.array([6.0, 8.3, 1.5])
check(sim.blocked(tag, np.array([6.0, 3.0, 0.6]), anc_pos, 0.0),
      "(6, 3, 0.6 m) から (6, 8.3, 1.5 m) の見通しは、中央の構造物（高さ 0.84m）に遮られる")
check(not sim.blocked(tag, np.array([3.0, 6.5, 0.6]), np.array([-0.3, 8.3, 1.5]), 0.0), "(3, 6.5) から角の Anchor への見通しは通る")
# 壁（高さ 0.84m）: 見通しの高さが壁より低ければ遮られ、高ければ通る
check(sim.blocked(tag, np.array([1.0, 1.0, 0.4]), np.array([2.5, 1.0, 1.5]), 0.0), "壁の向こうの低い Tag（0.4m）は遮られる")
check(not sim.blocked(tag, np.array([1.0, 1.0, 1.4]), np.array([2.5, 1.0, 1.5]), 0.0), "壁（0.84m）より高い（1.4m）見通しは通る")

print("[測位サーバの遮りの予想（Occluder）]")
occ = F.Occluder.from_field(fm)
rng = np.random.default_rng(5)
mism = 0
for _ in range(3000):
    p = np.array([rng.uniform(0, W), rng.uniform(0, H), rng.uniform(0.3, 1.0)])
    a = np.array([rng.choice([-0.3, W + 0.3]), rng.choice([-0.3, H + 0.3]), 1.5])
    # シミュレータの blocked から、ロボットの胴体の遮りを除いた（構造物だけの）判定と比べる
    ref = any((s_ := S.seg_intersect(p[:2], a[:2], c, d)) is not None and p[2] + s_ * (a[2] - p[2]) < h
              for c, d, h in sim.obstacles)
    mism += occ.blocked(p, a) != ref
check(mism == 0, f"シミュレータの構造物の判定と 3000 通りで一致（食い違い {mism}）")
frac = np.mean([occ.blocked(np.array([rng.uniform(0, W), rng.uniform(0, H), 0.6]), np.array([-0.3, -0.3, 1.5])) for _ in range(2000)])
check(0.02 < frac < 0.5, f"高さ 0.6m の Tag から角の Anchor への見通しが構造物に遮られる割合 {frac*100:.0f}%（0 でも 100% でもない）")

print("\nALL OK" if not bad else f"\n{bad} FAILED")
sys.exit(1 if bad else 0)
