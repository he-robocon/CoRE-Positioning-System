"""Tag の EKF の初期化・発散のテスト（実機なし、数秒）
    python3 simulator/test_ekf_init.py

実機（2026-11-24、机の上の 1m 四方に Anchor 4台）で、TDoA の測定にペアごとの一定のずれ（NLOS）があり、
どの点にも合わなかった。そのとき初期化の最小二乗が無限遠（1e16 m）へ逃げ、それを「成功」として
TRACKING と表示していた。初期化の出発点もフィールド中央 (6, 4) に固定だった。
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from uwbsim.server import TagEKF  # noqa: E402

CFG = dict(accel_sigma=4.0, gate_chi2=9.0, reinit_after_rejects=25)
SQUARE = {0: [0.0, 0.0, 0.0], 1: [1.0, 0.0, 0.0], 2: [1.0, 1.0, 0.0], 3: [0.0, 1.0, 0.0]}
FIELD = {0: [-0.3, -0.3, 2.5], 1: [12.3, -0.3, 2.5], 2: [12.3, 8.3, 2.5], 3: [-0.3, 8.3, 2.5]}
PAIRS = [(0, 1), (1, 2), (2, 3), (3, 0)]
SLOT = 0.004

bad = 0


def check(cond, msg):
    global bad
    print(("  ok   " if cond else "  FAIL ") + msg)
    bad += not cond


def anc(d):
    return {k: np.array(v, float) for k, v in d.items()}


def feed(ekf, a, z, meas_fn, n_sf, t0=0.0):
    """スーパーフレーム n_sf 回分、隣接ペアの TDoA を入れる。各スーパーフレームのあとの位置を返す"""
    track = []
    for k in range(n_sf):
        for m, (i, j) in enumerate(PAIRS):
            t = t0 + k * 0.05 + (m + 1) * SLOT
            ekf.update(t, a[i], a[j], SLOT, meas_fn(i, j), 0.08)
        track.append(None if ekf.x is None else ekf.x[:2].copy())
    return track


def exact(a, p, z):
    pp = np.array([p[0], p[1], z])
    return lambda i, j: np.linalg.norm(pp - a[j]) - np.linalg.norm(pp - a[i])


def far(track, a, limit):
    c = np.mean([v[:2] for v in a.values()], axis=0)
    return [p for p in track if p is not None and np.linalg.norm(p - c) > limit]


# 1. 1m 四方・正しい測定 → 正しく初期化できる
a = anc(SQUARE)
ekf = TagEKF(0.0, CFG, a)
track = feed(ekf, a, 0.0, exact(a, (0.3, 0.6), 0.0), 20)
p = track[-1]
check(p is not None and np.linalg.norm(p - [0.3, 0.6]) < 0.02, f"1m square, exact TDoA -> position (0.3, 0.6): got {p}")

# 2. 実機のずれた測定（ペアごとの中央値、どの点にも合わない）→ 無限遠を受け入れない
real = {(0, 1): -0.127, (1, 2): -0.823, (2, 3): +1.247, (3, 0): +0.300}
ekf = TagEKF(0.0, CFG, a)
track = feed(ekf, a, 0.0, lambda i, j: real[(i, j)], 40)
check(not far(track, a, 5.0), "1m square, biased TDoA from the real log -> never accepts a far-away position")

# 3. フィールド（12 x 8 m）でもこれまでどおり初期化できる
f = anc(FIELD)
ekf = TagEKF(0.6, CFG, f)
track = feed(ekf, f, 0.6, exact(f, (2.0, 6.0), 0.6), 20)
p = track[-1]
check(p is not None and np.linalg.norm(p - [2.0, 6.0]) < 0.02, f"field 12x8, exact TDoA -> position (2.0, 6.0): got {p}")

# 4. 正しく初期化したあと、測定がずれても、Anchor から大きく離れた所へ流れない
ekf = TagEKF(0.0, CFG, a)
feed(ekf, a, 0.0, exact(a, (0.5, 0.5), 0.0), 10)
track = feed(ekf, a, 0.0, lambda i, j: real[(i, j)], 200, t0=1.0)
check(not far(track, a, 5.0), "after a good start, biased TDoA does not drag the state far away")

print(f"\n{'NG' if bad else 'OK'}: {bad} failed")
sys.exit(1 if bad else 0)
