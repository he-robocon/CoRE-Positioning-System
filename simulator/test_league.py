"""リーグ（CoRE-1 / CoRE-2）の設定のテスト（実機なし、約 1 秒）
    python3 simulator/test_league.py

leagues.yaml の読み方（uwbsim/league.py）と、CoRE-1 のフィールドの形（config/field_core1.yaml）を確かめる。
CoRE-1 の寸法は、ルールブック v26.0.1 13章の本文と図の寸法がこのテストに直接書いてある（yaml を直したときに、
ルールブックとずれていないことを確かめるため）。
"""
import collections
import copy
import sys
from pathlib import Path

import numpy as np
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from uwbsim import field as F   # noqa: E402
from uwbsim import league as LG  # noqa: E402

bad = 0


def check(cond, msg):
    global bad
    print(("  ok   " if cond else "  FAIL ") + msg)
    bad += not cond


def area(poly):
    p = np.asarray(poly, float)
    x, y = p[:, 0], p[:, 1]
    return abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 2


def bbox(poly):
    p = np.asarray(poly, float)
    return p.min(axis=0), p.max(axis=0)


base = yaml.safe_load(open(HERE / "config" / "server.yaml", encoding="utf-8"))
book = LG.load()

print("[leagues.yaml]")
check(LG.ids(book) == ["core-2", "core-1"] or sorted(LG.ids(book)) == ["core-1", "core-2"], f"リーグは core-1 と core-2: {LG.ids(book)}")
check(LG.default(book) == "core-2", "既定は core-2（これまでの 12 × 8 m の設定）")
check([LG.label(book, i) for i in LG.ids(book)].count("CoRE-1") == 1 and "CoRE-2" in [LG.label(book, i) for i in LG.ids(book)],
      "表示名は CoRE-1 / CoRE-2")
try:
    LG.entry(book, "core-9")
    check(False, "知らないリーグは ValueError")
except ValueError as e:
    check("core-9" in str(e), f"知らないリーグは ValueError（{e}）")
check(LG.pick(book, None, None) == "core-2" and LG.pick(book, None, "core-1") == "core-1" and LG.pick(book, "core-2", "core-1") == "core-2",
      "起動時の選び方: 引数 > 設定ファイルの league > 既定")

print("[設定への当て方]")
snap = copy.deepcopy(base)
c2 = LG.apply(base, book, "core-2")
check(base == snap, "元の設定は書き換えない")
check(c2["anchors"] == base["anchors"] and c2["tags"] == base["tags"] and c2["league"] == "core-2",
      "core-2 は server.yaml のまま（Anchor・Tag が同じ）")
c1 = LG.apply(base, book, "core-1")
check(base == snap, "core-1 を当てても元の設定は書き換わらない")
check(c1["league"] == "core-1" and c1["anchors"] != base["anchors"], "core-1 は Anchor が違う")
check(c1["solver"] == base["solver"] and c1["timing"] == base["timing"], "override に書かなかったもの（solver・timing）は server.yaml のまま")
check(len(c1["tags"]) == 14 and len({t["id"] for t in c1["tags"]}) == 14, "Tag は 14 台（7 vs 7）で ID が重ならない")
check([t["robot"] for t in c1["tags"]].count("RED 7") == 1 and sum(t["robot"].startswith("RED") for t in c1["tags"]) == 7
      and sum(t["robot"].startswith("BLUE") for t in c1["tags"]) == 7, "赤 7・青 7")
check(all(0.3 <= t["antenna_z"] <= 1.0 for t in c1["tags"]), "Tag のアンテナ高さは 0.3〜1.0m（ロボットの高さ上限 1.0m）")
check(Path(c1["field_file"]).name == "field_core1.yaml" and Path(c2["field_file"]).name == "field.yaml", "フィールドの形のファイル")

print("[ファイル名はリーグごと]")
check(LG.derived_path("logs/calibration.json", "core-2", book) == "logs/calibration.json", "既定のリーグは今までと同じ名前（今の校正が使える）")
check(LG.derived_path("logs/calibration.json", "core-1", book) == "logs/calibration.core-1.json", "ほかのリーグは名前にリーグが入る")
check(LG.derived_path("bias.json", "core-1", book) == "bias.core-1.json", "ディレクトリなしでも")
check(LG.derived_path(None, "core-1", book) is None and LG.derived_path("", "core-1", book) == "", "保存しない（空）ときはそのまま")

