#!/usr/bin/env python3
"""STEP（AP214）のフィールド CAD を、部品ごとの「向きのついた箱」にする（ダッシュボードの 3D 表示用）。

    python3 simulator/tools/step_boxes.py  CoRE-2-2027-field.STEP  [--out server/web/field3d.json]

実行委員会の CAD（CoRE 2部リーグ フィールドCAD、ルールブック V27.2.3）は約 28MB で、アルミフレームのねじ穴まで入っている。
そのまま表示するのは重く、測位にも要らないので、部品（組み立ての 1 個ずつ）の外形を箱にする。
  - 外部ライブラリは使わない（STEP の必要な部分だけを自前で読む。numpy は使う）
  - 部品の形は頂点と円弧・曲線の制御点から外形の箱を求める（円弧は、通る向きの端だけを入れる）
  - 組み立ての位置・向きは、NEXT_ASSEMBLY_USAGE_OCCURRENCE と ITEM_DEFINED_TRANSFORMATION をたどって求める
  - 色は、STEP に入っている色（部品の面の色で一番多いもの）
CAD の座標は mm で Y が上。フィールドの座標（m、原点は左下・赤サイド側、x が長辺、y が短辺、z が上。config/field.yaml と配信 API と同じ）に直す
（step_to_field）。床の上面を z = 0 にする。床は 12 × 8 m の平面として別に描くので、部品には入れない。
小さい部品（ねじ・ナットなど。最長の辺が min_size_m 未満）は出さない（`--min-size`）。

出力（JSON）: {"unit":"m", "parts":[{"name", "path", "color":[r,g,b], "center":[x,y,z], "axes":[[..],[..],[..]], "half":[hx,hy,hz]}]}
  axes は箱の 3 つの軸（単位ベクトル）、half は各軸の半分の長さ。
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import re
import sys
from pathlib import Path

import numpy as np

ENT = re.compile(r"#(\d+)\s*=\s*([A-Z][A-Z0-9_]*)\s*\((.*?)\)\s*;", re.S)
CPLX = re.compile(
    r"#(\d+)\s*=\s*\(\s*REPRESENTATION_RELATIONSHIP\s*\(\s*'[^']*'\s*,\s*'[^']*'\s*,\s*#(\d+)\s*,\s*#(\d+)\s*\)\s*"
    r"REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION\s*\(\s*#(\d+)\s*\)", re.S)
REF = re.compile(r"#(\d+)")
NUM = re.compile(r"[-+]?\d*\.?\d+(?:[Ee][-+]?\d+)?")


class Step:
    """STEP の実体（#番号 = 種類(引数)）の表。必要な種類だけを読む"""

    KEEP = {"CARTESIAN_POINT", "DIRECTION", "AXIS2_PLACEMENT_3D", "VERTEX_POINT", "EDGE_CURVE", "ORIENTED_EDGE", "EDGE_LOOP",
            "FACE_BOUND", "FACE_OUTER_BOUND", "ADVANCED_FACE", "CLOSED_SHELL", "MANIFOLD_SOLID_BREP", "CIRCLE", "SURFACE_CURVE",
            "B_SPLINE_CURVE_WITH_KNOTS", "PRODUCT", "PRODUCT_DEFINITION_FORMATION", "PRODUCT_DEFINITION",
            "PRODUCT_DEFINITION_SHAPE", "SHAPE_DEFINITION_REPRESENTATION", "NEXT_ASSEMBLY_USAGE_OCCURRENCE",
            "CONTEXT_DEPENDENT_SHAPE_REPRESENTATION", "ITEM_DEFINED_TRANSFORMATION", "STYLED_ITEM", "OVER_RIDING_STYLED_ITEM",
            "PRESENTATION_STYLE_ASSIGNMENT", "SURFACE_STYLE_USAGE", "SURFACE_SIDE_STYLE", "SURFACE_STYLE_FILL_AREA",
            "FILL_AREA_STYLE", "FILL_AREA_STYLE_COLOUR", "COLOUR_RGB", "SHAPE_REPRESENTATION",
            "ADVANCED_BREP_SHAPE_REPRESENTATION", "MANIFOLD_SURFACE_SHAPE_REPRESENTATION"}

    def __init__(self, text: str):
        i = text.find("DATA;")
        text = text[i:] if i >= 0 else text
        self.e: dict[int, tuple[str, str]] = {}
        for m in ENT.finditer(text):
            if m.group(2) in self.KEEP:
                self.e[int(m.group(1))] = (m.group(2), m.group(3))
        self.rel: dict[int, tuple[int, int, int]] = {int(m.group(1)): (int(m.group(2)), int(m.group(3)), int(m.group(4)))
                                                     for m in CPLX.finditer(text)}      # 変換つきの関係: (子の形, 親の形, 変換)

    def refs(self, n: int) -> list[int]:
        return [int(x) for x in REF.findall(self.e[n][1])]

    def point(self, n: int) -> np.ndarray:
        return np.array([float(x) for x in NUM.findall(self.e[n][1].split("(", 1)[1])][:3])

    def direction(self, n: int) -> np.ndarray:
        return np.array([float(x) for x in NUM.findall(self.e[n][1].split("(", 1)[1])][:3])

    def frame(self, n: int) -> np.ndarray:
        """AXIS2_PLACEMENT_3D → 4x4（その座標系の点を、外の座標へ）"""
        r = self.refs(n)
        o = self.point(r[0])
        z = self.direction(r[1]) if len(r) > 1 else np.array([0, 0, 1.0])
        x = self.direction(r[2]) if len(r) > 2 else np.array([1.0, 0, 0])
        z = z / np.linalg.norm(z)
        x = x - z * (x @ z)
        x = x / np.linalg.norm(x)
        y = np.cross(z, x)
        m = np.eye(4)
        m[:3, 0], m[:3, 1], m[:3, 2], m[:3, 3] = x, y, z, o
        return m


