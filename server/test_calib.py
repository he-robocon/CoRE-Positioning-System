#!/usr/bin/env python3
"""校正ページ（管理者画面）のテスト（実機なし。シミュレーションで試験日を再現して流し込む）
  python3 test_calib.py

  1. 静止点の集計（StaticCheck）が、決まった入力で期待どおりの値を出すこと
  2. Anchor 間の DS-TWR からアンテナ遅延を当てられること（シミュレーションの真値と比べる）
  3. 校正した座標を使い始める・戻す・保存して起動し直しても残ること、アンテナ遅延の設定値の保存
  4. ライブで静止点の測定ができること（置く → 測る → 結果・ログの区切り）
  5. デバッグ画面の状態が JSON にできること
  6. HTTP: ページ・API が応える、application/json 以外の POST は断る
"""
import copy
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "fieldtest"))
import calibration as C  # noqa: E402
import ftcommon as F  # noqa: E402
import live_server as L  # noqa: E402
import simulate_session as S  # noqa: E402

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


# ---------------------------------------------------------------------------
print("[静止点の集計]")
rng = np.random.default_rng(1)
est = np.array([2.0, 1.0]) + [0.03, -0.04] + rng.normal(0, 0.01, (200, 2))     # 真値から (3, -4)cm ずれて、1cm ばらつく
st = C.point_stats(est, 2.0, 1.0)
check(abs(st["bias"] - 0.05) < 0.003 and abs(st["mean_dx"] - 0.03) < 0.003 and abs(st["mean_dy"] + 0.04) < 0.003,
      f"偏り 5cm（dx +3, dy -4）: {st['bias'] * 1000:.1f} mm")
check(abs(st["std"] - 0.0141) < 0.002 and abs(st["rms"] - np.hypot(0.05, 0.0141)) < 0.003,
      f"ばらつき 1.4cm、RMS = √(偏り² + ばらつき²): std {st['std'] * 1000:.1f}, RMS {st['rms'] * 1000:.1f} mm")
check(st["p95"] <= st["max"] and st["n"] == 200, "p95 は最大以下、個数 200")
check(C.point_stats([], 0, 0) is None, "データなしは None")

sc = C.StaticCheck()
sc.start(10.0, 1, "p1", 2.0, 1.0, duration_s=10, settle_s=3, meta=dict(ref_corr=True))
outs = [(t, 2.03, 0.96, t) for t in np.arange(10.0, 24.0, 0.2)]          # 5Hz。10〜13 秒（settle）は捨てる
r = None
for k in range(0, len(outs), 5):
    r = sc.feed(1, outs[k:k + 5], outs[min(k + 4, len(outs) - 1)][3]) or r
check(r is not None and r["ok"] and r["label"] == "P1", f"時間が来たら結果が出る（ラベルは大文字）: {r and r['label']}")
check(r["n"] == 50 and abs(r["bias"] - 0.05) < 1e-6, f"settle の 3 秒を捨てて 10 秒分 = 50 個（{r['n']}）、偏り 5cm")
check(sc.active is None and sc.status(30.0)["overall"]["points"] == 1, "測定が終わると active が空になり、全体の集計に入る")
sc.start(0.0, 2, "P2", 0, 0)
check(sc.feed(1, [(0, 1.0, 1.0, 5.0)], 5.0) is None and sc.active["est"] == [], "別の Tag の出力は使わない")
r = sc.tick(100.0)
check(r is not None and not r["ok"] and "回しか" in r["reason"], "出力が来なければ失敗として記録する")
check(raises(ValueError, sc.start, 0, 1, "P", 0, 0, duration_s=0.1) and raises(ValueError, sc.start, 0, 1, "P", float("nan"), 0),
      "おかしな時間・座標は受け付けない")
