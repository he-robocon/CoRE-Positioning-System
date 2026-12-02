"""フィールド CAD（STEP）→ 3D 表示用の箱（simulator/tools/step_boxes.py）のテスト（実機なし、約 1 秒。CAD のファイルは要らない）
    python3 simulator/test_step_boxes.py

確かめること
  1. 小さな STEP（手で作った、箱 1 個を 2 か所に置いた組み立て）を読んで、箱の位置・向き・大きさが合う（座標の変換も）
  2. 円弧の外形: 半円は、弧の上にある端だけを入れる
  3. 実際の CAD から作った server/web/field3d.json が、config/field.yaml の寸法（図3-1 と CAD で確かめた値）と合っている
     （壁・置き場・スポット・土台・中央の高さと位置）。CAD を取り替えたら、このテストが field.yaml とのずれを教える
"""
import itertools
import json
import math
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "tools"))
import step_boxes as SB  # noqa: E402
from uwbsim import field as F  # noqa: E402

bad = 0


def check(cond, msg):
    global bad
    print(("  ok   " if cond else "  FAIL ") + msg)
    bad += not cond


def raises_value_error(f) -> bool:
    try:
        f()
    except ValueError:
        return True
    return False


def mini_step(formation: str = "PRODUCT_DEFINITION_FORMATION", linked: bool = False,
              odd_edge: bool = False, parent_first: bool = False) -> str:
    """組み立て asm の中に、箱 part（100 × 200 × 300 mm）を 2 か所に置いた STEP。
    formation: PRODUCT_DEFINITION_FORMATION の型の名前（CoRE-1 の CAD は PRODUCT_DEFINITION_FORMATION_WITH_SPECIFIED_SOURCE。そのときは第 4 引数がつく）
    linked: 立体を別の形（ADVANCED_BREP_SHAPE_REPRESENTATION）に入れ、部品の形（SHAPE_REPRESENTATION）と
    SHAPE_REPRESENTATION_RELATIONSHIP でつなぐ（CoRE-1 の CAD の書き方）
    odd_edge: 端点が頂点ではなく ORIENTED_EDGE になっている辺を 1 本混ぜる（CoRE-1 の CAD に 9 本ある。飛ばして読み進める）
    parent_first: 組み立ての関係を（親の形, 子の形）の順に書き、変換の 2 つの項目も親側が先（CoRE-1 の CAD。CoRE-2 の CAD は子が先）。
                  変換は「1 つめの形 → 2 つめの形」なので、親が先なら親 → 子で、子 → 親にするには逆にする
    """
    extra = ",.NOT_KNOWN." if formation.endswith("WITH_SPECIFIED_SOURCE") else ""
    e = []
    add = e.append
    add("#1 = PRODUCT('asm','asm','',(#90));")
    add(f"#2 = {formation}('','',#1{extra});")
    add("#3 = PRODUCT_DEFINITION('design','',#2,#91);")
    add("#4 = PRODUCT('part','part','',(#90));")
    add(f"#5 = {formation}('','',#4{extra});")
    add("#6 = PRODUCT_DEFINITION('design','',#5,#91);")
    add("#10 = CARTESIAN_POINT('',(0.,0.,0.));")
    add("#11 = DIRECTION('',(0.,0.,1.));")
    add("#12 = DIRECTION('',(1.,0.,0.));")
    add("#13 = AXIS2_PLACEMENT_3D('',#10,#11,#12);")
    corners = list(itertools.product((0.0, 100.0), (0.0, 200.0), (0.0, 300.0)))
    for k, (x, y, z) in enumerate(corners):
        add(f"#{20 + k} = CARTESIAN_POINT('',({x},{y},{z}));")
        add(f"#{30 + k} = VERTEX_POINT('',#{20 + k});")
    for k in range(4):                              # 8 頂点がすべて辺の端になるように
        add(f"#{44 + k} = EDGE_CURVE('',#{30 + 2 * k},#{31 + 2 * k},#99,.T.);")
        add(f"#{48 + k} = ORIENTED_EDGE('',*,*,#{44 + k},.T.);")
    if odd_edge:
        add("#66 = EDGE_CURVE('',#48,#49,#99,.T.);")
        add("#67 = ORIENTED_EDGE('',*,*,#66,.T.);")
        add("#43 = EDGE_LOOP('',(#67,#48,#49,#50,#51));")
    else:
        add("#43 = EDGE_LOOP('',(#48,#49,#50,#51));")
    add("#42 = FACE_BOUND('',#43,.T.);")
    add("#41 = ADVANCED_FACE('',(#42),#98,.T.);")
    add("#40 = CLOSED_SHELL('',(#41));")
    add("#52 = MANIFOLD_SOLID_BREP('',#40);")
    if linked:
        add("#53 = SHAPE_REPRESENTATION('',(#13),#97);")
        add("#59 = ADVANCED_BREP_SHAPE_REPRESENTATION('',(#13,#52),#97);")
        add("#65 = SHAPE_REPRESENTATION_RELATIONSHIP('NONE','NONE',#53,#59);")
    else:
        add("#53 = SHAPE_REPRESENTATION('',(#13,#52),#97);")
    add("#54 = PRODUCT_DEFINITION_SHAPE('','',#6);")
    add("#55 = SHAPE_DEFINITION_REPRESENTATION(#54,#53);")
    add("#56 = PRODUCT_DEFINITION_SHAPE('','',#3);")
    add("#57 = SHAPE_REPRESENTATION('',(#13),#97);")
    add("#58 = SHAPE_DEFINITION_REPRESENTATION(#56,#57);")
    # 置き場所 1: (1000, 500, 2000) で向きはそのまま
    add("#60 = CARTESIAN_POINT('',(1000.,500.,2000.));")
    add("#61 = AXIS2_PLACEMENT_3D('',#60,#11,#12);")
    # 置き場所 2: (1000, 500, 2000)、Z 軸が +X、X 軸が +Y（箱の x → 世界の Y、y → Z、z → X）
    add("#62 = DIRECTION('',(1.,0.,0.));")
    add("#63 = DIRECTION('',(0.,1.,0.));")
    add("#64 = AXIS2_PLACEMENT_3D('',#60,#62,#63);")
    for k, pl in enumerate((61, 64)):
        b = 100 + 10 * k
        first, second = ("#57,#53", f"#{pl},#13") if parent_first else ("#53,#57", f"#13,#{pl}")
        add(f"#{b} = ( REPRESENTATION_RELATIONSHIP('','',{first}) REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION(#{b + 1}) "
            f"SHAPE_REPRESENTATION_RELATIONSHIP() );")
        add(f"#{b + 1} = ITEM_DEFINED_TRANSFORMATION('','',{second});")
        add(f"#{b + 2} = NEXT_ASSEMBLY_USAGE_OCCURRENCE('{k}','N{k}','',#3,#6,$);")
        add(f"#{b + 3} = PRODUCT_DEFINITION_SHAPE('Placement','',#{b + 2});")
        add(f"#{b + 4} = CONTEXT_DEPENDENT_SHAPE_REPRESENTATION(#{b},#{b + 3});")
    return "DATA;\n" + "\n".join(e) + "\nENDSEC;\n"


