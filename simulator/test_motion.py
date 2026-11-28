"""移動中の安定性のテスト（実機なし、約 30 秒）
    python3 simulator/test_motion.py          # 合否
    python3 simulator/test_motion.py -v       # シナリオ・Tag ごとの値も表示

Anchor 4 台（実機と同じ）・Tag 10 台がフィールドを動き回り、他のロボットの胴体で遮られる（NLOS）シミュレーションで、
次の基準（2026-11-24 に決めた）を確かめる。
  飛び       出力 1 回（0.2 s）の間の推定の動きと、真の動きとの差（ベクトル）が 30 cm を超える出力が
             ふつうの動きで 2 % 以下、速い動きで 2.5 % 以下
  外れ       誤差 50 cm 超えの出力が 2 % 以下
  発散       最大誤差 3 m 以下（間違った解にはまって離れていかない）
  出力率     99 % 以上、出力の途切れ 0.5 s 以下
  速さ       ふつう（0.5〜2.0 m/s、3 m/s²）と速い動き（1.0〜3.0 m/s、5 m/s²）の両方

はじめは「どの飛びも 30 cm 以下」としたが、Anchor 4 台では、Tag が多くの Anchor から同時に遮られる間
（シミュレータでは 1 秒近く続くことがある）に 1〜2 m の飛びが出力の約 1.5 % で残り、満たせなかったので、
割合の基準にした。遮りのモデル（scenario.yaml）は仮の値なので、実機の移動試験（fieldtest/evaluate_path.py）と比べる。
修正前（2026-11-24）: 速い動きで最大誤差 17 m、外れ 4.2 %、飛び 1.9 %。
速い動きの飛びの基準は、EKF の加速度の想定（accel_sigma）を 4 → 6 にしても 1 本（seed 2）が 2.1 % だったので、
シミュレータに合わせ込まないよう 2.5 % にした（ユーザーと相談して決めた）。
"""
import copy
import sys
from pathlib import Path

import numpy as np
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_sim as R  # noqa: E402

JUMP_M = 0.30
OUTLIER_M = 0.50
OUTLIER_MAX_PCT = 2.0
MAX_ERR_M = 3.0
AVAIL_MIN = 0.99
GAP_MAX_S = 0.5
DURATION_S = 30.0
SEEDS = (1, 2, 3)
MOTIONS = {
    "normal": dict(speed_range=[0.5, 2.0], accel_max=3.0),
    "fast": dict(speed_range=[1.0, 3.0], accel_max=5.0),
}
JUMP_MAX_PCT = {"normal": 2.0, "fast": 2.5}   # 30 cm を超える飛びの割合の上限 [%]


def run(motion: dict, seed: int, solver: dict | None = None):
    """1 シナリオを走らせて評価する。solver でサーバの設定（solver）の一部を上書きできる（比較用）"""
    sc = yaml.safe_load(open(HERE / "config" / "scenario.yaml", encoding="utf-8"))
    cfg = yaml.safe_load(open(HERE / "config" / "server.yaml", encoding="utf-8"))
    sc = copy.deepcopy(sc)
    sc["num_anchors"] = 4
    sc["seed"] = seed
    sc["duration_s"] = DURATION_S
    sc["motion"].update(motion)
    cfg["anchors"] = cfg["anchors"][:4]
    cfg["solver"]["output_hz"] = 5.0       # 基準（飛び 30cm など）は 0.2 秒ごとの出力で決めた。server.yaml は 20Hz（2026-11-28）
    if solver:
        cfg["solver"].update(solver)
    _sim, log, truth, _ = R.run_scenario(sc, cfg)
    srv = R.replay(cfg, log)
    per, overall, _e = R.evaluate(srv, truth, DURATION_S)
    return per, overall


def jumps(v):
    """出力ごとの「飛び」: 推定の動きと真の動きとの差（ベクトル）[m]"""
    if v["n"] < 2:
        return np.zeros(0)
    return np.linalg.norm(np.diff(v["est"], axis=0) - np.diff(v["gt"], axis=0), axis=1)


def tag_metrics(v):
    """Tag 1 台の、飛び・外れ・途切れ"""
    if not v["n"]:
        return dict(jump=np.inf, jump_pct=100.0, outlier_pct=100.0, gap=np.inf)
    j = jumps(v)
    gap = float(np.max(np.diff(v["t"]))) if v["n"] > 1 else np.inf
    return dict(jump=float(j.max()) if len(j) else 0.0, jump_pct=100.0 * float(np.mean(j > JUMP_M)) if len(j) else 0.0,
                outlier_pct=100.0 * float(np.mean(v["err"] > OUTLIER_M)), gap=gap)


def main():
    verbose = "-v" in sys.argv
    bad = 0
    for name, motion in MOTIONS.items():
        for seed in SEEDS:
            per, ov = run(motion, seed)
            m = {tid: tag_metrics(v) for tid, v in per.items()}
            j = np.concatenate([jumps(v) for v in per.values()])
            jump_pct = 100.0 * float(np.mean(j > JUMP_M)) if len(j) else 100.0
            out_pct = 100.0 * np.mean(np.concatenate([v["err"] for v in per.values() if v["n"]]) > OUTLIER_M)
            gap = max(x["gap"] for x in m.values())
            ok = (jump_pct <= JUMP_MAX_PCT[name] and out_pct <= OUTLIER_MAX_PCT and ov["max"] <= MAX_ERR_M
                  and ov["avail"] >= AVAIL_MIN and gap <= GAP_MAX_S)
            bad += not ok
            print(f"  {'ok  ' if ok else 'FAIL'} {name:<6} seed {seed}: jump>{JUMP_M*100:.0f}cm {jump_pct:4.2f} %  "
                  f">{OUTLIER_M*100:.0f}cm {out_pct:4.2f} %  max err {ov['max']*100:5.1f} cm  avail {ov['avail']*100:5.1f} %  "
                  f"gap {gap:.2f} s  (RMS {ov['rms']*100:4.1f} cm, 95% {ov['p95']*100:4.1f} cm, jump max {j.max()*100:5.1f} cm)")
            if verbose:
                for tid, x in sorted(m.items()):
                    print(f"         Tag{tid:<3} jump>{JUMP_M*100:.0f}cm {x['jump_pct']:4.2f} % (max {x['jump']*100:5.1f} cm)  "
                          f">{OUTLIER_M*100:.0f}cm {x['outlier_pct']:4.2f} %  "
                          f"gap {x['gap']:.2f} s  RMS {per[tid]['rms']*100:4.1f} cm")
    print(f"\n{'NG' if bad else 'OK'}: {bad} failed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