ov = C.overall([dict(ok=True, label="P1", n=10, rms=0.02, bias=0.01, p95=0.03),
                dict(ok=True, label="P1", n=30, rms=0.04, bias=0.03, p95=0.06),
                dict(ok=True, label="P2", n=30, rms=0.02, bias=0.01, p95=0.03), dict(ok=False, label="P3")])
check(ov["points"] == 2 and ov["n"] == 60 and abs(ov["rms"] - np.sqrt((0.04 ** 2 + 0.02 ** 2) / 2)) < 1e-9,
      "同じラベルは最後の結果だけ数え、失敗した点は入れない")

# ---------------------------------------------------------------------------
print("[試験日のシミュレーション（RPi 1台・Anchor 4台）]")
pts = F.load_yaml(os.path.join(HERE, "..", "fieldtest", "points.example.yaml"))
pts["points"] = pts["points"][:3]
cfg = F.load_yaml(F.DEFAULT_CFG)
cfg["anchors"] = cfg["anchors"][:4]
log, markers, truth, cfg = S.build(pts, cfg, 4, seed=3)
t0 = log[0][0]
print(f"  ログ {len(log)} 件、{log[-1][0] - t0:.0f} 秒、マーカー {len(markers)} 個")


def feed_all(live, upto=None, on_time=None):
    """ログを時刻どおりに流し込む。on_time(t) を 1 報告ごとに呼ぶ（t はログの先頭からの秒）"""
    last_k = -1
    for t, b in log:
        tt = t - t0
        if upto is not None and tt > upto:
            break
        live.now = (lambda x=tt: x)
        if on_time:
            on_time(tt)
        live.feed(b)
        k = int(tt * 5)
        if k != last_k:
            live.sample()
            last_k = k


tmp = tempfile.mkdtemp()
calib_path = os.path.join(tmp, "calibration.json")
live = L.Live(cfg, None, "TEST", calib_file=calib_path)

print("[ライブで静止点を測る]")
mk = [(t, lab) for t, lab in markers if lab != "MOVE"][1:]          # REF は飛ばして P1〜P3
started = {}


def drive(tt):
    for t, lab in mk:
        if lab not in started and tt >= t:
            p = next(p for p in pts["points"] if p["label"] == lab)
            started[lab] = live.static_start(1, lab, p["x"], p["y"], duration_s=10.0, settle_s=3.0)


feed_all(live, on_time=drive)
sstat = live.calib_state()["static"]
res = sstat["results"]
check(len(res) == 3 and sstat["active"] is None, f"3 点の結果が出て、測定中のものは無い（{[r['label'] for r in res]}）")
check(all(r["ok"] and r["n"] >= 30 for r in res), f"各点 30 個以上の出力: {[r['n'] for r in res]}")
check(all(r["rms"] < 0.30 for r in res), f"RMS が現実的な範囲（< 30cm）: {[round(r['rms'] * 1000) for r in res]} mm")
check(all(r["meta"]["link_corr"] and r["scatter"] for r in res), "測定時の設定（link_corr など）と散らばりの図の点が入る")
check(sstat["overall"]["points"] == 3, "全体の集計")
labs = [l for _, l in live.markers]
check(labs.count("MOVE") >= 3 and {"P1", "P2", "P3"} <= set(labs), f"測定の開始・終了でログの区切りが入る: {labs}")
check(raises(ValueError, live.static_start, 99, "X", 0, 0), "設定にない Tag では測れない")
live.static_clear()
check(live.calib_state()["static"]["results"] == [], "結果を消せる")

print("[アンテナ遅延（Anchor 間の DS-TWR）]")
cs = live.calib_state()
ant = cs["antenna"]
check(ant["ok"] and len(cs["pairs"]) == 6, f"4 台 6 ペアで解ける（{ant.get('reason')}）")
errs = [a["delta_mm"] - truth["anchors"][a["id"]]["delta_mm"] for a in ant["anchors"]]
check(max(abs(e) for e in errs) < 15, f"δ の推定誤差 < 15mm: {[round(e, 1) for e in errs]}")
check(ant["residual_rms_mm"] < 10, f"ペアの残差 RMS < 10mm: {ant['residual_rms_mm']:.1f}")
check(all(a["current"] == C.DEFAULT_ANTENNA_DELAY and a["new"] == a["current"] + a["delta_ticks"] for a in ant["anchors"]),
      "新しい設定値 = 今の設定値 + Δtick（今の値は初期値 16385）")