print("[小さな STEP（箱 1 個を 2 か所に置いた組み立て）]")
st = SB.Step(mini_step())
boxes = SB.build(st)
check(len(boxes) == 2 and all(b["name"] == "part" and b["path"] == "asm/part" for b in boxes), f"部品 2 個（{len(boxes)}）")
parts = sorted((SB.to_world(b, SB.step_to_field()) for b in boxes), key=lambda p: p["half"][0])


def aabb(p):
    c, A, h = np.array(p["center"]), np.array(p["axes"]), np.array(p["half"])
    r = np.abs(A.T) @ h
    return c - r, c + r


# 置き場所 1: 世界 X 1000〜1100、Y 500〜700、Z 2000〜2300（mm）→ x 8.109〜8.209、y 13.700〜14.000、z −0.527〜−0.327（m）
lo, hi = aabb(parts[0])
check(np.allclose(lo, [8.109, 13.700, -0.527], atol=1e-3) and np.allclose(hi, [8.209, 14.000, -0.327], atol=1e-3),
      f"向きそのまま: 世界の範囲 {lo.round(3).tolist()} 〜 {hi.round(3).tolist()}")
# 置き場所 2: 世界 X 1000〜1300、Y 500〜600、Z 2000〜2200 → x 8.109〜8.409、y 13.8〜14.0、z −0.527〜−0.427
lo, hi = aabb(parts[1])
check(np.allclose(lo, [8.109, 13.800, -0.527], atol=1e-3) and np.allclose(hi, [8.409, 14.000, -0.427], atol=1e-3),
      f"90° 回した置き場所: 世界の範囲 {lo.round(3).tolist()} 〜 {hi.round(3).tolist()}")
