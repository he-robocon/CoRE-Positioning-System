"""人による遮蔽（NLOS）のモデルのテスト（実機なし、約 10 秒）
    python3 simulator/test_people.py

フィールドのまわりに立つ・歩く人（審判・操作する人・観客。体の高さ 1.75m、半径 0.25m の円柱）が、
Anchor から Tag への見通しと、Anchor 同士の見通しを遮るかどうかを確かめる。
確かめること:
  - Anchor の高さ 1.5m だと、Anchor のすぐ前に立つ人が見通しを遮るが、2.5m だと遮らない
  - フィールドの中ほどに立つ人は、2.5m でも遮る（ロボットの影と同じ）
  - Anchor 同士の見通しは、1.5m だと人に遮られ、2.5m だと遮られない
  - 歩く人はフィールドの外のまわりだけを歩き、near_anchor_prob に従って Anchor のそばで立ち止まる
  - 人の設定がないとき・人 0 人のときは、これまでのシミュレーションと 1 バイトも変わらない
"""
import copy
import sys
from pathlib import Path

import numpy as np
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from uwbsim import sim as S  # noqa: E402

bad = 0


def check(cond, msg):
    global bad
    print(("  ok   " if cond else "  FAIL ") + msg)
    bad += not cond


SC = yaml.safe_load(open(HERE / "config" / "scenario.yaml", encoding="utf-8"))
CFG = yaml.safe_load(open(HERE / "config" / "server.yaml", encoding="utf-8"))
W, H = SC["field"]


def make(people, anchor_z=1.5, duration=1.0):
    sc = copy.deepcopy(SC)
    cfg = copy.deepcopy(CFG)
    sc["duration_s"] = duration
    sc["num_anchors"] = 4
    cfg["anchors"] = [dict(a, pos=[a["pos"][0], a["pos"][1], anchor_z]) for a in cfg["anchors"][:4]]
    # このテストは人による遮りだけを見る。フィールドの構造物（field.yaml）は入れない
    # （Tag を置く中央は構造物の中で、構造物のほうが先に見通しを遮ってしまうため）
    sc["nlos"] = dict(sc["nlos"], obstacles=[])
    if people is not None:
        sc["nlos"] = dict(sc["nlos"], people=people)
    return sc, cfg, S.Simulator(sc, cfg)


# 角の Anchor 0（-0.3, -0.3）から斜めに 1 m 内側に、人が 1 人立っている
STATIC = dict(height_m=1.75, radius_m=0.25, static=[[0.4, 0.4]])
tag_xyz = np.array([6.0, 4.0, 0.6])

print("[Anchor から Tag への見通し]")
for z, expect in ((1.5, True), (2.5, False)):
    _, cfg, sim = make(STATIC, anchor_z=z)
    a0 = np.array([-0.3, -0.3, z])
    tag = next(n for n in sim.rx_nodes if n["type"] == S.P.NODE_TAG)
    got = sim.blocked(tag, tag_xyz, a0, 0.0)
    check(got == expect, f"Anchor 高さ {z} m: Anchor の約 1 m 前の人は Tag（0.6m）への見通しを{'遮る' if expect else '遮らない'}（{got}）")

MID = dict(height_m=1.75, radius_m=0.25, static=[[3.0, 2.0]])      # (-0.3,-0.3) から (6, 4) の途中あたり
for z in (1.5, 2.5):
    _, cfg, sim = make(MID, anchor_z=z)
    a0 = np.array([-0.3, -0.3, z])
    tag = next(n for n in sim.rx_nodes if n["type"] == S.P.NODE_TAG)
    # 人は (3.0, 2.0)。Tag を (6.0, 4.0) に置くと人は経路の真ん中ほど
    check(sim.blocked(tag, tag_xyz, a0, 0.0), f"Anchor 高さ {z} m: 経路の真ん中に立つ人は遮る")
    check(not sim.blocked(tag, np.array([6.0, 0.0, 0.6]), a0, 0.0), f"Anchor 高さ {z} m: 人が経路から離れていれば遮らない")

print("[Anchor 同士の見通し]")
LINK = dict(height_m=1.75, radius_m=0.25, static=[[6.0, -0.3]])      # Anchor 0（-0.3, -0.3）と 1（12.3, -0.3）の真ん中
for z, expect in ((1.5, True), (2.5, False)):
    _, cfg, sim = make(LINK, anchor_z=z)
    a0, a1 = np.array([-0.3, -0.3, z]), np.array([12.3, -0.3, z])
    got = sim.blocked_by_people(a0, a1, 0.0)
    check(got == expect, f"Anchor 高さ {z} m: 長辺の真ん中に立つ人は Anchor 同士の見通しを{'遮る' if expect else '遮らない'}（{got}）")

print("[歩く人]")
WALK = dict(height_m=1.75, radius_m=0.25, walkers=6, ring_m=1.0, speed_range=[0.3, 1.0], pause_s=20.0,
            near_anchor_prob=1.0, near_anchor_radius_m=1.2)
_, cfg, sim = make(WALK, duration=60.0)
check(len(sim.people) == 6, f"人が 6 人（{len(sim.people)}）")
ts = np.arange(0, 60.0, 0.5)
pts = np.array([[sim.person_pos(p, t) for t in ts] for p in sim.people])      # (人, 時刻, xy)
inside = (pts[..., 0] > 0) & (pts[..., 0] < W) & (pts[..., 1] > 0) & (pts[..., 1] < H)
check(not inside.any(), "歩く人はフィールドの中に入らない")
check(pts[..., 0].min() > -1.0 - 0.01 and pts[..., 0].max() < W + 1.0 + 0.01
      and pts[..., 1].min() > -1.0 - 0.01 and pts[..., 1].max() < H + 1.0 + 0.01, "フィールドの端から ring_m（1m）より遠くには行かない")
anc = np.array([a["pos"][:2] for a in cfg["anchors"][:4]])
dmin = np.linalg.norm(pts[:, :, None, :] - anc[None, None, :, :], axis=3).min(axis=2)
check((dmin < 1.5).mean() > 0.3, f"near_anchor_prob=1（20 秒ほど立ち止まる）なら、時間の 3 割以上は Anchor の 1.5m 以内（{(dmin < 1.5).mean():.0%}）")
moved = np.abs(np.diff(pts, axis=1)).sum()
check(moved > 10.0, f"人は動く（移動距離の合計 {moved:.0f} m）")
_, _, sim2 = make(WALK, duration=60.0)
check(all(np.allclose(sim.person_pos(p, 17.3), sim2.person_pos(q, 17.3)) for p, q in zip(sim.people, sim2.people)),
      "同じ seed なら同じ動き")

print("[人なしのとき、これまでと変わらない]")


def log_of(people):
    sc, cfg, sim = make(people, duration=3.0)
    log, _truth, stats = sim.run()
    return [b for _, b in log], stats


base, st0 = log_of(None)
zero, st1 = log_of(dict(walkers=0, static=[]))
check(base == zero, f"人 0 人は、設定なしと同じバイト列（{len(base)} 個）")
with_people, st2 = log_of(dict(height_m=1.75, radius_m=0.25, static=[[0.4, 0.4], [11.6, 7.6]], walkers=6, near_anchor_prob=0.5))
check(with_people != base, "人がいると結果が変わる")
check(st2["nlos"] > st0["nlos"], f"人がいると NLOS の受信が増える（{st0['nlos']} → {st2['nlos']}）")
check(st0["anchor_link_nlos"] == 0, "人がいなければ Anchor 同士の見通しは遮られない")

print("\nALL OK" if not bad else f"\n{bad} FAILED")
sys.exit(1 if bad else 0)
