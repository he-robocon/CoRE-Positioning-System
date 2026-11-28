"""出力のなめらかさ（固定ラグのスムージング、solver.output_lag_s）のテスト（実機なし、約 20 秒）
    python3 simulator/test_smoothing.py          # 合否
    python3 simulator/test_smoothing.py -v       # 値も表示

背景（2026-11-27）
  EKF は速いロボット（5 m/s²）に遅れないよう加速度の想定（accel_sigma）を大きくしているので、止まっていても
  測定の雑音に合わせて位置が動く（机の上の実機ログで、0.2 秒ごとに 2.9cm）。
  「止まっているか」を判定して切り替える方式も試したが、雑音の大きさで振る舞いが変わり、シミュレーションと実機の
  両方では使えなかった。そこで、出力を output_lag_s だけ遅らせ、そのあとの測定も使って位置を求め直す
  （固定ラグの RTS スムーザ）。止まっているときも動いているときも同じ計算で雑音が減る。

確かめること（Anchor 4台・Tag 10台・40秒。ロボットは目的地で 3 秒止まってから次へ動く）。ラグなし（0 秒）と比べる
  1. 位置の誤差: RMS が 85% 未満、95% が悪化しない
  2. なめらかさ: 0.2 秒ごとの「推定の動き − 真の動き」の中央値が 60% 未満
  3. 止まっている間（直前 1 秒ずっと止まっている）の 0.2 秒ごとの動きの中央値が 60% 未満
  4. 出力率 99% 以上
  5. 遅れ: 出力が届くまでの時間（出力の時刻から、サーバに出た時刻まで）の中央値が output_lag_s 〜 output_lag_s + 0.1 秒
"""
import copy
import sys
from pathlib import Path

import numpy as np
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_sim as R  # noqa: E402

VERBOSE = "-v" in sys.argv
DURATION_S = 40.0
bad = 0


def check(cond, msg):
    global bad
    print(("  ok   " if cond else "  FAIL ") + msg)
    bad += not cond


sc = yaml.safe_load(open(HERE / "config" / "scenario.yaml", encoding="utf-8"))
cfg = yaml.safe_load(open(HERE / "config" / "server.yaml", encoding="utf-8"))
LAG = float(cfg["solver"]["output_lag_s"])
sc = copy.deepcopy(sc)
sc["num_anchors"] = 4
sc["duration_s"] = DURATION_S
sc["seed"] = 4
sc["motion"].update(speed_range=[0.5, 2.0], accel_max=3.0, pause_s=3.0)
cfg["anchors"] = cfg["anchors"][:4]
cfg["solver"]["output_hz"] = 5.0       # このテストの基準は 0.2 秒ごとの出力。20Hz との比べ方は一番下
_sim, log, truth, _ = R.run_scenario(sc, cfg)


def analyse(lag: float):
    c = copy.deepcopy(cfg)
    c["solver"]["output_lag_s"] = lag
    srv = R.replay(c, log)
    per_tag, overall, e_all = R.evaluate(srv, truth, DURATION_S, skip_s=3.0)
    jit, still_steps, delay = [], [], []
    for tid, v in per_tag.items():
        if not len(v["err"]):
            continue
        tr = truth[tid]
        jit.append(np.linalg.norm(np.diff(v["est"], axis=0) - np.diff(v["gt"], axis=0), axis=1))
        # 直前 1 秒ずっと止まっている出力
        moving = np.r_[False, np.linalg.norm(np.diff(tr["xy"], axis=0), axis=1) > 1e-6]     # 0.01 秒ごと
        cum = np.r_[0, np.cumsum(moving)]
        idx = np.clip(np.searchsorted(tr["t"], v["t"]), 0, len(tr["t"]) - 1)
        still = (cum[idx + 1] - cum[np.clip(idx - 100, 0, None)]) == 0
        d = np.linalg.norm(np.diff(v["est"], axis=0), axis=1)
        still_steps.append(d[still[1:] & still[:-1]])
        # 遅れ: サーバに出た時刻 − 出力の時刻（真の時刻に直す）
        out = np.array(srv.outputs[tid])
        delay.append(out[:, 3] - np.interp(out[:, 0], tr["local"], tr["t"]))
    return dict(rms=overall["rms"], p95=overall["p95"], avail=overall["avail"],
                jit=np.median(np.concatenate(jit)), still=np.median(np.concatenate(still_steps)),
                delay=np.median(np.concatenate(delay)))


r0, r1 = analyse(0.0), analyse(LAG)
if VERBOSE:
    for k, r in (("lag 0", r0), (f"lag {LAG}", r1)):
        print(k, {a: round(float(b), 4) for a, b in r.items()})
print(f"[ラグ {LAG} 秒 と ラグなし の比較]")
check(r1["rms"] < 0.85 * r0["rms"], f"RMS {r0['rms']*100:.1f} → {r1['rms']*100:.1f}cm（85% 未満）")
check(r1["p95"] <= r0["p95"], f"95% {r0['p95']*100:.1f} → {r1['p95']*100:.1f}cm（悪化しない）")
check(r1["jit"] < 0.6 * r0["jit"], f"なめらかさ（0.2 秒ごとの動きの誤差の中央値）{r0['jit']*100:.1f} → {r1['jit']*100:.1f}cm（60% 未満）")
check(r1["still"] < 0.6 * r0["still"], f"止まっている間の 0.2 秒ごとの動き {r0['still']*100:.1f} → {r1['still']*100:.1f}cm（60% 未満）")
check(r1["avail"] >= 0.99, f"出力率 {r1['avail']*100:.1f}%")
check(LAG <= r1["delay"] <= LAG + 0.1, f"届くまでの時間の中央値 {r1['delay']:.3f} 秒（ラグなし {r0['delay']:.3f} 秒）")

# 出力を 20Hz にしても、位置の精度が落ちず（同じ測定から求めるので、細かく出すだけ）、出力数が約 4 倍になる
print("[出力 5Hz と 20Hz（2026-11-28 に server.yaml を 20Hz にした）]")
c20 = copy.deepcopy(cfg)
c20["solver"]["output_hz"] = 20.0
srv5, srv20 = R.replay(cfg, log), R.replay(c20, log)
_p, ov5, _e = R.evaluate(srv5, truth, DURATION_S, skip_s=3.0)
_p, ov20, _e = R.evaluate(srv20, truth, DURATION_S, skip_s=3.0)
n5, n20 = sum(len(v) for v in srv5.outputs.values()), sum(len(v) for v in srv20.outputs.values())
check(ov20["rms"] <= ov5["rms"] * 1.05, f"RMS {ov5['rms']*100:.1f} → {ov20['rms']*100:.1f}cm（5% 以上悪くならない）")
check(ov20["p95"] <= ov5["p95"] * 1.05, f"95% {ov5['p95']*100:.1f} → {ov20['p95']*100:.1f}cm（5% 以上悪くならない）")
check(ov20["avail"] >= 0.99, f"出力率 {ov20['avail']*100:.1f}%")
check(3.8 < n20 / n5 < 4.2, f"出力の数 {n5} → {n20}（約 4 倍）")

print("\nALL OK" if not bad else f"\n{bad} FAILED")
sys.exit(1 if bad else 0)