for p in parts:
    A = np.array(p["axes"])
    check(np.allclose(A @ A.T, np.eye(3), atol=1e-4) and np.linalg.det(A) > 0, "軸は直交で右手系（鏡にならない）")

print("[CoRE-1 の CAD の書き方（PRODUCT_DEFINITION_FORMATION_WITH_SPECIFIED_SOURCE）]")
bx = SB.build(SB.Step(mini_step("PRODUCT_DEFINITION_FORMATION_WITH_SPECIFIED_SOURCE")))
check(len(bx) == 2 and all(b["name"] == "part" and b["path"] == "asm/part" for b in bx), f"この型でも部品 2 個を読める（{len(bx)}）")

bx = SB.build(SB.Step(mini_step("PRODUCT_DEFINITION_FORMATION_WITH_SPECIFIED_SOURCE", linked=True)))
check(len(bx) == 2 and all(b["name"] == "part" for b in bx), f"立体が別の形（ADVANCED_BREP）にあり、形の関係でつながる書き方も読める（{len(bx)}）")
if len(bx) == 2:
    ref = sorted((SB.to_world(b, SB.step_to_field()) for b in SB.build(SB.Step(mini_step()))), key=lambda p: p["half"][0])
    got = sorted((SB.to_world(b, SB.step_to_field()) for b in bx), key=lambda p: p["half"][0])
    check(all(np.allclose(a["center"], b["center"]) and np.allclose(a["half"], b["half"]) for a, b in zip(ref, got)), "つなぎ方が違っても、箱の位置・大きさは同じ")

ref = sorted((SB.to_world(b, SB.step_to_field()) for b in SB.build(SB.Step(mini_step()))), key=lambda p: p["half"][0])
got = sorted((SB.to_world(b, SB.step_to_field()) for b in SB.build(SB.Step(mini_step(parent_first=True)))), key=lambda p: p["half"][0])
check(len(got) == 2 and all(np.allclose(a["center"], b["center"], atol=1e-4) and np.allclose(a["half"], b["half"], atol=1e-4) and np.allclose(a["axes"], b["axes"], atol=1e-4)
                            for a, b in zip(ref, got)), "関係が（親, 子）の順で書かれた CAD でも、同じ位置・向きになる")
bx = SB.build(SB.Step(mini_step(odd_edge=True)))
check(len(bx) == 2 and np.allclose(bx[0]["lo"], [0, 0, 0]) and np.allclose(bx[0]["hi"], [100, 200, 300]),
      "端点が頂点でない辺があっても、飛ばして箱を作れる（箱の大きさは変わらない）")

print("[CoRE-1 の CAD の座標 → フィールドの座標]")
T1 = SB.step_to_field("core-1")
pt = lambda X, Y, Z: (T1 @ np.array([X, Y, Z, 1.0]))[:3]  # noqa: E731
# 赤の補給ゾーンの外側の角（X 9649）・ストライダーエリア（赤側）の端（Z 14800）・床の上面（Y 2142）が原点
check(np.allclose(pt(9649.0, 2142.0, 14800.0), [0, 0, 0], atol=1e-6), "CAD の (X 9649, Z 14800, 床の上面) がフィールドの原点（赤サイドの角）")
check(np.allclose(pt(-17951.0, 2142.0, 33200.0), [27.6, 18.4, 0], atol=1e-6), "反対の角が (27.6, 18.4)（CAD の全体 27.6 × 18.4 m）")
check(np.allclose(pt(9649.0, 3142.0, 14800.0), [0, 0, 1.0], atol=1e-6), "CAD の Y が上（1000 mm 上がると z が 1 m）")
check(np.linalg.det(T1[:3, :3]) > 0, "鏡にならない（回転だけ。CAD の赤が x の小さい側になるよう 180° 回す）")
check(np.allclose(SB.step_to_field("core-2"), SB.step_to_field()), "既定は今までどおり CoRE-2")
check(raises_value_error(lambda: SB.step_to_field("core-9")), "知らないリーグは ValueError")

