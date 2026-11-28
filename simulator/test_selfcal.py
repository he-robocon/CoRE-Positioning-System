"""Anchor の自己校正（uwbsim/selfcal.py）のテスト（実機なし、約 40 秒）
    python3 simulator/test_selfcal.py          # 合否
    python3 simulator/test_selfcal.py -v       # 値も表示

確かめること
  1. MDS: Anchor 間の距離から配置を戻せる（回転・反転は不定）。つながっていなければ断る
  2. 向き・原点: 大まかな座標に合わせる（反転も）、約束の向き（番号最小が原点・2 番目が +x・残りが +y 側）
  3. バンドル調整（合成データ）: 12 x 8 m・Anchor 4 台・Tag が歩く → Anchor 座標が数 cm 以内、距離のオフセットも戻る
  4. シミュレータのログ: 公称の座標が 40cm ずれた設定で動かしても、校正した座標が真値に近づく
  5. 判定: データが少ない・Tag の動きが小さい・TWR と TDoA が食い違うとき、ok にならない
"""
import copy
import sys
from pathlib import Path

import numpy as np
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_sim as R  # noqa: E402
from uwbsim import selfcal as S  # noqa: E402
from uwbsim.server import Server  # noqa: E402

VERBOSE = "-v" in sys.argv
bad = 0


def check(cond, msg):
    global bad
    print(("  ok   " if cond else "  FAIL ") + msg)
    bad += not cond


def err_after_rigid(pos, truth, reflect=True):
    ids = sorted(pos)
    M, t, rms = S.align_rigid(np.array([pos[a][:2] for a in ids], float), np.array([truth[a][:2] for a in ids], float), allow_reflection=reflect)
    return rms, max(float(np.linalg.norm(M @ np.array(pos[a][:2]) + t - np.array(truth[a][:2]))) for a in ids)


TRUE = {0: (-0.3, -0.3), 1: (12.3, -0.3), 2: (12.3, 8.3), 3: (-0.3, 8.3)}
Z = {a: 1.5 for a in TRUE}
F_TRUE = {0: 0.0, 1: 0.06, 2: -0.05, 3: 0.1}


def exact_dists():
    return {(i, j): float(np.hypot(*(np.array(TRUE[i]) - TRUE[j]))) for i in TRUE for j in TRUE if i < j}


print("[MDS: 距離から配置を戻す]")
lay, info = S.layout_from_distances(exact_dists(), Z)
check(info["ok"] and info["stress_mm"] < 1.0, f"正確な距離なら配置が戻る（ストレス {info['stress_mm']:.3f} mm）")
check(err_after_rigid(lay, TRUE)[1] < 1e-3, "剛体で合わせると誤差 1mm 未満")
d3 = {k: float(np.hypot(v, 1.0)) for k, v in exact_dists().items()}     # 高さが違う Anchor（1m 差）の 3 次元距離
zz = {0: 1.5, 1: 1.5, 2: 0.5, 3: 0.5}
d3 = {(i, j): float(np.sqrt(np.sum((np.array([*TRUE[i], zz[i]]) - np.array([*TRUE[j], zz[j]])) ** 2))) for i in TRUE for j in TRUE if i < j}
lay2, _ = S.layout_from_distances(d3, zz)
check(err_after_rigid(lay2, TRUE)[1] < 1e-3, "Anchor の高さが違っても、水平の距離にして戻る")
part = {k: v for k, v in exact_dists().items() if k != (0, 2)}
lay3, info3 = S.layout_from_distances(part, Z)
check(info3["ok"] and err_after_rigid(lay3, TRUE)[1] < 1e-2, "1 ペア測れていなくても戻る")
lay4, info4 = S.layout_from_distances({(0, 1): 12.6}, {0: 1.5, 1: 1.5})
check(not lay4 and not info4["ok"], "2 台だけなら断る: " + info4["reason"])
lay5, info5 = S.layout_from_distances({(0, 1): 5.0, (2, 3): 5.0, (0, 2): 3.0}, {0: 1, 1: 1, 2: 1, 3: 1, 4: 1}, ids=[0, 1, 2, 3, 4])
check(not lay5 and "つながっていません" in info5["reason"], "どこかの Anchor に届いていなければ断る: " + info5["reason"])

print("[向き・原点]")
mirrored = {a: (x, -y) for a, (x, y) in lay.items()}
al, rms = S.align_to_rough(mirrored, {a: (x + 0.2, y - 0.1) for a, (x, y) in TRUE.items()})
check(rms < 0.01 and max(np.hypot(al[a][0] - TRUE[a][0] - 0.2, al[a][1] - TRUE[a][1] + 0.1) for a in TRUE) < 0.01,
      "反転・回転した配置を、大まかな座標（0.2 m ずれ）に合わせる")
can = S.canonical_frame(mirrored, margin_m=0.3)
check(abs(min(p[0] for p in can.values()) + 0.3) < 1e-9 and abs(min(p[1] for p in can.values()) + 0.3) < 1e-9,
      "約束の向き: 四隅の外側 0.3 m の余白（左下が -0.3, -0.3）")
