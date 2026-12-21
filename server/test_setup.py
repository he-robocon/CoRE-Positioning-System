#!/usr/bin/env python3
"""設定ページ（Anchor の台数・ID・座標、測位の設定、フィールドの大きさ）のバックエンドの試験（実機なし。形は docs/SETUP_API.md）
  python3 server/test_setup.py simulator/out/raw.log

  1. Anchor の組を変える: 6 台 → 4 台 → 6 台。ダッシュボードの Anchor・ペアが追従する
  2. 保存して起動し直しても同じ組・リーグごとに別のファイル・設定ファイルの値に戻せる・壊れた保存ファイルでも起動する
  3. おかしな指定（台数・id・近すぎる・NaN・z）は断って、何も変えない
  4. 4 台にしたあと、元の 6 台ぶんの電波を含むログを流しても落ちず、Tag を追跡し続けて精度も保てる
  5. 測位の設定: 範囲・型の検査、基準点バイアスが残る、出力のなめらかさが変わる、設定ファイルの値に戻せる
  6. フィールドの大きさの保存・戻す
  7. 配信の degraded 判定（min_anchors が Anchor の台数より多いとき）
  8. HTTP: /setup が /calibration と同じページ、POST /api/calib/* と GET /api/calib の setup の形
"""
import copy
import json
import math
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import numpy as np
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "simulator"))
import calibration as C  # noqa: E402
import live_server as L  # noqa: E402
import publish as PUB  # noqa: E402
import run_sim as R  # noqa: E402
from uwbsim.server import Server  # noqa: E402

P = L.P
fails = 0


def check(c, msg):
    global fails
    print(("  ok   " if c else "  FAIL ") + msg)
    fails += 0 if c else 1


def raises(exc, f, *a, **k):
    try:
        f(*a, **k)
    except exc:
        return True
    except Exception:
        return False
    return False


log_path = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "simulator", "out", "raw.log"))
cfg = yaml.safe_load(open(os.path.join(ROOT, "simulator", "config", "server.yaml"), encoding="utf-8"))
log = P.read_log(log_path)
T0 = log[0][0]
END = log[-1][0] - T0 + 0.001


def feed(live, t_from, t_to):
    """ログの [t_from, t_to) 秒を流す（時刻はログに合わせる。0.2 秒ごとに 1 回だけ記録する）"""
    last_k = -1
    for t, b in log:
        tt = t - T0
        if tt < t_from or tt >= t_to:
            continue
        live.now = (lambda x=tt: x)
        live.feed(b)
        k = int(tt * 5)
        if k != last_k:
            live.sample()
            last_k = k
    live.now = (lambda x=t_to: x)


def anchors_of(live):
    return [(a["id"], [round(float(v), 4) for v in a["pos"]]) for a in live.cfg["anchors"]]


def four(live):
    """設定の Anchor のうち id 0〜3（四隅）だけ"""
    return [dict(id=a["id"], pos=list(a["pos"])) for a in live.cfg_anchors0 if a["id"] < 4]


tmp = tempfile.mkdtemp()
calib_path = os.path.join(tmp, "calibration.json")
live = L.Live(cfg, None, "TEST", calib_file=calib_path)
live.note = lambda text: None            # イベントを端末に出さない（表が読めなくなる）