print("[円弧の外形]")
st2 = SB.Step("DATA;\n#1 = CARTESIAN_POINT('',(0.,0.,0.));\n#2 = DIRECTION('',(0.,0.,1.));\n#3 = DIRECTION('',(1.,0.,0.));\n"
              "#4 = AXIS2_PLACEMENT_3D('',#1,#2,#3);\n#5 = CIRCLE('',#4,50.);\nENDSEC;\n")
half = SB.arc_extremes(st2, 5, np.array([50.0, 0, 0]), np.array([-50.0, 0, 0]), True)       # 反時計回りの上半分
ys = [p[1] for p in half]
check(any(abs(y - 50) < 1e-6 for y in ys) and not any(y < -1e-6 for y in ys), "半円（上半分）は、上の端だけを入れる（下の端は入れない）")
full = SB.arc_extremes(st2, 5, np.array([50.0, 0, 0]), np.array([50.0, 0, 0]), True)
check(min(p[1] for p in full) < -49.9 and max(p[1] for p in full) > 49.9, "全円は上下とも入れる")

print("[server/web/field3d.json と config/field.yaml]")
J = json.load(open(HERE.parent / "server" / "web" / "field3d.json", encoding="utf-8"))
P = J["parts"]
check(J["unit"] == "m" and J["frame"] == "field" and len(P) > 100, f"フィールドの座標（m）の部品 {len(P)} 個")
lo = np.min([aabb(p)[0] for p in P], axis=0)
hi = np.max([aabb(p)[1] for p in P], axis=0)
check(lo[0] > -0.05 and hi[0] < 12.05 and lo[1] > -0.05 and hi[1] < 8.05 and lo[2] > -0.02 and hi[2] < 1.2,
      f"部品はフィールドの中（x {lo[0]:.2f}〜{hi[0]:.2f}、y {lo[1]:.2f}〜{hi[1]:.2f}、z {lo[2]:.3f}〜{hi[2]:.3f} m）")


def group_aabb(prefix):
    pp = [p for p in P if "/".join(p["path"].split("/")[1:3]) == prefix]
    return np.min([aabb(p)[0] for p in pp], axis=0), np.max([aabb(p)[1] for p in pp], axis=0), len(pp)


fm = F.load()
sts = {(s["name"], s["team"]): s for s in F.structures(fm)}
for grp, nm in (("spot_zone_red/base", "platform"), ("spot_zone_red/wall", "wall"),
                ("spot_zone_red/holder_red", "mini RP container shelf"), ("spot_zone_red/spot-nocontainer", "spot")):
    glo, ghi, n = group_aabb(grp)
    s = sts[(nm, "red")]
    pts = np.array(s["poly"])
    ylo, yhi = pts.min(axis=0), pts.max(axis=0)
    ok = (np.allclose(glo[:2], ylo, atol=0.006) and np.allclose(ghi[:2], yhi, atol=0.006) and abs(ghi[2] - s["height"]) < 0.006)
    check(ok, f"{nm}: CAD（{n} 部品）x {glo[0]:.3f}〜{ghi[0]:.3f}、y {glo[1]:.3f}〜{ghi[1]:.3f}、高さ {ghi[2]:.3f} と field.yaml が 6mm 以内で同じ")
# 中央（45° の長方形）: 45° の軸に投影した大きさで比べる
u = np.array([math.cos(math.pi / 4), math.sin(math.pi / 4)])
v = np.array([-u[1], u[0]])
for grp, nm in (("common_zone/base", "common zone base"), ("common_zone/holder_common", "common mini RP container shelf"),
                ("common_zone/wall", "common zone wall")):
    pp = [p for p in P if "/".join(p["path"].split("/")[1:3]) == grp]
    pts = []
    for p in pp:
        c, A, h = np.array(p["center"]), np.array(p["axes"]), np.array(p["half"])
        pts += [c + sum(sg[k] * h[k] * A[k] for k in range(3)) for sg in itertools.product((-1, 1), repeat=3)]
    pts = np.array(pts)
    L = (pts[:, :2] @ u).max() - (pts[:, :2] @ u).min()
    Wd = (pts[:, :2] @ v).max() - (pts[:, :2] @ v).min()
    s = sts[(nm, "neutral")]
    q = np.array(s["poly"])
    yl, yw = np.linalg.norm(q[1] - q[0]), np.linalg.norm(q[2] - q[1])
    check(abs(L - yl) < 0.01 and abs(Wd - yw) < 0.01 and abs(pts[:, 2].max() - s["height"]) < 0.006,
          f"{nm}: CAD {L*1000:.0f} × {Wd*1000:.0f}mm、高さ {pts[:, 2].max()*1000:.0f}mm と field.yaml が同じ（1cm 以内）")