live.set_antenna_current({"0": 16400, "1": 16390})
a0 = live.calib_state()["antenna"]["anchors"]
check(a0[0]["current"] == 16400 and a0[1]["current"] == 16390 and a0[2]["current"] == 16385
      and a0[0]["new"] == 16400 + a0[0]["delta_ticks"], "今の設定値を入れると、新しい値がそれに足した値になる")
check(raises(ValueError, live.set_antenna_current, {"0": 70000}) and raises(ValueError, live.set_antenna_current, {"0": float("nan")})
      and raises(ValueError, live.set_antenna_current, [1]), "おかしな設定値（範囲外・NaN・形が違う）は受け付けない")
pos = cs["positions"]
check(pos["ok"] and all(a["solved"] is not None for a in pos["anchors"]), "座標の解も出る")
check(max(a["move_mm"] for a in pos["anchors"]) < 100, f"測量値が合っていれば座標はあまり動かない: "
      f"{[round(a['move_mm']) for a in pos['anchors']]} mm")
fewer = live.calib_state()
live.calib_reset_samples()
cs2 = live.calib_state()
check(not cs2["antenna"]["ok"] and cs2["pairs"] == [] and len(fewer["pairs"]) == 6, "測定値を捨てると、数え直しになる（解は出ない）")
check(live.srv.twr.link_distance(0, 1) is not None, "測位に使う直近の DS-TWR は残る（リンクの補正は止まらない）")

print("[校正した座標を使い始める・戻す]")
# 同じログをもう一度流しても、時刻が戻るので重複として捨てられる。新しいサーバ（同じ calibration.json）に流す
live = L.Live(cfg, None, "TEST", calib_file=calib_path)
check(live.store.antenna_current == {0: 16400, 1: 16390}, "起動し直すと、今のアンテナ遅延の設定値を読み込む")
feed_all(live)
check(live.calib_state()["antenna"]["ok"], "もう一度集めると解ける")
old = {a["id"]: list(a["pos"]) for a in live.cfg["anchors"]}
live.srv.bias[(0, 1)] = [0.1, 99]
applied = live.calib_apply_positions()
now_pos = {a["id"]: list(a["pos"]) for a in live.cfg["anchors"]}
check(set(applied) == {"0", "1", "2", "3"} and now_pos != old, "座標が変わる")
check(all(abs(now_pos[i][2] - old[i][2]) < 1e-9 for i in old), "高さ z は動かさない")
check(all(np.allclose(live.srv.anc[i], now_pos[i]) for i in now_pos), "測位の計算も新しい座標で作り直される")
check(live.srv.bias == {} and live.srv.twr.samples == {}, "基準点バイアスと DS-TWR は作り直し（古い座標で学習した値は使わない）")
check(live.snapshot()["anchors"][0]["pos"][:2] == now_pos[0][:2], "ダッシュボードの Anchor 位置も変わる")
saved = json.load(open(calib_path))
check(saved["anchors"] is not None and saved["antenna_current"]["0"] == 16400, "calibration.json に座標と今のアンテナ遅延が保存される")
live2 = L.Live(cfg, None, "TEST", calib_file=calib_path)
pos2 = {a["id"]: list(a["pos"]) for a in live2.cfg["anchors"]}
check(all(np.allclose(pos2[i], now_pos[i]) for i in pos2), "起動し直しても校正した座標を使う")
check(live2.store.antenna_current[0] == 16400 and live2.calib_state()["override"]["active"], "今のアンテナ遅延も残り、上書き中と分かる")
check(all(np.allclose(a["pos"], c["pos"]) for a, c in zip(cfg["anchors"], cfg["anchors"])) and
      cfg["anchors"][0]["pos"] == old[0], "呼び出し元の設定は書き換えない（コピーを使う）")