print("[CoRE-1 のフィールド（実行委員会の CAD。ルールブック V27.1.2）]")
fm = F.load(LG.field_path(book, "core-1"))
W, H = fm["size"]
zs, sts = F.zones(fm), F.structures(fm)
check((W, H) == (27.6, 18.4), "全体は 27600 × 18400 mm（CAD。ルールブック本文の 18.3 m より 0.1 m 大きい: ストライダーエリア 1.5 + フェンス 0.2 + 戦闘エリア 15.0 + 0.2 + 1.5）")
battle = next(z for z in zs if z["name"] == "battle area")
lo, hi = bbox(battle["poly"])
check(np.allclose(hi - lo, [24.0, 15.0]), "戦闘エリア（CAD の床）は 24000 × 15000 mm")
check(abs(lo[0] - (W - 24.0) / 2) < 1e-9 and abs(lo[1] + hi[1] - H) < 1e-9, "戦闘エリアは全体の中心にある（左右対称）")
striders = [z for z in zs if z["name"] == "strider area"]
check(len(striders) == 2 and all(abs(area(z["poly"]) - 24.0 * 1.5) < 1e-9 for z in striders), "ストライダーエリアは 24000 × 1500 mm が上下に 1 つずつ")
check(sorted(bbox(z["poly"])[0][1] for z in striders) == [0.0, 16.9] and sorted(bbox(z["poly"])[1][1] for z in striders) == [1.5, H],
      "ストライダーエリアは y 0〜1.5 と 16.9〜18.4（戦闘エリアとの間はフェンス 0.2m）")
red_start = next(z for z in zs if z["name"] == "start zone" and z["team"] == "red")
blue_start = next(z for z in zs if z["name"] == "start zone" and z["team"] == "blue")
check(abs(area(red_start["poly"]) - 3.0 * 4.0) < 1e-9, "スタートゾーンは 3m × 4m（本文。CAD には部品がない）")
lo, hi = bbox(red_start["poly"])
check(abs(lo[0] - 1.8) < 1e-9 and abs(lo[1] - 1.7) < 1e-9, "赤のスタートゾーンは戦闘エリアの左下の角（補給ゾーンと同じ端）")
check(np.allclose(sorted(map(tuple, blue_start["poly"])), sorted((round(W - x, 6), round(H - y, 6)) for x, y in red_start["poly"])),
      "青は赤の点対称（フィールドの中心について）")
rep = [z for z in zs if z["name"] == "manual replenishment area"]
check(len(rep) == 4 and all(abs(area(z["poly"]) - 1.8 * 1.8) < 1e-9 for z in rep), "手動補給ゾーンは 1.8m × 1.8m が赤 2・青 2")
red_rep = sorted((z for z in rep if z["team"] == "red"), key=lambda z: bbox(z["poly"])[0][1])
check(np.allclose([bbox(z["poly"])[0][1] for z in red_rep], [1.7, 3.8]) and np.allclose([bbox(z["poly"])[1][1] for z in red_rep], [3.5, 5.6]),
      "赤の補給ゾーンは y 1.7〜3.5 と 3.8〜5.6（CAD。間は 0.3m。戦闘エリアの端にそろう）")
check(all(bbox(z["poly"])[1][0] <= 1.8 + 1e-9 for z in red_rep) and all(bbox(z["poly"])[0][0] >= W - 1.8 - 1e-9 for z in rep if z["team"] == "blue"),
      "手動補給ゾーンは戦闘エリアの外（左右の端 1.8m）")
for name in ("no-entry zone", "block zone", "spot zone"):
    pair = [z for z in zs if z["name"] == name]
    check(len(pair) == 2 and np.allclose(np.mean(bbox(pair[0]["poly"]), axis=0) + np.mean(bbox(pair[1]["poly"]), axis=0), [W, H], atol=1e-4),
          f"{name} は赤青で点対称に 1 つずつ（斜めに置かれた長方形）")

print("[CoRE-1 の構造物（CAD）]")
names = collections.Counter(s["name"] for s in sts)
check(names["base"] == 2 and names["bunker"] == 2 and names["slope"] == 2 and names["spot wall"] == 2 and names["common RP container shelf"] == 1,
      f"陣地 2・バンカー 2・スロープ 2・スポットの壁 2・中央の置き場 1: {dict(names)}")
for s in sts:
    lo, hi = bbox(s["poly"])
    if lo[0] < -1e-9 or lo[1] < -1e-9 or hi[0] > W + 1e-9 or hi[1] > H + 1e-9:
        check(False, f"{s['name']} がフィールドの外にある: {lo} {hi}")
        break
else:
    check(True, "構造物は全部フィールドの中にある")
base_in = [s for s in sts if s["name"] == "base"]
check(all(abs(bbox(s["poly"])[1][0] - bbox(s["poly"])[0][0] - 0.77) < 0.01 and abs(bbox(s["poly"])[1][1] - bbox(s["poly"])[0][1] - 0.72) < 0.01
          for s in base_in), "陣地の本体は幅 0.77 × 奥行き 0.72 m（CAD。図の 780 mm）")
