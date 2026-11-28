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


def mini_step() -> str:
    """組み立て asm の中に、箱 part（100 × 200 × 300 mm）を 2 か所に置いた STEP"""
    e = []
    add = e.append
    add("#1 = PRODUCT('asm','asm','',(#90));")
    add("#2 = PRODUCT_DEFINITION_FORMATION('','',#1);")
    add("#3 = PRODUCT_DEFINITION('design','',#2,#91);")
    add("#4 = PRODUCT('part','part','',(#90));")
    add("#5 = PRODUCT_DEFINITION_FORMATION('','',#4);")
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
    add("#43 = EDGE_LOOP('',(#48,#49,#50,#51));")
    add("#42 = FACE_BOUND('',#43,.T.);")
    add("#41 = ADVANCED_FACE('',(#42),#98,.T.);")
    add("#40 = CLOSED_SHELL('',(#41));")
    add("#52 = MANIFOLD_SOLID_BREP('',#40);")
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
        add(f"#{b} = ( REPRESENTATION_RELATIONSHIP('','',#53,#57) REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION(#{b + 1}) "
            f"SHAPE_REPRESENTATION_RELATIONSHIP() );")
        add(f"#{b + 1} = ITEM_DEFINED_TRANSFORMATION('','',#13,#{pl});")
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

print("\nALL OK" if not bad else f"\n{bad} FAILED")
sys.exit(1 if bad else 0)