check(abs(can[1][1] - can[0][1]) < 1e-9 and can[1][0] > can[0][0] and can[3][1] > can[0][1],
      "A1 が A0 の +x 方向、A3 が +y 側")
check(err_after_rigid(can, TRUE, reflect=False)[1] < 1e-3, "反転していない配置になる（鏡像のままではない）")

print("[観測のまとめ（エポック）]")
col = S.EpochCollector(window_s=0.02, min_gap_s=0.0)
for k in range(3):
    t0 = k * 0.05
    for n, (i, j) in enumerate([(0, 1), (1, 2), (2, 3)]):
        col.add(("tag", 1), 0.5, i, j, t0 + 0.004 * n, 0.1 * n)
col.add(("tag", 1), 0.5, 0, 1, 1.0, 0.0)      # 1 本だけのエポックは採らない
col._close(("tag", 1))
check(len(col.epochs) == 3 and all(len(e["meas"]) == 3 for e in col.epochs), "3 本そろった時刻を 1 エポックにまとめる（1 本だけは採らない）")
col2 = S.EpochCollector(window_s=0.02, min_gap_s=0.25)
for k in range(10):
    for n, (i, j) in enumerate([(0, 1), (1, 2), (2, 3)]):
        col2.add(("tag", 1), 0.5, i, j, k * 0.05 + 0.004 * n, 0.0)
col2._close(("tag", 1))
check(len(col2.epochs) <= 3, f"同じ Tag は 0.25 秒おきに 1 つ（{len(col2.epochs)} 個）")


def synth(seed, n_ep=1500, toa=0.05, twr_sig=0.03, area=1.0):
    rng = np.random.default_rng(seed)
    dists = {k: v + rng.normal(0, twr_sig) for k, v in exact_dists().items()}
    col = S.EpochCollector(min_gap_s=0.0)
    p = np.array([6.0, 4.0])
    v = np.array([1.0, 0.5])
    for k in range(n_ep):
        p = p + v * 0.25
        for c, hi in ((0, 12.0 * area), (1, 8.0 * area)):
            lo = 6.0 - hi / 2 + 0.5 if area < 1 else 0.5
            if p[c] < lo or p[c] > (lo + hi - 1.0):
                v[c] *= -1
        ra = [np.sqrt(np.sum((p - np.array(TRUE[a])) ** 2) + (0.5 - 1.5) ** 2) for a in sorted(TRUE)]
        for (i, j) in [(0, 1), (1, 2), (2, 3)]:
            col.add((0, 1), 0.5, i, j, k * 0.25 + 0.004 * (i + 1), ra[j] - ra[i] + F_TRUE[j] - F_TRUE[i] + rng.normal(0, toa))
    col._close((0, 1))
    return dists, col.epochs


print("[バンドル調整（合成データ: 12 x 8 m、Anchor 4 台、Tag が歩く、TDoA 雑音 5cm）]")
errs, oerrs = [], []
for seed in range(3):
    dists, eps = synth(seed)
    out = S.calibrate(dists, eps, Z, margin_m=0.3)
    rms, mx = err_after_rigid(out["pos"], TRUE, reflect=False)
    errs.append(mx)
    oerrs.append(max(abs(out["offsets"][a] - F_TRUE[a]) for a in TRUE))
    if VERBOSE:
        print(f"   seed {seed}: 最大誤差 {mx * 1000:.0f}mm、オフセットの誤差 {oerrs[-1] * 1000:.0f}mm、{out['quality']['verdict']}、σ {max(out['quality']['sigma'].values()) * 100:.1f}cm")
check(max(errs) < 0.10, f"Anchor 座標の誤差が 10cm 未満（最大 {max(errs) * 100:.1f}cm、3 回）")
check(float(np.mean(errs)) < 0.07, f"平均では 7cm 未満（{np.mean(errs) * 100:.1f}cm）")
check(max(oerrs) < 0.10, f"距離のオフセットも 10cm 以内で戻る（最大誤差 {max(oerrs) * 100:.1f}cm）")
dists, eps = synth(0)
out = S.calibrate(dists, eps, Z, margin_m=0.3)
check(out["quality"]["verdict"] == "ok", f"十分なデータなら ok: {out['quality']['verdict']} {out['quality']['reasons']}")
check(abs(min(p[0] for p in out["pos"].values()) + 0.3) < 0.1, "約束の向きに出る（左下の Anchor が -0.3 のあたり）")
bad_init = {a: (x + 0.5, y - 0.4) for a, (x, y) in TRUE.items()}
bad_init[1] = (TRUE[1][0] - 0.6, TRUE[1][1] + 0.5)
out_r = S.calibrate(dists, eps, Z, rough=bad_init)
check(err_after_rigid(out_r["pos"], TRUE)[1] < 0.10, "大まかな座標に合わせる場合も、座標は真値に近い（rough の誤差は 0.5〜0.8m）")
# 0.5〜0.8m ずれた配置から精密化を始めても、TWR と TDoA で戻る（MDS を使わない場合の収束）
r = S.bundle_adjust({a: (x + 0.5, y - 0.4) for a, (x, y) in TRUE.items()} | {1: (TRUE[1][0] - 0.6, TRUE[1][1] + 0.5)}, Z, eps, twr=dists)
check(r["ok"] and err_after_rigid(r["pos"], TRUE)[1] < 0.10, f"0.5〜0.8m ずれた配置から始めても収束する（誤差 {err_after_rigid(r['pos'], TRUE)[1] * 100:.1f}cm）")