def solid_points(st: Step, solid: int, cache: dict) -> np.ndarray:
    """MANIFOLD_SOLID_BREP の外形を決める点（頂点・円弧の端・曲線の制御点）"""
    if solid in cache:
        return cache[solid]
    pts: list[np.ndarray] = []
    seen_edges: set[int] = set()
    shell = st.refs(solid)[0]
    for face in st.refs(shell):
        if face not in st.e or st.e[face][0] != "ADVANCED_FACE":
            continue
        for b in st.refs(face):
            if st.e.get(b, ("",))[0] not in ("FACE_BOUND", "FACE_OUTER_BOUND"):
                continue
            loop = st.refs(b)[0]
            for oe in st.refs(loop):
                ec = st.refs(oe)[0]
                if ec in seen_edges:
                    continue
                seen_edges.add(ec)
                v1, v2, curve = st.refs(ec)[:3]
                same = ".T." in st.e[ec][1].rsplit(",", 1)[-1]
                p1, p2 = st.point(st.refs(v1)[0]), st.point(st.refs(v2)[0])
                pts += [p1, p2]
                c = curve
                if st.e.get(c, ("",))[0] == "SURFACE_CURVE":
                    c = st.refs(c)[0]
                t = st.e.get(c, ("",))[0]
                if t == "CIRCLE":
                    pts += arc_extremes(st, c, p1, p2, same)
                elif t == "B_SPLINE_CURVE_WITH_KNOTS":
                    pts += [st.point(r) for r in st.refs(c)]
    cache[solid] = np.array(pts) if pts else np.zeros((0, 3))
    return cache[solid]


def arc_extremes(st: Step, circle: int, p1, p2, same: bool) -> list[np.ndarray]:
    """円（弧）が、座標軸の向きにいちばん出っぱる点のうち、弧の上にあるもの"""
    r = st.refs(circle)
    fr = st.frame(r[0])
    rad = float(NUM.findall(st.e[circle][1].rsplit(",", 1)[-1])[0])
    c, x, y, n = fr[:3, 3], fr[:3, 0], fr[:3, 1], fr[:3, 2]

    def ang(p):
        d = p - c
        return math.atan2(d @ y, d @ x) % (2 * math.pi)

    full = np.linalg.norm(p1 - p2) < 1e-6
    a0, a1 = (ang(p1), ang(p2)) if same else (ang(p2), ang(p1))
    span = 2 * math.pi if full else (a1 - a0) % (2 * math.pi)
    out = []
    for ax in np.eye(3):
        u, v = ax @ x, ax @ y
        if abs(u) < 1e-12 and abs(v) < 1e-12:
            continue
        for th in (math.atan2(v, u), math.atan2(v, u) + math.pi):       # 軸の向きに最大・最小になる角度
            th %= 2 * math.pi
            if full or (th - a0) % (2 * math.pi) <= span:
                out.append(c + rad * (math.cos(th) * x + math.sin(th) * y))
    return out