print("[Anchor の組を変える: 6 台 → 4 台 → 6 台]")
feed(live, 0, 25)
st = live.snapshot()
check(len(st["anchors"]) == 6 and len(st["pairs"]) == 15, f"はじめは 6 台・15 ペア: {len(st['anchors'])} 台、{len(st['pairs'])} ペア")
setup = live.calib_state()["setup"]
check(not setup["anchors_overridden"] and [a["id"] for a in setup["anchors"]] == [0, 1, 2, 3, 4, 5], "設定ファイルの組のままなら overridden でない")
bias_before = len(live.srv.bias)
check(bias_before > 0, f"基準点バイアスが学習されている（{bias_before} ペア）")
out = live.calib_set_anchors(four(live))
check([a["id"] for a in out] == [0, 1, 2, 3], "4 台にする（返り値は新しい組）")
check(len(live.srv.bias) == 0, "Anchor を変えると基準点バイアスは捨てる（座標が変わるので学習し直し）")
feed(live, 25, 55)
st = live.snapshot()
check([a["id"] for a in st["anchors"]] == [0, 1, 2, 3], f"ダッシュボードの Anchor が 4 台になる: {[a['id'] for a in st['anchors']]}")
check(len(st["pairs"]) == 6 and all(p["i"] < 4 and p["j"] < 4 for p in st["pairs"]),
      f"ペアは 4 台どうしの 6 組だけ（電波の届く 4・5 番のペアは出さない）: {[(p['i'], p['j']) for p in st['pairs']]}")
cs = live.calib_state()
check(len(cs["anchors"]) == 4 and cs["setup"]["anchors_overridden"] and len(cs["setup"]["anchors"]) == 4
      and len(cs["setup"]["anchors_config"]) == 6, "setup に 4 台（設定ファイルは 6 台）と overridden が出る")
check(all(r["i"] < 4 and r["j"] < 4 for r in cs["pairs"]) and cs["autocal"]["twr_pairs"] <= 6, "校正の DS-TWR のペアも 4 台どうしだけ")
dbg = live.debug_state()
check(all(l["i"] < 4 and l["j"] < 4 for l in dbg["links"]) and len(dbg["links"]) == 6, "デバッグ画面のリンクも 4 台どうしだけ")
rs = live.robots_state()["system"]
check(rs["anchors_total"] == 4 and rs["anchors_fresh"] == 4, f"配信の system も 4 台: total {rs['anchors_total']}、fresh {rs['anchors_fresh']}")
trk = [t for t in st["tags"] if t["status"] == "TRACKING"]
check(len(trk) == 10, f"4 台にしても Tag 10 台を追跡している: {len(trk)}")
out = live.calib_set_anchors([dict(id=a["id"], pos=list(a["pos"])) for a in live.cfg_anchors0])
check([a["id"] for a in out] == [0, 1, 2, 3, 4, 5] and len(live.snapshot()["anchors"]) == 6, "設定ファイルと同じ 6 台に戻せる（追加）")
check(not live.calib_state()["setup"]["anchors_overridden"] and live.store.anchor_set is None, "設定ファイルと同じ組なら、組の上書きは残らない")

print("[保存・リーグごとのファイル・設定ファイルの値に戻す]")
five = [dict(id=a["id"], pos=list(a["pos"])) for a in live.cfg_anchors0 if a["id"] != 4]
five.append(dict(id=7, pos=[3.0, 4.0, 2.0]))                       # 設定にない id（新しい Anchor）を足す: 0,1,2,3,5,7
live.calib_set_anchors(five)
want = anchors_of(live)
check([i for i, _ in want] == [0, 1, 2, 3, 5, 7] and live.store.anchor_set == [0, 1, 2, 3, 5, 7], "id を飛ばす・設定にない id を足せる")
saved = json.load(open(calib_path, encoding="utf-8"))
check(saved["anchor_set"] == [0, 1, 2, 3, 5, 7] and saved["anchors"]["7"] == [3.0, 4.0, 2.0] and "solver" in saved and "field" in saved,
      "calibration.json に anchor_set と、足した Anchor の座標が入る")
live2 = L.Live(cfg, None, "TEST", calib_file=calib_path)
live2.note = lambda text: None
check(anchors_of(live2) == want and len(live2.snapshot()["anchors"]) == 6, "起動し直しても同じ組・座標（Live を作り直して読む）")
live2.switch_league("core-1")
check(live2.store.path.endswith("calibration.core-1.json") and [a["id"] for a in live2.cfg["anchors"]] == [0, 1, 2, 3, 4, 5],
      "CoRE-1 は別のファイルで、設定ファイルの組（この時点では上書きなし）")