live.calib_revert_positions()
back = {a["id"]: list(a["pos"]) for a in live.cfg["anchors"]}
check(back == old and not live.calib_state()["override"]["active"], "設定ファイルの座標に戻せる")
live3 = L.Live(cfg, None, "TEST", calib_file=calib_path)
check({a["id"]: list(a["pos"]) for a in live3.cfg["anchors"]} == old, "戻したあとに起動し直すと設定ファイルの座標")
print("[Anchor 座標を手で指定する（GUI）]")
live5 = L.Live(cfg, None, "TEST", calib_file=calib_path)
old5 = {a["id"]: list(a["pos"]) for a in live5.cfg["anchors"]}
live5.srv.bias[(0, 1)] = [0.1, 99]
r5 = L.calib_action(live5, "set_positions", {"values": {"1": [old5[1][0] + 0.25, old5[1][1] - 0.1, old5[1][2]]}})
new5 = {a["id"]: list(a["pos"]) for a in live5.cfg["anchors"]}
check(new5[1] == [round(old5[1][0] + 0.25, 4), round(old5[1][1] - 0.1, 4), old5[1][2]], "指定した Anchor の座標が変わる")
check(all(new5[i] == old5[i] for i in (0, 2, 3)) and set(r5["positions"]) == {"0", "1", "2", "3"}, "指定しなかった Anchor は動かない")
check(np.allclose(live5.srv.anc[1], new5[1]) and live5.srv.bias == {}, "測位は新しい座標で作り直し、基準点バイアスは消える")
check(live5.calib_state()["override"]["active"], "上書き中と分かる")
live6 = L.Live(cfg, None, "TEST", calib_file=calib_path)
check({a["id"]: list(a["pos"]) for a in live6.cfg["anchors"]} == new5, "起動し直しても指定した座標を使う")
live6.calib_revert_positions()
check({a["id"]: list(a["pos"]) for a in live6.cfg["anchors"]} == old5, "「設定ファイルの座標に戻す」で戻せる")
check(raises(ValueError, L.calib_action, live6, "set_positions", {"values": {"9": [0, 0, 1]}}), "知らない Anchor は断る")
check(raises(ValueError, L.calib_action, live6, "set_positions", {"values": {"0": [0, 0]}}), "座標が 3 つでなければ断る")
check(raises(ValueError, L.calib_action, live6, "set_positions", {"values": {"0": [0, "x", 1]}}), "数でない値は断る")
check(raises(ValueError, L.calib_action, live6, "set_positions", {"values": {}}), "空の指定は断る")
check(raises(ValueError, L.calib_action, live6, "set_positions", {"values": {"0": [old5[1][0], old5[1][1], old5[1][2]]}}),
      "ほかの Anchor と同じ場所（距離 5 cm 未満）は断る")

with open(calib_path, "w") as f:
    f.write("{ broken")
live4 = L.Live(cfg, None, "TEST", calib_file=calib_path)
check(live4.store.note and live4.srv.anc, f"壊れた calibration.json でも起動できる: {live4.store.note[:40]}")

print("[基準点補正の切り替え・バイアス]")
live.set_ref_correction(False)
check(live.calib_state()["reference"]["correction"] is False and live.srv.ref_corr is False, "補正を OFF にできる")
live.set_ref_correction(True)
live.srv.bias[(0, 1)] = [0.02, 100]
live.srv.bias[(1, 2)] = [0.01, 3]
rb = {(b["i"], b["j"]): b for b in live.calib_state()["reference"]["bias"]}
check(rb[(0, 1)]["ready"] and not rb[(1, 2)]["ready"], "サンプルが bias_min_samples 未満のペアは ready でない")
live.reset_bias()
check(live.calib_state()["reference"]["bias"] == [], "バイアスを消せる")