def colour_of(st: Step, item: int, memo: dict) -> tuple | None:
    """STYLED_ITEM（または OVER_RIDING_STYLED_ITEM）の色 (r, g, b)"""
    stack, seen = [item], set()
    while stack:
        n = stack.pop()
        if n in seen or n not in st.e:
            continue
        seen.add(n)
        t = st.e[n][0]
        if t == "COLOUR_RGB":
            v = [float(x) for x in NUM.findall(st.e[n][1])[:3]]
            return tuple(round(x, 3) for x in v)
        if t in ("STYLED_ITEM", "OVER_RIDING_STYLED_ITEM", "PRESENTATION_STYLE_ASSIGNMENT", "SURFACE_STYLE_USAGE",
                 "SURFACE_SIDE_STYLE", "SURFACE_STYLE_FILL_AREA", "FILL_AREA_STYLE", "FILL_AREA_STYLE_COLOUR"):
            refs = st.refs(n)
            stack += refs[:-1] if t in ("STYLED_ITEM", "OVER_RIDING_STYLED_ITEM") else refs      # 最後の参照は「色をつける相手」
    return None


def build(st: Step):
    """部品の外形と、組み立ての位置から、世界座標の箱の一覧を作る。戻り値: [{name, path, color, M（箱を作った部品の座標 → 世界）, lo, hi}]"""
    prod_name = {}          # PRODUCT の番号 → 名前
    for n, (t, a) in st.e.items():
        if t == "PRODUCT":
            prod_name[n] = a.split("'")[1]
    pd_prod = {}            # PRODUCT_DEFINITION → 名前
    for n, (t, a) in st.e.items():
        if t == "PRODUCT_DEFINITION":
            pdf = st.refs(n)[0]                          # PRODUCT_DEFINITION_FORMATION
            pd_prod[n] = prod_name[st.refs(pdf)[0]]
    pds_pd = {n: st.refs(n)[0] for n, (t, _) in st.e.items() if t == "PRODUCT_DEFINITION_SHAPE"}      # PDS → PD か NAUO
    # PD の形（SHAPE_DEFINITION_REPRESENTATION(#pds, #形)）
    pd_rep = {}
    for n, (t, a) in st.e.items():
        if t == "SHAPE_DEFINITION_REPRESENTATION":
            pds, rep = st.refs(n)[:2]
            if pds_pd.get(pds) in pd_prod:
                pd_rep[pds_pd[pds]] = rep
    # 形（SHAPE_REPRESENTATION 系）の中の立体と、原点の位置
    def rep_items(rep):
        return st.refs(rep)[:-1] if rep in st.e else []
    # 組み立て: 親 PD → [(子 PD, 変換 子→親)]
    nauo = {n: tuple(st.refs(n)[:2]) for n, (t, _) in st.e.items() if t == "NEXT_ASSEMBLY_USAGE_OCCURRENCE"}      # n → (親 PD, 子 PD)
    children = collections.defaultdict(list)
    for n, (t, a) in st.e.items():
        if t != "CONTEXT_DEPENDENT_SHAPE_REPRESENTATION":
            continue
        rr, pds = st.refs(n)[:2]
        na = pds_pd.get(pds)
        if na not in nauo or rr not in st.rel:
            continue
        _child_rep, _parent_rep, itd = st.rel[rr]
        a_id, b_id = st.refs(itd)[:2]
        m = st.frame(b_id) @ np.linalg.inv(st.frame(a_id))           # 子の座標 → 親の座標
        parent, child = nauo[na]
        children[parent].append((child, m))
    all_children = {c for v in children.values() for c, _ in v}
    roots = [p for p in pd_prod if p not in all_children and p in children]
    # 立体の色: 立体の STYLED_ITEM の色、なければ面の上書きの色の一番多いもの
    solid_col = {}
    face_cols = collections.defaultdict(list)
    for n, (t, a) in st.e.items():
        if t in ("STYLED_ITEM", "OVER_RIDING_STYLED_ITEM"):
            tgt = st.refs(n)[-1] if t == "STYLED_ITEM" else st.refs(n)[-2]
            c = colour_of(st, n, {})
            if c is None:
                continue
            if tgt in st.e and st.e[tgt][0] == "MANIFOLD_SOLID_BREP":
                solid_col[tgt] = c
            else:
                face_cols[tgt].append(c)
    cache: dict = {}
    boxes = []

    def local_box(pd):
        rep = pd_rep.get(pd)
        if rep is None:
            return None
        pts, cols = [], collections.Counter()
        for it in rep_items(rep):
            if st.e.get(it, ("",))[0] == "MANIFOLD_SOLID_BREP":
                p = solid_points(st, it, cache)
                if len(p):
                    pts.append(p)
                if it in solid_col:
                    cols[solid_col[it]] += 100000
                shell = st.refs(it)[0]
                for f in st.refs(shell):
                    for c in face_cols.get(f, []):
                        cols[c] += 1
        if not pts:
            return None
        pts = np.vstack(pts)
        return pts.min(axis=0), pts.max(axis=0), (cols.most_common(1)[0][0] if cols else None)

    def walk(pd, m, path):
        lb = local_box(pd)
        if lb is not None:
            boxes.append(dict(name=pd_prod[pd], path=path, color=lb[2], M=m, lo=lb[0], hi=lb[1]))
        for child, cm in children.get(pd, []):
            walk(child, m @ cm, path + "/" + pd_prod[child])

    for r in roots:
        walk(r, np.eye(4), pd_prod[r])
    return boxes


