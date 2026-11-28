#!/usr/bin/env python3
"""自動校正（測量なし）の、サーバ・校正 API としてのテスト（実機なし、約 30 秒）
  python3 test_autocal.py [-v]

計算そのもの（MDS・バンドル調整）は simulator/test_selfcal.py。ここでは、サーバに組み込んだところを確かめる。

  シミュレータで、Anchor 4 台・Tag 10 台を 40 秒動かしたログを作り、サーバには「40cm ずれた座標」を設定として与える。
  1. サーバがログから観測（エポック）と Anchor 間距離を集める
  2. autocal_run → 判定・結果の表（設定 → 結果の移動量）
  3. autocal_apply → 座標・距離オフセットを使い始める（calibration.json に保存、基準点バイアスは作り直し）
  4. 同じログを流し直すと、設定が 40cm ずれたままのときより、位置の誤差が小さい
  5. 起動し直しても残る・戻せる。poor のときは force がないと使わない
  6. 距離オフセットが違う基準点バイアスは読み込まない
  7. HTTP（POST /api/calib/autocal_*）
"""
import copy
import json
import os
import sys
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer

import numpy as np
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "simulator"))
import live_server as L  # noqa: E402
import run_sim as R  # noqa: E402

VERBOSE = "-v" in sys.argv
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


SIM = os.path.join(HERE, "..", "simulator")
sc = yaml.safe_load(open(os.path.join(SIM, "config", "scenario.yaml"), encoding="utf-8"))
cfg = yaml.safe_load(open(os.path.join(SIM, "config", "server.yaml"), encoding="utf-8"))
sc["num_anchors"] = 4
# 構造物は、この試験を作ったときの 3 本の線分に固定する（シミュレータの世界の構造物を変えても、この試験の入力が変わらないように）
sc["nlos"]["obstacles"] = [
    {"name": "6 中央構造物", "p0": [5.16, 3.20], "p1": [6.93, 4.86], "height": 0.50},
    {"name": "7 青側", "p0": [10.20, 6.80], "p1": [10.20, 7.80], "height": 1.00},
    {"name": "7 赤側", "p0": [1.80, 0.20], "p1": [1.80, 1.20], "height": 1.00},
]
sc["duration_s"] = 40.0
sc["seed"] = 5
cfg["anchors"] = cfg["anchors"][:4]
print("[シミュレータのログを作る（40 秒）]")
sim, log, truth, _ = R.run_scenario(sc, cfg)
wrong = copy.deepcopy(cfg)
rng = np.random.default_rng(0)
for a in wrong["anchors"]:
    a["pos"] = [a["pos"][0] + rng.choice([-1, 1]) * 0.4, a["pos"][1] + rng.choice([-1, 1]) * 0.4, a["pos"][2]]
print(f"  ログ {len(log)} 件。サーバの設定の Anchor 座標は、真値から {np.hypot(0.4, 0.4) * 100:.0f}cm ずれている")


def feed_all(live, log, from_t=None):
    t0 = log[0][0]
    last_k = -1
    for t, b in log:
        live.now = (lambda tt=t - t0: tt)
        live.feed(b)
        k = int((t - t0) * 5)
        if k != last_k:
            live.sample()
            last_k = k


def rms_err(live):
    per_tag, _, _ = R.evaluate(live.srv, truth, sc["duration_s"], skip_s=8.0)
    e = np.concatenate([v["err"] for v in per_tag.values() if len(v["err"])])
    return float(np.sqrt(np.mean(e ** 2)))


tmp = tempfile.mkdtemp()
calf = os.path.join(tmp, "calibration.json")
live = L.Live(wrong, None, "TEST", calib_file=calf)
feed_all(live, log)
st = live.calib_state()["autocal"]
print("[観測の収集]")
check(st["epochs"] > 300 and st["twr_pairs"] == 6, f"エポック {st['epochs']} 個、Anchor 間距離 {st['twr_pairs']} ペア")
check(any(k.startswith("tag") for k in st["nodes"]) and st["result"] is None, f"Tag ごとの数 {st['nodes']}。まだ結果はない")
json.dumps(live.calib_state())
rms_wrong = rms_err(live)

print("[計算する（約束の向き: Anchor は四隅の外側 0.3 m。設定の座標には合わせない）]")
r = live.autocal_run(use_rough=False)
check(r["ok"] and r["verdict"] in ("ok", "weak"), f"判定 {r['verdict']}: {' / '.join(r['reasons'])}")
true_pos = {a["id"]: a["pos"] for a in sim.anchors}
e_abs = max(float(np.hypot(a["solved"][0] - true_pos[a["id"]][0], a["solved"][1] - true_pos[a["id"]][1])) for a in r["anchors"])
e_cfg = max(float(np.hypot(a["config"][0] - true_pos[a["id"]][0], a["config"][1] - true_pos[a["id"]][1])) for a in r["anchors"])
check(e_abs < 0.16 and e_cfg - e_abs > 0.3, f"フィールドの座標で、真値との差が設定より小さい（設定 最大 {e_cfg * 100:.0f}cm → 校正後 最大 {e_abs * 100:.1f}cm）")
check(all(a["sigma_cm"] is not None for a in r["anchors"]) and r["rms_tdoa_mm"] is not None and r["consistency_mm"] is not None,
      "不確かさ・TDoA の残差・TWR との食い違いが出る")
json.dumps(live.calib_state())
check(live.calib_state()["autocal"]["result"]["at"] == r["at"], "結果が校正の状態に出る")