live2.calib_set_anchors(four(live2))
check(os.path.exists(os.path.join(tmp, "calibration.core-1.json")) and len(live2.cfg["anchors"]) == 4, "CoRE-1 で 4 台にすると、CoRE-1 のファイルに保存される")
live2.switch_league("core-2")
check(anchors_of(live2) == want, "CoRE-2 に戻ると、CoRE-2 の組（6 台。id 7 を含む）のまま。リーグの上書きは混ざらない")
live2.calib_revert_positions()
check([a["id"] for a in live2.cfg["anchors"]] == [0, 1, 2, 3, 4, 5] and live2.store.anchor_set is None
      and not live2.calib_state()["setup"]["anchors_overridden"], "「設定ファイルの値に戻す」で台数・ID・座標が戻る")
live3 = L.Live(cfg, None, "TEST", calib_file=calib_path)
live3.note = lambda text: None
check([a["id"] for a in live3.cfg["anchors"]] == [0, 1, 2, 3, 4, 5], "戻したあとに起動し直しても、設定ファイルの組")

# 壊れた保存ファイル・知らない項目でも起動する
bad_path = os.path.join(tmp, "bad.json")
json.dump(dict(version=1, anchor_set=[0, 1], anchors={"0": [0, 0, 2], "1": [5, 0, 2]},                 # 2 台だけ（3 台に満たない）
               solver={"output_lag_s": 9.0, "nope": 1, "gate_chi2": 12.0}, field=[0, -1]), open(bad_path, "w"))
live4 = L.Live(cfg, None, "TEST", calib_file=bad_path)
live4.note = lambda text: None
check(len(live4.cfg["anchors"]) == 6, "台数が足りない組は使わず、設定ファイルの組")
check(live4.cfg["solver"]["gate_chi2"] == 12.0 and live4.cfg["solver"]["output_lag_s"] == 0.3 and "nope" not in live4.store.solver,
      "おかしな・知らない測位の設定だけ捨てて、ほかは使う")
check(live4.field == live4.field0, "おかしな図の大きさは使わない")
open(os.path.join(tmp, "broken.json"), "w").write("{not json")
live5 = L.Live(cfg, None, "TEST", calib_file=os.path.join(tmp, "broken.json"))
check(len(live5.cfg["anchors"]) == 6 and live5.store.note, "壊れたファイルでも起動する（理由は note）")

print("[おかしな指定は断る]")
good = four(live)
before = (anchors_of(live), copy.deepcopy(live.store.anchors), live.store.anchor_set)


def variant(f):
    v = copy.deepcopy(good)
    f(v)
    return v


too_many = [dict(id=i, pos=[float(i), 0.0, 2.0]) for i in range(13)]
cases = {
    "2 台": good[:2],
    "13 台": too_many,
    "id が重複": variant(lambda v: v[1].update(id=0)),
    "id 12": variant(lambda v: v[1].update(id=12)),
    "id -1": variant(lambda v: v[1].update(id=-1)),
    "id が小数": variant(lambda v: v[1].update(id=1.5)),
    "id が bool": variant(lambda v: v[1].update(id=True)),
    "近すぎる（3cm）": variant(lambda v: v[1].update(pos=[v[0]["pos"][0] + 0.03, v[0]["pos"][1], v[0]["pos"][2]])),
    "x が NaN": variant(lambda v: v[0].update(pos=[float("nan"), 0.0, 2.0])),
    "z が NaN": variant(lambda v: v[0].update(pos=[0.0, 0.0, float("nan")])),
    "z が負": variant(lambda v: v[0].update(pos=[0.0, 0.0, -0.1])),
    "z が 11m": variant(lambda v: v[0].update(pos=[0.0, 0.0, 11.0])),
    "座標が文字": variant(lambda v: v[0].update(pos=["a", 0.0, 2.0])),
    "座標が 2 つ": variant(lambda v: v[0].update(pos=[0.0, 0.0])),
    "座標が範囲外": variant(lambda v: v[0].update(pos=[5000.0, 0.0, 2.0])),
    "配列でない": {"id": 0},
    "空": [],
    "要素が dict でない": [1, 2, 3],
}
for name, v in cases.items():
    ok = raises(ValueError, live.calib_set_anchors, v)
    check(ok, f"{name} は断る")
