"""CoRE フィールドの形（simulator/config/field.yaml）を読んで、使いやすい形にする。

使う側
  - シミュレータ（sim.py）: 構造物の辺を「電波を遮る線分＋高さ」として使う（NLOS の再現）
  - ダッシュボード（server/live_server.py → web/index.html）: ゾーン・構造物の図
  - 測位サーバ: ロボットが入れない場所（構造物の中）の判定（in_structure）
赤サイドだけが書いてあり、青サイドはフィールドの中心について点対称に作る。
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import yaml

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "config" / "field.yaml"


def load(path=None) -> dict:
    with open(path or DEFAULT_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _mirror(pt, size):
    return [round(size[0] - pt[0], 6), round(size[1] - pt[1], 6)]


def _rect_poly(r):
    x0, y0, x1, y1 = r
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def _center_poly(c):
    """中心・大きさ（長さ, 幅）・角度（x 軸から反時計回り）の長方形の 4 隅"""
    cx, cy = c["center"]
    hl, hw = c["size"][0] / 2, c["size"][1] / 2
    a = math.radians(c.get("angle_deg", 0.0))
    ca, sa = math.cos(a), math.sin(a)
    return [[round(cx + dx * ca - dy * sa, 6), round(cy + dx * sa + dy * ca, 6)]
            for dx, dy in ((-hl, -hw), (hl, -hw), (hl, hw), (-hl, hw))]


def _shape_poly(s):
    """赤サイドの構造物・ゾーンの 4 隅。rect: [x0, y0, x1, y1] か、斜めの長方形なら center・size（長さ, 幅）・angle_deg"""
    return _center_poly(s) if "center" in s else _rect_poly(s["rect"])


def structures(fm: dict) -> list[dict]:
    """全部の構造物: [{name, team(red/blue/neutral), poly（4 隅）, height, blocks, confirmed}]"""
    size = fm["size"]
    out = []
    for s in fm["red_corner"]["structures"]:
        poly = _shape_poly(s)
        base = dict(name=s["name"], height=float(s["height"]), blocks=bool(s.get("blocks", True)),
                    confirmed=bool(s.get("confirmed", True)))
        out.append(dict(base, team="red", poly=poly))
        out.append(dict(base, team="blue", poly=[_mirror(p, size) for p in poly]))
    cs = fm.get("center_structures") or ([fm["center_structure"]] if fm.get("center_structure") else [])
    for c in cs:
        out.append(dict(name=c["name"], team="neutral", poly=_center_poly(c), height=float(c["height"]),
                        blocks=bool(c.get("blocks", True)), confirmed=bool(c.get("confirmed", True))))
    return out


def zones(fm: dict) -> list[dict]:
    """スタートゾーン・補給ゾーンなど: [{name, team, poly}]"""
    size = fm["size"]
    out = []
    sz = fm["start_zone"]["red"]
    out.append(dict(name="start zone", team="red", poly=[list(map(float, p)) for p in sz]))
    out.append(dict(name="start zone", team="blue", poly=[_mirror(p, size) for p in sz]))
    for z in fm["red_corner"].get("zones", []):
        poly = _shape_poly(z)
        out.append(dict(name=z["name"], team="red", poly=poly))
        out.append(dict(name=z["name"], team="blue", poly=[_mirror(p, size) for p in poly]))
    for z in fm.get("neutral_zones") or []:      # 戦闘エリアなど、赤青に分けないもの（CoRE-1。そのまま 1 つだけ）
        out.append(dict(name=z["name"], team="neutral", poly=_rect_poly(z["rect"])))
    return out


def obstacles(fm: dict) -> list[dict]:
    """電波を遮る線分: [{name, p0, p1, height}]。構造物の辺（blocks: true のもの）。
    線分と見通し線の交点の高さが height より低ければ遮られる（sim.py の blocked）"""
    segs = []
    for s in structures(fm):
        if not s["blocks"]:
            continue
        poly = s["poly"]
        for k in range(len(poly)):
            segs.append(dict(name=s["name"], p0=poly[k], p1=poly[(k + 1) % len(poly)], height=s["height"]))
    return segs


def in_structure(fm: dict, x: float, y: float, margin: float = 0.0) -> bool:
    """点 (x, y) が構造物（blocks: true）の中か。ロボットはそこに入れないので、あり得ない位置の判定に使う"""
    for s in structures(fm):
        if not s["blocks"]:
            continue
        xs = [p[0] for p in s["poly"]]
        ys = [p[1] for p in s["poly"]]
        if not (min(xs) - margin <= x <= max(xs) + margin and min(ys) - margin <= y <= max(ys) + margin):
            continue                      # 外接する四角の外
        # 凸多角形の内側か（4 隅が反時計回り・時計回りのどちらでも）
        sign = 0
        inside = True
        poly = s["poly"]
        for k in range(len(poly)):
            (ax, ay), (bx, by) = poly[k], poly[(k + 1) % len(poly)]
            cr = (bx - ax) * (y - ay) - (by - ay) * (x - ax)
            L = math.hypot(bx - ax, by - ay)
            if abs(cr) / L <= margin:
                continue
            sg = 1 if cr > 0 else -1
            if sign == 0:
                sign = sg
            elif sg != sign:
                inside = False
                break
        if inside:
            return True
    return False


def to_api(fm: dict) -> dict:
    """ダッシュボード用（JSON にできる形）"""
    return dict(size=list(fm["size"]), zones=zones(fm),
                structures=[dict(name=s["name"], team=s["team"], poly=s["poly"], height=s["height"],
                                 blocks=s["blocks"], confirmed=s["confirmed"]) for s in structures(fm)])


class Occluder:
    """構造物が、Tag から Anchor への見通し（電波の直線）を遮るかを調べる（測位サーバが NLOS の予想に使う）。
    構造物の辺（線分＋高さ）と、見通し線を上から見た線分の交点で、見通しの高さが構造物の高さより低ければ遮られる
    （シミュレータの sim.py の blocked と同じ考え方。ロボットや人は含まない）"""

    def __init__(self, segs: list[dict]):
        self.p0 = np.array([s["p0"] for s in segs], float).reshape(-1, 2)
        self.p1 = np.array([s["p1"] for s in segs], float).reshape(-1, 2)
        self.h = np.array([s["height"] for s in segs], float)

    @classmethod
    def from_field(cls, fm: dict | None = None) -> "Occluder":
        return cls(obstacles(fm if fm is not None else load()))

    def blocked(self, p, a) -> bool:
        """p（Tag、x, y, z）から a（Anchor、x, y, z）への見通しが遮られるか"""
        if not len(self.h):
            return False
        p, a = np.asarray(p, float), np.asarray(a, float)
        r = a[:2] - p[:2]
        sv = self.p1 - self.p0
        den = r[0] * sv[:, 1] - r[1] * sv[:, 0]
        ok = np.abs(den) > 1e-12
        den = np.where(ok, den, 1.0)
        c = self.p0 - p[:2]
        t = (c[:, 0] * sv[:, 1] - c[:, 1] * sv[:, 0]) / den
        u = (c[:, 0] * r[1] - c[:, 1] * r[0]) / den
        hit = ok & (t >= 0) & (t <= 1) & (u >= 0) & (u <= 1)
        return bool(np.any(hit & (p[2] + t * (a[2] - p[2]) < self.h)))