print("[デバッグ画面の状態]")
feed_all(live)          # 作り直したサーバに、もう一度流し込む
live.static_start(1, "P9", 1.0, 1.0)
live.static_cancel()
dbg = live.debug_state()
js = json.dumps(dbg)
check(len(js) > 100 and {"counters", "nodes", "anchors", "tags", "links", "config", "events"} <= set(dbg), "必要な項目があり JSON にできる")
check(dbg["counters"]["tdoa"] > 0 and len(dbg["links"]) == 6 and dbg["nodes"], "カウンタ・リンク 6 ペア・ノード")
check(any("中止" in e["text"] for e in dbg["events"]), f"操作のイベントが残る: {[e['text'][:30] for e in dbg['events'][-3:]]}")

# ---------------------------------------------------------------------------
print("[HTTP]")
httpd = ThreadingHTTPServer(("127.0.0.1", 0), L.make_handler(live))
httpd.daemon_threads = True
threading.Thread(target=httpd.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{httpd.server_address[1]}"


def req(path, body=None, ctype="application/json", method=None):
    data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
    rq = urllib.request.Request(base + path, data=data, method=method or ("POST" if data is not None else "GET"))
    if ctype and data is not None:
        rq.add_header("Content-Type", ctype)
    try:
        with urllib.request.urlopen(rq, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


code, body = req("/calibration")
check(code == 200 and "校正".encode() in body, "GET /calibration でページが返る")
import re  # noqa: E402
_page = body.decode()
_nav, _secs = re.findall(r'<button data-tab="(\w+)"', _page), re.findall(r'<section class="tab" id="tab-(\w+)"', _page)
check(_nav == _secs == ["overview", "anchors", "reference", "tags", "field", "settings", "antenna", "autocal", "static", "debug"],
      f"設定ページの左の項目と節が対応している（概要・Anchor・基準点・Tag・フィールドと測位・設定の保存・読み出し・アンテナ遅延・自動校正・精度の確認・デバッグ）: {_nav}")
check("UWB 設定" in _page and "set_anchors" in _page and "set_solver" in _page, "設定ページが Anchor の追加・削除と測位の設定の API を使う")
code, body = req("/api/calib")
check(code == 200 and "pairs" in json.loads(body), "GET /api/calib")
code, body = req("/api/debug")
check(code == 200 and "counters" in json.loads(body), "GET /api/debug")
code, body = req("/api/calib/points", {"points": [{"label": "p1", "x": 1, "y": 2}]})
check(code == 200 and live.store.points == [dict(label="P1", x=1.0, y=2.0)], "POST /api/calib/points（ラベルは大文字になる）")
code, _ = req("/api/calib/points", {"points": [{"label": "p1", "x": 1, "y": 2}]}, ctype="text/plain")
check(code == 400, "Content-Type が application/json でない POST は断る")
code, _ = req("/api/calib/points", {"points": [{"label": "p1", "x": "x", "y": 2}]})
check(code == 400, "おかしな値は 400")
code, _ = req("/api/calib/points", b"{not json")
check(code == 400, "壊れた JSON は 400")
code, _ = req("/api/calib/nothing", {})
check(code == 404, "知らない操作は 404")
code, body = req("/api/calib/static_start", {"tag": 1, "label": "Q1", "x": 1.0, "y": 0.5, "duration": 5})
check(code == 200 and json.loads(body)["label"] == "Q1" and live.static.active is not None, "POST static_start")
code, _ = req("/api/calib/static_cancel", {})
check(code == 200 and live.static.active is None, "POST static_cancel")
httpd.shutdown()

print(f"\n{'NG' if fails else 'OK'}: {fails} 件失敗")
sys.exit(1 if fails else 0)