check((anchors_of(live), live.store.anchors, live.store.anchor_set) == before, "断ったあとは何も変わっていない（組・保存した座標）")
check(raises(ValueError, C.clean_anchor_set, None) and C.clean_anchor_set(good)[0]["id"] == 0, "検査関数: None は断る、正しい組は通る")
min3 = [dict(id=0, pos=[0.0, 0.0, 2.0]), dict(id=1, pos=[5.0, 0.0, 2.0]), dict(id=11, pos=[0.0, 5.0, 2.0])]
check(len(C.clean_anchor_set(min3)) == 3, "3 台・id 11 は通る（下限・上限）")
check(len(C.clean_anchor_set([dict(id=i, pos=[float(i), 0.0, 2.0]) for i in range(12)])) == 12, "12 台は通る（上限）")

print("[4 台にしたあと、元の 6 台ぶんの電波を含むログを流す]")
live6 = L.Live(cfg, None, "TEST", calib_file=os.path.join(tmp, "six.json"))
live6.note = lambda text: None
feed(live6, 0, 20)
live6.calib_set_anchors(four(live6))
feed(live6, 20, END)                      # A4・A5 の電波も入っているログ。設定にない Anchor は無視される
st = live6.snapshot()
check(all(t["status"] == "TRACKING" for t in st["tags"]) and len(st["tags"]) == 10, f"Tag 10 台とも追跡している: {[t['status'] for t in st['tags']]}")
check(all(a["rate"] > 18 for a in st["anchors"]) and len(st["anchors"]) == 4, f"Anchor 4 台とも約 20Hz: {[a['rate'] for a in st['anchors']]}")
z = np.load(os.path.join(os.path.dirname(log_path), "truth.npz"))
truth = {k: dict(t=z[f"tag{k}_t"], local=z[f"tag{k}_local"], xy=z[f"tag{k}_xy"]) for k in range(1, 11)}
srv4 = Server(live6.cfg)
for t, b in log:
    srv4.feed(t - T0, b)
_, ov, _ = R.evaluate(srv4, truth, 60.0)
check(ov["rms"] < 0.12 and ov["avail"] > 0.95, f"Anchor 4 台の精度: RMS {ov['rms'] * 100:.1f} cm、95% {ov['p95'] * 100:.1f} cm、出力率 {ov['avail'] * 100:.1f} %（RMS < 12cm）")

print("[測位の設定]")
live7 = L.Live(cfg, None, "TEST", calib_file=os.path.join(tmp, "solver.json"))
live7.note = lambda text: None
rows = live7.calib_state()["setup"]["solver"]
keys = ["output_hz", "output_lag_s", "meas_sigma_m", "nlos_sigma_scale", "nlos_db_threshold", "gate_chi2", "accel_sigma",
        "max_speed_mps", "bound_margin_m", "link_correction", "reference_correction"]
check([r["key"] for r in rows] == keys, f"項目と並び: {[r['key'] for r in rows]}")
check(all({"key", "group", "label", "unit", "kind", "value", "default", "min", "max", "step", "changed", "help"} <= set(r) for r in rows), "各項目に必要なキーがある")
by = {r["key"]: r for r in rows}
check(by["output_lag_s"]["value"] == 0.3 == by["output_lag_s"]["default"] and by["output_hz"]["value"] == 20 and isinstance(by["output_hz"]["value"], int)
      and by["link_correction"]["value"] is True and not any(r["changed"] for r in rows), "既定は設定ファイルの値（output_hz は int）。changed なし")