print("[判定]")
q_few = S.calibrate(dists, eps[:60], Z, margin_m=0.3)["quality"]
check(q_few["verdict"] in ("weak", "poor") and any("少ない" in x for x in q_few["reasons"]), f"データが少なければ ok にならない: {q_few['reasons']}")
d_small, e_small = synth(0, n_ep=1500, area=0.25)
q_small = S.calibrate(d_small, e_small, Z, margin_m=0.3)["quality"]
check(q_small["verdict"] != "ok" and any("範囲" in x for x in q_small["reasons"]), f"Tag の動きが小さければ ok にならない: {q_small['reasons']}")
dirty = {k: v + (0.5 if k == (0, 2) else 0.0) for k, v in dists.items()}      # TWR の 1 ペアだけ 50cm 長い（遮り）
q_dirty = S.calibrate(dirty, eps, Z, margin_m=0.3)
check(q_dirty["quality"]["verdict"] != "ok" and q_dirty["consistency_m"] > 0.10,
      f"TWR と TDoA が食い違えば ok にならない（食い違い {q_dirty['consistency_m'] * 100:.0f}cm）")
none = S.calibrate(dists, [], Z, margin_m=0.3)
check(none["ok"] and none["quality"]["verdict"] == "weak" and none["stage"].startswith("mds"), "TDoA がなければ、距離だけの配置を出して weak")
check(not S.calibrate({}, eps, Z)["ok"], "Anchor 間の距離がなければ（rough もなければ）断る")

print("[シミュレータのログ: 公称の座標が 40cm ずれた設定で動かす（Anchor 4 台・Tag 10 台・40 秒）]")
sc = yaml.safe_load(open(HERE / "config" / "scenario.yaml", encoding="utf-8"))
cfg = yaml.safe_load(open(HERE / "config" / "server.yaml", encoding="utf-8"))
sc = copy.deepcopy(sc)
sc["num_anchors"] = 4
# 構造物は、この試験を作ったときの 3 本の線分に固定する（シミュレータの世界の構造物を変えても、この試験の入力が変わらないように）
sc["nlos"]["obstacles"] = [
    {"name": "6 中央構造物", "p0": [5.16, 3.20], "p1": [6.93, 4.86], "height": 0.50},
    {"name": "7 青側", "p0": [10.20, 6.80], "p1": [10.20, 7.80], "height": 1.00},
    {"name": "7 赤側", "p0": [1.80, 0.20], "p1": [1.80, 1.20], "height": 1.00},
]
sc["duration_s"] = 40.0
sc["seed"] = 5
cfg["anchors"] = cfg["anchors"][:4]
sim, log, truth, _ = R.run_scenario(sc, cfg)
true_pos = {a["id"]: a["pos"] for a in sim.anchors}              # シミュレータの真値（測量の誤差つき）
wrong = copy.deepcopy(cfg)
rng = np.random.default_rng(0)
for a in wrong["anchors"]:
    a["pos"] = [a["pos"][0] + rng.choice([-1, 1]) * 0.4, a["pos"][1] + rng.choice([-1, 1]) * 0.4, a["pos"][2]]
srv = Server(wrong)
srv.collector = S.EpochCollector(min_gap_s=0.2)
for t, b in log:
    srv.feed(t, b)
twr = {k: v[0] for k, v in srv.twr.pair_distances(min_samples=50).items()}
z = {a["id"]: a["pos"][2] for a in wrong["anchors"]}
rough = {a["id"]: a["pos"] for a in wrong["anchors"]}
out = S.calibrate(twr, srv.collector.epochs, z, rough=rough)
e_wrong = err_after_rigid({a["id"]: a["pos"] for a in wrong["anchors"]}, true_pos, reflect=False)[1]
e_cal = err_after_rigid(out["pos"], true_pos, reflect=False)[1]
if VERBOSE:
    print(f"   エポック {len(srv.collector.epochs)}、設定の誤差 {e_wrong * 100:.1f}cm → 校正後 {e_cal * 100:.1f}cm、{out['quality']['verdict']}、"
          f"offsets {({a: round(v, 3) for a, v in out['offsets'].items()})}")
check(len(srv.collector.epochs) > 300, f"サーバが Tag・基準点の観測を集めた（{len(srv.collector.epochs)} エポック）")
check(e_wrong > 0.35, f"設定の座標は本当にずれている（{e_wrong * 100:.0f}cm）")
check(e_cal < 0.12, f"校正した座標は真値に近い（設定の誤差 77cm から 12cm 未満へ）（{e_cal * 100:.1f}cm）")
check(out["quality"]["verdict"] in ("ok", "weak"), f"判定は poor ではない: {out['quality']['verdict']} {out['quality']['reasons']}")

print("\nALL OK" if not bad else f"\n{bad} FAILED")
sys.exit(1 if bad else 0)
