#!/usr/bin/env python3
"""ロボットの移動速度の上限（solver.max_speed_mps）のテスト（実機なし）
    python3 simulator/test_speed_limit.py

加速度の想定（accel_sigma）が「速度の変わりやすさ」を決めるのに対し、これは推定する速さそのものに上限をかける。
0 は上限なし（既定。今までと同じ動き）。上限をこえた速度は、向きを保ったまま上限の速さにする。
"""
import math
import sys
from pathlib import Path

import numpy as np
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from uwbsim.server import TagEKF  # noqa: E402

bad = 0


def check(c, msg):
    global bad
    print(("  ok   " if c else "  FAIL ") + msg)
    bad += not c


cfg = yaml.safe_load(open(HERE / "config" / "server.yaml", encoding="utf-8"))["solver"]
anc = {0: np.array([0.0, 0.0, 2.5]), 1: np.array([12.0, 0.0, 2.5]), 2: np.array([12.0, 8.0, 2.5]), 3: np.array([0.0, 8.0, 2.5])}


def ekf(limit, v=(10.0, 0.0)):
    c = dict(cfg)
    c["max_speed_mps"] = limit
    e = TagEKF(0.5, c, anc)
    e.x = np.array([3.0, 3.0, v[0], v[1]])
    e.P = np.eye(4) * 0.1
    e.t = 0.0
    return e


def speed(e):
    return math.hypot(e.x[2], e.x[3])


print("[速度の上限]")
e = ekf(3.0)
e.predict(0.05)
check(abs(speed(e) - 3.0) < 1e-9, f"上限 3 m/s: 10 m/s の速度が 3 m/s になる（{speed(e):.3f}）")
check(abs(math.atan2(e.x[3], e.x[2])) < 1e-9, "向きは変えない（x 方向のまま）")
e = ekf(3.0, v=(6.0, 8.0))
e.predict(0.05)
check(abs(speed(e) - 3.0) < 1e-9 and abs(e.x[2] / e.x[3] - 0.75) < 1e-9, "斜めの速度も、向きを保ったまま 3 m/s")
e = ekf(3.0, v=(1.0, 1.0))
e.predict(0.05)
check(abs(speed(e) - math.sqrt(2)) < 1e-9, "上限より遅い速度は変えない")
e = ekf(0.0)
e.predict(0.05)
check(abs(speed(e) - 10.0) < 1e-9, "0 は上限なし（今までと同じ）")
e = TagEKF(0.5, {k: v for k, v in cfg.items() if k != "max_speed_mps"}, anc)
e.x, e.P, e.t = np.array([3.0, 3.0, 10.0, 0.0]), np.eye(4) * 0.1, 0.0
e.predict(0.05)
check(abs(speed(e) - 10.0) < 1e-9, "設定に max_speed_mps がなくても動く（上限なし）")
e = ekf(0.0)
e.cfg["max_speed_mps"] = 4.0
e.predict(0.05)
check(abs(speed(e) - 4.0) < 1e-9, "動いている推定器でも、上限を変えるとすぐ効く")
e = ekf(3.0)
e.predict(0.05)
check(abs(e.x[0] - (3.0 + 3.0 * 0.05)) < 1e-9, "位置は、上限をかけた速度で進む")

print("[設定ページの項目]")
sys.path.insert(0, str(HERE.parent / "server"))
import calibration as C  # noqa: E402
sp = C.SOLVER_SPEC_BY_KEY.get("max_speed_mps")
check(sp is not None and sp["kind"] == "float" and sp["default"] == 0.0 and sp["min"] == 0.0 and sp["max"] >= 10, "設定ページに「移動速度の上限」の項目がある（既定 0 = 上限なし）")
check(C.clean_solver({"max_speed_mps": 4.5}) == {"max_speed_mps": 4.5}, "4.5 m/s は受け付ける")
try:
    C.clean_solver({"max_speed_mps": -1})
    neg = False
except ValueError:
    neg = True
check(neg, "負の値は断る")

print("\nALL OK" if not bad else f"\n{bad} FAILED")
sys.exit(1 if bad else 0)