check({r["group"] for r in rows} <= {g["id"] for g in live7.calib_state()["setup"]["solver_groups"]}, "項目の group が solver_groups にある")
bad_values = [{"output_lag_s": 2.0}, {"output_lag_s": -0.1}, {"foo": 1}, {"output_hz": 2.5}, {"output_hz": 0}, {"output_hz": 51},
              {"link_correction": 1}, {"gate_chi2": "9"}, {"gate_chi2": True}, {"gate_chi2": float("nan")}, {"gate_chi2": float("inf")},
              {"output_lag_s": 0.2, "foo": 1}, [], None, "x", {}]
for v in bad_values:
    check(raises(ValueError, live7.calib_set_solver, v), f"断る: {v}")
check(live7.cfg["solver"]["output_lag_s"] == 0.3 and live7.store.solver == {}, "断ったあとは何も変わっていない（一部だけ正しい指定も、全部断る）")

feed(live7, 0, 30)
bias0 = {k: tuple(v) for k, v in live7.srv.bias.items()}
check(len(bias0) > 0, f"基準点バイアスが学習されている（{len(bias0)} ペア）")
srv_before = live7.srv
rows = live7.calib_set_solver({"output_lag_s": 0.0, "gate_chi2": 12.5, "output_hz": 10})
check(live7.srv is not srv_before and live7.srv.s["output_lag_s"] == 0.0 and live7.srv.s["gate_chi2"] == 12.5, "測位をやり直して、新しい設定が使われる")
bias1 = {k: tuple(v) for k, v in live7.srv.bias.items()}
check(bias1 == bias0, "学習した基準点バイアスは残る（値も標本数も同じ）")
by = {r["key"]: r for r in rows}
check(by["output_lag_s"]["value"] == 0.0 and by["output_lag_s"]["changed"] and by["gate_chi2"]["changed"] and by["output_hz"]["value"] == 10
      and not by["meas_sigma_m"]["changed"], "返り値は setup.solver と同じ形で、changed が付く")
check(live7.robots_state()["system"]["output_lag_s"] == 0.0, "配信の output_lag_s にも反映される")
saved = json.load(open(os.path.join(tmp, "solver.json"), encoding="utf-8"))
check(saved["solver"] == {"output_lag_s": 0.0, "gate_chi2": 12.5, "output_hz": 10}, f"保存される（設定ファイルと同じ値は入れない）: {saved['solver']}")
live7b = L.Live(cfg, None, "TEST", calib_file=os.path.join(tmp, "solver.json"))
live7b.note = lambda text: None
check(live7b.cfg["solver"]["output_lag_s"] == 0.0 and live7b.cfg["solver"]["output_hz"] == 10, "起動し直しても同じ設定")
live7.calib_set_solver({"gate_chi2": 9.0})
check("gate_chi2" not in live7.store.solver, "設定ファイルの値と同じにした項目は、上書きから外れる")
live7.calib_set_solver({"link_correction": False})
check(len(live7.srv.bias) == 0, "リンク補正を変えると、学習した値は使えないので消える（load_bias が断る）")
live7.calib_revert_solver(["link_correction"])
check(live7.cfg["solver"]["link_correction"] is True and "link_correction" in {k for k in live7.cfg["solver"]}, "一部だけ戻せる")
live7.calib_revert_solver()
check(live7.store.solver == {} and live7.cfg["solver"]["output_lag_s"] == 0.3 and live7.cfg["solver"]["output_hz"] == 20
      and not any(r["changed"] for r in live7.calib_state()["setup"]["solver"]), "全部戻すと設定ファイルの値になり、changed がなくなる")
check(raises(ValueError, live7.calib_revert_solver, ["foo"]) and raises(ValueError, live7.calib_revert_solver, "output_lag_s"),
      "戻すときの知らないキー・形違いは断る")