print("[server/web/field3d_core1.json と config/field_core1.yaml（CoRE-1 の CAD）]")
J1 = json.load(open(HERE.parent / "server" / "web" / "field3d_core1.json", encoding="utf-8"))
P1 = J1["parts"]
fm1 = F.load(HERE / "config" / "field_core1.yaml")
sts1, zs1 = F.structures(fm1), F.zones(fm1)
check(J1["unit"] == "m" and J1["frame"] == "field" and len(P1) > 300, f"フィールドの座標（m）の部品 {len(P1)} 個")
lo = np.min([aabb(p)[0] for p in P1], axis=0)
hi = np.max([aabb(p)[1] for p in P1], axis=0)
check(lo[0] > -1e-3 and hi[0] < 27.6 + 1e-3 and lo[1] > -1e-3 and hi[1] < 18.4 + 1e-3 and lo[2] > -0.02 and hi[2] < 1.2,
      f"部品は全体 27.6 × 18.4 m の中（x {lo[0]:.2f}〜{hi[0]:.2f}、y {lo[1]:.2f}〜{hi[1]:.2f}、z {lo[2]:.3f}〜{hi[2]:.3f} m）")
check(not any(p["name"] == "fence" for p in P1), "外周のフェンス（枠の形で、箱にすると床一面の板になる）は入れていない")


def top_group(name, pred=lambda p: True):
    pp = [p for p in P1 if p["path"].split("/")[1] == name and pred(p)]
    pts = np.vstack([np.array([np.array(p["center"]) + sum(sg[k] * p["half"][k] * np.array(p["axes"][k]) for k in range(3))
                               for sg in itertools.product((-1, 1), repeat=3)]) for p in pp])
    return pts, len(pp)


def zone_box(name, team):
    q = np.array(next(z for z in zs1 if z["name"] == name and z["team"] == team)["poly"])
    return q.min(axis=0), q.max(axis=0)


def same_box(pts, lo_, hi_, tol, what):
    glo, ghi = pts.min(axis=0), pts.max(axis=0)
    check(np.allclose(glo[:2], lo_, atol=tol) and np.allclose(ghi[:2], hi_, atol=tol),
          f"{what}: CAD x {glo[0]:.3f}〜{ghi[0]:.3f}、y {glo[1]:.3f}〜{ghi[1]:.3f} と field_core1.yaml が {tol*1000:.0f}mm 以内で同じ")


pts, n = top_group("red-supply-zone")
q = np.array([z["poly"] for z in zs1 if z["name"] == "manual replenishment area" and z["team"] == "red"]).reshape(-1, 2)
same_box(pts, q.min(axis=0), q.max(axis=0), 0.006, f"赤の補給ゾーン（{n} 部品）")
pts, n = top_group("blue-supply-zone")
q = np.array([z["poly"] for z in zs1 if z["name"] == "manual replenishment area" and z["team"] == "blue"]).reshape(-1, 2)
same_box(pts, q.min(axis=0), q.max(axis=0), 0.006, f"青の補給ゾーン（{n} 部品）")
for nm, y0, y1 in (("strider-area-red", 0.0, 1.5), ("strider-area-blue", 16.9, 18.4)):
    pts, n = top_group(nm)
    same_box(pts, [1.8, y0], [25.8, y1], 0.006, nm)
bt = next(z for z in zs1 if z["name"] == "battle area")["poly"]
bpts = np.array(bt)
check(np.allclose(bpts.min(axis=0), [1.8, 1.7]) and np.allclose(bpts.max(axis=0), [25.8, 16.7]),
      "戦闘エリア（CAD の床 24 × 15 m）の位置は x 1.8〜25.8、y 1.7〜16.7（ストライダーエリアとの間は 0.2m）")