def to_world(box: dict, to_field: np.ndarray) -> dict:
    """箱（部品の座標の最小・最大）→ 世界の向きのついた箱（中心・軸・半分の長さ）。to_field: CAD の世界 → フィールドの座標（4x4、mm → m を含む）"""
    M = to_field @ box["M"]
    lo, hi = box["lo"], box["hi"]
    c_local = (lo + hi) / 2
    center = (M @ np.r_[c_local, 1])[:3]
    axes = M[:3, :3]
    scale = np.linalg.norm(axes, axis=0)
    half = (hi - lo) / 2 * scale
    axes = axes / scale
    return dict(name=box["name"], path=box["path"], color=list(box["color"]) if box["color"] else None,
                center=[round(float(v), 4) for v in center], axes=[[round(float(v), 5) for v in axes[:, k]] for k in range(3)],
                half=[round(float(v), 4) for v in half])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step")
    ap.add_argument("--out", default=None)
    ap.add_argument("--raw", action="store_true", help="座標の変換をせず（CAD の軸のまま、mm → m だけ）、箱を出す（調べる用）")
    ap.add_argument("--min-size", type=float, default=0.03, help="最長の辺がこれ（m）未満の部品は出さない（既定 0.03）")
    a = ap.parse_args(argv)
    st = Step(Path(a.step).read_text(errors="replace"))
    boxes = [b for b in build(st) if b["name"] != "floor"]
    to_field = np.diag([0.001, 0.001, 0.001, 1.0]) if a.raw else step_to_field()
    parts = [to_world(b, to_field) for b in boxes]
    n_all = len(parts)
    parts = [p for p in parts if 2 * max(p["half"]) >= a.min_size]
    print(f"{len(st.e)} 個の実体、部品 {n_all} 個、小さい部品を除いて {len(parts)} 個", file=sys.stderr)
    out = dict(unit="m", frame="field" if not a.raw else "cad", parts=parts)
    txt = json.dumps(out, separators=(",", ":"), ensure_ascii=False)
    if a.out:
        Path(a.out).write_text(txt, encoding="utf-8")
    else:
        print(txt)
    return 0


# CAD の世界（mm）: X = 長辺（左端 −7109）、Y = 上（床の上面 1027）、Z = 短辺（8000〜16000。青サイドが Z が小さい側）。
# フィールドの座標へ: x = X + 7109、y = 16000 − Z、z = Y − 1027（mm → m）。右手系のまま（鏡にしない）。
# 確かめ方: 赤サイドの土台は CAD で X −5609〜−5159、Z 13600〜16000 → x 1.50〜1.95、y 0〜2.4（ルールブック図3-1 と一致）
CAD_X0_MM, CAD_Z1_MM, CAD_FLOOR_Y_MM = -7109.0, 16000.0, 1027.0


def step_to_field() -> np.ndarray:
    """CAD の世界（mm、Y が上）→ フィールドの座標（m、z が上）の 4x4"""
    return np.array([[0.001, 0, 0, (-CAD_X0_MM) * 0.001],
                     [0, 0, -0.001, CAD_Z1_MM * 0.001],
                     [0, 0.001, 0, -CAD_FLOOR_Y_MM * 0.001],
                     [0, 0, 0, 1.0]])


if __name__ == "__main__":
    sys.exit(main())