def jitter(c):
    """先頭 30 秒を直接処理した出力の、加速度（2 階差分）の RMS [m/s²]。なめらかなほど小さい"""
    srv = Server(c)
    for t, b in log:
        if t - T0 > 30:
            break
        srv.feed(t - T0, b)
    acc = []
    for o in srv.outputs.values():
        a = np.array(o)
        a = a[a[:, 0] > a[0, 0] + 5.0]
        dt = 1.0 / c["solver"]["output_hz"]
        acc.append(np.diff(a[:, 1:3], n=2, axis=0).ravel() / dt ** 2)
    return float(np.sqrt(np.mean(np.concatenate(acc) ** 2)))


live7.calib_set_solver({"output_lag_s": 0.0})
j0 = jitter(live7.cfg)
live7.calib_revert_solver(["output_lag_s"])
j3 = jitter(live7.cfg)
check(j0 > 1.3 * j3, f"output_lag_s を 0 → 0.3 にすると出力がなめらかになる（加速度の RMS {j0:.1f} → {j3:.1f} m/s²）")

print("[フィールドの大きさ]")
live8 = L.Live(cfg, None, "TEST", calib_file=os.path.join(tmp, "field.json"))
live8.note = lambda text: None
f0 = list(live8.field)
check(live8.calib_state()["setup"]["field"] == f0 == live8.calib_state()["setup"]["field_config"] and not live8.calib_state()["setup"]["field_overridden"],
      f"はじめは設定ファイルの大きさ: {f0}")
check(live8.calib_set_field(10, 6.5) == [10.0, 6.5] and live8.snapshot()["field"] == [10.0, 6.5], "変えられる（ダッシュボードの図にも出る）")
check(live8.calib_state()["setup"]["field_overridden"] and json.load(open(os.path.join(tmp, "field.json")))["field"] == [10.0, 6.5], "保存される")
live8b = L.Live(cfg, None, "TEST", calib_file=os.path.join(tmp, "field.json"))
live8b.note = lambda text: None
check(live8b.field == [10.0, 6.5] and live8b.field0 == f0, "起動し直しても同じ大きさ（設定ファイルの大きさも覚えている）")
check(all(raises(ValueError, live8.calib_set_field, w, h) for w, h in [(0, 5), (5, 101), (float("nan"), 5), ("a", 5), (None, 5), (5, -1)]),
      "おかしな大きさは断る")
check(live8.field == [10.0, 6.5], "断ったあとは何も変わっていない")
check(live8.calib_revert_field() == f0 and live8.store.field is None and not live8.calib_state()["setup"]["field_overridden"], "設定ファイルの大きさに戻せる")
live8.calib_set_field(*f0)
check(live8.store.field is None, "設定ファイルと同じ大きさなら、上書きは残らない")

print("[配信の degraded 判定]")
row = dict(status="TRACKING", age=0.05, sigma=0.02, rate=20.0)
check(PUB.quality(row, dict(anchors_fresh=4, anchors_total=4), dict(min_anchors=5)) == "ok",
      "min_anchors が Anchor の台数（4）より多くても、4 台とも届いていれば ok")
check(PUB.quality(row, dict(anchors_fresh=3, anchors_total=4), dict(min_anchors=5)) == "degraded", "1 台欠けたら degraded")
check(PUB.quality(row, dict(anchors_fresh=2, anchors_total=6), dict(min_anchors=3)) == "degraded", "台数が多いときは今までどおり min_anchors で判定")
check(PUB.quality(row, dict(anchors_fresh=3), dict(min_anchors=3)) == "ok", "anchors_total がなくても動く（互換）")