for grp, nm, team, tol in (("base-bunker-red", "bunker", "red", 0.006), ("slope_red", "slope", "red", 0.006),
                           ("banker-center_red", "center bunker", "red", 0.02)):
    pts, n = top_group(grp)
    s_ = next(x for x in sts1 if x["name"] == nm and x["team"] == team)
    q = np.array(s_["poly"])
    same_box(pts, q.min(axis=0), q.max(axis=0), tol, f"{nm}（{n} 部品）")
    check(abs(pts[:, 2].max() - s_["height"]) < 0.006 or nm == "RP container shelf", f"  高さ CAD {pts[:, 2].max():.3f} m と field_core1.yaml {s_['height']} m が同じ")
# スポットの壁と置き場（斜めの外形）: 部品全体の点がすべて yaml の長方形の中（3cm 以内）に入り、長方形の大きさが外形の最小の長方形と同じ
pts, n = top_group("side_wall_red")
q = np.array(next(x for x in sts1 if x["name"] == "RP container shelf" and x["team"] == "red")["poly"])
ax_u, ax_v = q[1] - q[0], q[2] - q[1]
Lu, Lv = np.linalg.norm(ax_u), np.linalg.norm(ax_v)
ax_u, ax_v = ax_u / Lu, ax_v / Lv
rel = pts[:, :2] - q.mean(axis=0)
au, av = rel @ ax_u, rel @ ax_v
check(np.abs(au).max() <= Lu / 2 + 0.03 and np.abs(av).max() <= Lv / 2 + 0.03 and abs(2 * np.abs(au).max() - Lu) < 0.03 and abs(2 * np.abs(av).max() - Lv) < 0.03,
      f"スポットの壁と置き場（{n} 部品）: 外形 {2 * np.abs(au).max():.3f} × {2 * np.abs(av).max():.3f} m が field_core1.yaml の長方形 {Lu:.3f} × {Lv:.3f} m と 3cm 以内で同じ")
# 陣地: 高さ 0.3m を超える部品が本体、床近くの部品が枠
for lab, pred, nm in (("本体（高さ 0.3m を超える部品）", lambda p: aabb(p)[1][2] > 0.3, "base"), ("枠（床から 0.2m 未満）", lambda p: aabb(p)[1][2] < 0.2, "base frame")):
    pts, n = top_group("base_v5_red", pred)
    s_ = next(x for x in sts1 if x["name"] == nm and x["team"] == "red")
    q = np.array(s_["poly"])
    same_box(pts, q.min(axis=0), q.max(axis=0), 0.015, f"赤の陣地の{lab}（{n} 部品）")
pts, _ = top_group("base_v5_red")
check(abs(pts[:, 2].max() - 1.085) < 0.006, f"陣地の高さ（ダメージパネルまで）{pts[:, 2].max():.3f} m が 1.085 m")
pts, n = top_group("centerzone")
cs_ = next(x for x in sts1 if x["name"] == "common RP container shelf")
check(np.allclose(pts[:, :2].mean(axis=0), np.mean(cs_["poly"], axis=0), atol=0.02) and abs(pts[:, 2].max() - cs_["height"]) < 0.006,
      f"中央の置き場: CAD の中心 {pts[:, :2].mean(axis=0).round(3).tolist()}、高さ {pts[:, 2].max():.3f} m と field_core1.yaml が同じ")
walls = [p for p in P1 if p["path"].split("/")[1] == "side_wall_red" and p["name"] == "wall_panel"]
check(walls and abs(max(aabb(p)[1][2] for p in walls) - 0.84) < 0.025, "スポットの壁のパネルの高さは約 0.82〜0.84 m（yaml の壁は 0.84 m）")
for nm in ("no-entry zone",):
    pp = sorted((p for p in P1 if p["name"] == "noentry-zone"), key=lambda p: p["center"][0])
    got = [np.array(p["center"][:2]) for p in pp]
    want = sorted((np.mean(z["poly"], axis=0) for z in zs1 if z["name"] == nm), key=lambda c: c[0])
    check(len(got) == 2 and all(np.allclose(g, w, atol=0.03) for g, w in zip(got, want)), f"{nm} の中心は CAD（2 つ）と field_core1.yaml が 3cm 以内で同じ")

print("\nALL OK" if not bad else f"\n{bad} FAILED")
sys.exit(1 if bad else 0)