print("[使い始める]")
check(raises(ValueError, L.Live(wrong, None, "T2").autocal_apply), "計算の前は使えない")
bias_before = len(live.srv.bias)
out = live.autocal_apply()
check(set(out["positions"]) == {"0", "1", "2", "3"} and set(out["offsets"]) == {"0", "1", "2", "3"}, "座標と距離オフセットを返す")
check(live.store.anchors is not None and live.store.offsets is not None and os.path.exists(calf), "calibration.json に保存した")
check(live.srv.range_offsets == {int(k): v for k, v in out["offsets"].items()} and live.srv.collector is live.collector,
      "測位に距離オフセットが入り、観測の収集は続いている")
check(len(live.srv.bias) == 0 and bias_before > 0, "基準点バイアスは作り直し（学習し直し）")
check(live.autocal_result["applied"] and raises(ValueError, live.autocal_apply), "使ったあとの結果は、もう一度は使えない")
feed_all(live, log)
rms_cal = rms_err(live)
check(rms_cal < rms_wrong * 0.7, f"同じログを流し直すと、位置の誤差が小さくなる（RMS {rms_wrong * 100:.1f} → {rms_cal * 100:.1f}cm）")

print("[保存・戻す]")
live2 = L.Live(wrong, None, "TEST", calib_file=calf)
check(live2.srv.range_offsets == live.srv.range_offsets and abs(live2.cfg["anchors"][0]["pos"][0] - live.cfg["anchors"][0]["pos"][0]) < 1e-6,
      "起動し直しても、座標と距離オフセットを読み込む")
live2.calib_revert_positions()
check(live2.srv.range_offsets == {} and live2.store.offsets is None and live2.cfg["anchors"][0]["pos"] == wrong["anchors"][0]["pos"],
      "戻すと、設定ファイルの座標になり、距離オフセットもなくなる")
check(L.Live(wrong, None, "TEST", calib_file=calf).srv.range_offsets == {}, "戻したことも保存される")

print("[距離オフセットが違う基準点バイアスは読み込まない]")
state = live.srv.bias_state()
check(state["range_offsets"] == {str(k): v for k, v in live.srv.range_offsets.items()} and len(state["range_offsets"]) == 4, "保存する値に距離オフセットを入れる")
other = L.Live(live.cfg, None, "T3")
other.srv.range_offsets = {}
note = other.srv.load_bias(state)
check(note is not None and "offset" in note, f"オフセットなしのサーバは読み込まない: {note}")
check(L.Live(live.cfg, None, "T4").srv.load_bias(state) is None, "同じオフセットなら読み込む")
old = {k: v for k, v in state.items() if k != "range_offsets"}
check(L.Live(live.cfg, None, "T5").srv.load_bias(old) is not None, "オフセットの書かれていない古い値は、オフセットありのサーバでは読み込まない")
bias_anchors = {str(a["id"]): a["pos"] for a in wrong["anchors"]}
check(L.Live(wrong, None, "T6").srv.load_bias(dict(old, anchors=bias_anchors)) is None, "オフセットなしのサーバは、古い値（書かれていない）を読み込める")

print("[poor のときは force がないと使わない]")
bad = L.Live(wrong, None, "TEST", calib_file=os.path.join(tmp, "bad.json"))
t0 = log[0][0]
bad_log = [(t, b) for t, b in log if t - t0 < 4.0]        # 4 秒だけ（Tag がほとんど動いていない）
feed_all(bad, bad_log)
rb = bad.autocal_run(use_rough=True)
check(rb["verdict"] in ("weak", "poor"), f"データが少ないと ok にならない: {rb['verdict']} {rb['reasons'][:1]}")
bad.autocal_result = dict(rb, verdict="poor")
check(raises(ValueError, bad.autocal_apply) and not bad.autocal_result["applied"], "poor は force なしでは使えない")
check(bad.autocal_apply(force=True) and bad.autocal_result["applied"], "force を付ければ使える")
empty = L.Live(wrong, None, "TEST")
re = empty.autocal_run()
check(not re["ok"] or re["verdict"] != "ok", f"データがなければ ok にならない: {re['verdict']}")
live.autocal_clear()
check(live.calib_state()["autocal"]["epochs"] == 0 and live.autocal_result is None, "観測を捨てて数え直せる")

print("[HTTP]")
feed_all(live2, log)
httpd = ThreadingHTTPServer(("127.0.0.1", 0), L.make_handler(live2))
httpd.daemon_threads = True
threading.Thread(target=httpd.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{httpd.server_address[1]}"


def post(name, body):
    rq = urllib.request.Request(f"{base}/api/calib/{name}", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(rq, timeout=30) as f:
            return f.status, json.load(f)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


code, j = post("autocal_run", {"use_rough": True})
check(code == 200 and j["ok"] and j["result"]["anchors"], "POST autocal_run")
code, j = post("autocal_apply", {})
check(code == 200 and j["ok"] and "offsets" in j, "POST autocal_apply")
code, j = post("autocal_apply", {})
check(code == 400 and not j["ok"], "もう一度は 400: " + j.get("error", ""))
code, j = post("autocal_clear", {})
check(code == 200 and j["ok"], "POST autocal_clear")
with urllib.request.urlopen(base + "/api/calib", timeout=5) as f:
    check("autocal" in json.load(f), "GET /api/calib に autocal がある")
httpd.shutdown()

print(f"\n{'NG' if fails else 'OK'}: {fails} 件失敗")
sys.exit(1 if fails else 0)