print("[HTTP]")
live9 = L.Live(cfg, None, "TEST", calib_file=os.path.join(tmp, "http.json"))
live9.note = lambda text: None
feed(live9, 0, 20)
httpd = ThreadingHTTPServer(("127.0.0.1", 0), L.make_handler(live9))
httpd.daemon_threads = True
threading.Thread(target=httpd.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{httpd.server_address[1]}"


def req(path, body=None, ctype="application/json"):
    data = None if body is None else json.dumps(body).encode()
    rq = urllib.request.Request(base + path, data=data, method="POST" if data is not None else "GET")
    if data is not None and ctype:
        rq.add_header("Content-Type", ctype)
    try:
        with urllib.request.urlopen(rq, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


c1, b1 = req("/setup")
c2, b2 = req("/calibration")
c3, b3 = req("/setup/")
check(c1 == 200 and c3 == 200 and b1 == b2 == b3 and len(b1) > 1000, "/setup と /setup/ は /calibration と同じページ")
code, body = req("/api/calib")
su = json.loads(body)["setup"] if code == 200 else {}
check(code == 200 and {"anchors", "anchors_config", "anchors_overridden", "anchor_limits", "field", "field_config", "field_overridden",
                       "solver", "solver_groups"} <= set(su), f"GET /api/calib の setup のキー: {sorted(su)}")
check(su["anchor_limits"] == dict(min=3, max=12, min_gap_m=0.05, id_max=11, z_max=10.0), f"anchor_limits: {su['anchor_limits']}")
check(all(len(a["pos"]) == 3 and isinstance(a["id"], int) for a in su["anchors"]), "anchors は {id, pos: [x, y, z]}")
code, body = req("/api/calib/set_anchors", {"anchors": four(live9)})
r = json.loads(body)
check(code == 200 and r["ok"] and [a["id"] for a in r["anchors"]] == [0, 1, 2, 3], "POST set_anchors → 200、返り値は新しい組")
code, body = req("/api/state")
check(code == 200 and len(json.loads(body)["anchors"]) == 4, "GET /api/state の Anchor が 4 台")
code, body = req("/api/calib/set_anchors", {"anchors": four(live9)[:2]})
r = json.loads(body)
check(code == 400 and r["ok"] is False and "台" in r["error"], f"POST set_anchors の誤りは 400 と日本語の理由: {r.get('error')}")
code, body = req("/api/calib/set_anchors", {"anchors": four(live9)}, ctype="text/plain")
check(code == 400, "Content-Type が application/json でない POST は断る")
code, body = req("/api/calib/set_solver", {"values": {"output_lag_s": 0.1}})
r = json.loads(body)
check(code == 200 and r["ok"] and {x["key"]: x for x in r["solver"]}["output_lag_s"]["value"] == 0.1, "POST set_solver")
code, body = req("/api/calib/set_solver", {"values": {"output_lag_s": 5}})
check(code == 400 and "output_lag_s" not in json.loads(body).get("solver", {}), "POST set_solver の範囲外は 400")
code, body = req("/api/calib/revert_solver", {})
check(code == 200 and not any(x["changed"] for x in json.loads(body)["solver"]), "POST revert_solver")
code, body = req("/api/calib/field", {"w": 9, "h": 5})
check(code == 200 and json.loads(body)["field"] == [9.0, 5.0], "POST field")
code, body = req("/api/calib/field", {"w": 0, "h": 5})
check(code == 400, "POST field の範囲外は 400")
code, body = req("/api/calib/revert_field", {})
check(code == 200 and json.loads(body)["field"] == f0, "POST revert_field")
code, body = req("/api/calib/revert_positions", {})
check(code == 200 and len(live9.cfg["anchors"]) == 6, "POST revert_positions で 6 台に戻る")
code, _ = req("/api/field", {"w": 8, "h": 6})
check(code == 200 and live9.field == [8.0, 6.0], "今までの POST /api/field（表示だけ）も動く")
httpd.shutdown()

print(f"\n{'OK: 0 件失敗' if not fails else f'NG: {fails} 件失敗'}")
sys.exit(1 if fails else 0)