check(all(abs(s["height"] - 1.085) < 1e-9 and s["blocks"] for s in base_in), "高さ 1.085 m（ダメージパネルまで）で電波を遮る")
check(all(s["height"] < 0.35 and not s["blocks"] for s in sts if s["name"] in ("bunker", "center bunker", "slope", "base frame")),
      "バンカー・スロープ・陣地の枠は高さ 0.35m 未満（Tag のアンテナより低いので電波は遮らない）")
check(all(s["blocks"] and s["height"] >= 0.5 for s in sts if s["name"] in ("spot wall", "common RP container shelf", "RP container shelf")),
      "スポットの壁・置き場は遮る（高さ 0.5m 以上）")
cb = lambda s: np.mean(np.asarray(s["poly"], float), axis=0)  # noqa: E731
check(np.allclose(cb(next(s for s in base_in if s["team"] == "red")) + cb(next(s for s in base_in if s["team"] == "blue")), [W, H], atol=1e-6),
      "赤と青の陣地は点対称")
check(cb(next(s for s in base_in if s["team"] == "red"))[0] < W / 2, "赤の陣地は赤サイド（左）の半分にある")
cs = next(s for s in sts if s["name"] == "common RP container shelf")
check(np.allclose(cb(cs), [W / 2, H / 2], atol=0.02), "中央の置き場はフィールドの中心")
wall = next(s for s in sts if s["name"] == "spot wall" and s["team"] == "red")
d = np.asarray(wall["poly"][1]) - np.asarray(wall["poly"][0])
check(abs(abs(np.degrees(np.arctan2(d[1], d[0]))) - 30) < 0.5 or abs(abs(np.degrees(np.arctan2(d[1], d[0]))) - 150) < 0.5, "スポットの壁は x 軸から 30° 傾いている（CAD）")
nested = ("base frame",)       # 陣地の枠（1.5m の領域）は中の本体を含み、スポットの壁は置き場の上に立つので、重なるものを除く
sep = [s for s in sts if s["name"] not in nested + ("spot wall",)]
check(not any(bool(np.all(bbox(a["poly"])[1] > bbox(b["poly"])[0]) and np.all(bbox(b["poly"])[1] > bbox(a["poly"])[0]))
              for i, a in enumerate(sep) for b in sep[i + 1:] if a["blocks"] and b["blocks"]), "遮る構造物どうしの外接の四角が重ならない")

print("[CoRE-1 の Anchor は全体の外側の四隅・高さ 2.5m]")
anc = {a["id"]: a["pos"] for a in c1["anchors"]}
check(all(abs(anc[i][2] - 2.5) < 1e-9 for i in anc), "Anchor の高さは 2.5m（人の頭より上）")
corner = [anc[i] for i in (0, 1, 2, 3)]
check(all((p[0] < 0 or p[0] > W) and (p[1] < 0 or p[1] > H) for p in corner), "A0〜A3 は全体の外側の四隅")
check(abs(anc[4][0] - W / 2) < 1e-9 and abs(anc[5][0] - W / 2) < 1e-9, "A4・A5 は長辺の中央（6 台構成のとき）")
ref = c1["reference"]
check(abs(ref["pos"][1] - H / 2) < 1e-9 and ref["pos"][0] < 0, "基準点は赤サイドの端の中央（フィールドの外）")

print("[電波を遮るもの（Occluder）]")
occ = F.Occluder.from_field(fm)
check(not occ.blocked((2.5, 9.0, 0.5), (-0.3, -0.3, 2.5)), "何もない所から Anchor への見通しは通る")
check(occ.blocked((3.0, 14.38, 0.35), (7.0, 14.38, 0.35)), "陣地の本体（高さ 1.085m）をまたぐ低い見通しは遮られる")
check(not occ.blocked((3.0, 14.38, 1.2), (7.0, 14.38, 1.2)), "陣地の本体より高い見通しは通る")
bk = next(s for s in sts if s["name"] == "bunker" and s["team"] == "red")
check(not bk["blocks"] and not occ.blocked((1.9, 14.4, 0.35), (4.2, 14.4, 0.35)), "バンカー（高さ 0.29m）の上を通る見通しは遮られない")
check(F.in_structure(fm, 4.92, 14.38) and not F.in_structure(fm, 8.0, 9.0), "陣地の中心はロボットが入れない場所、何もない所は入れる")

print("[CoRE-2 は今までどおり]")
fm2 = F.load(LG.field_path(book, "core-2"))
check(fm2["size"] == [12.0, 8.0] and fm2 == F.load(), "core-2 の形は config/field.yaml（12 × 8 m）")
check(not any(z["team"] == "neutral" for z in F.zones(fm2)), "core-2 には中立のゾーンはない（描画は今までと同じ）")
api = F.to_api(fm)
check(all(z.get("team") in ("red", "blue", "neutral") for z in api["zones"]) and api["size"] == [27.6, 18.4], "ダッシュボード用の形（JSON）にも出る")

print("\n" + ("OK" if not bad else f"NG: {bad} 件失敗"))
sys.exit(1 if bad else 0)
