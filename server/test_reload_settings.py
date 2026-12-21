#!/usr/bin/env python3
"""設定の再読み込み（設定ファイル server.yaml と、校正ページの保存 calibration*.json をディスクから読み直す）のテスト（実機なし）
  python3 server/test_reload_settings.py
"""
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import calibration as C  # noqa: E402
import live_server as L  # noqa: E402

fails = 0


def check(c, msg):
    global fails
    print(("  ok   " if c else "  FAIL ") + msg)
    fails += 0 if c else 1


src = os.path.join(HERE, "..", "simulator", "config", "server.yaml")
tmp = tempfile.mkdtemp()
cfg_path = os.path.join(tmp, "server.yaml")
open(cfg_path, "w", encoding="utf-8").write(open(src, encoding="utf-8").read())
calib = os.path.join(tmp, "calibration.json")
live = L.Live(yaml.safe_load(open(cfg_path, encoding="utf-8")), None, "TEST", bias_file=os.path.join(tmp, "bias.json"), calib_file=calib)
live.config_path = cfg_path
live.sample()


def z(tid):
    return next(t["antenna_z"] for t in live.cfg["tags"] if t["id"] == tid)


z1 = z(1)
print("[設定ファイル（server.yaml）を書き換えて、再読み込み]")
text = open(cfg_path, encoding="utf-8").read().replace('{id: 1,  robot: "RED 1", antenna_z: 0.60}', '{id: 1,  robot: "RKGR", antenna_z: 0.71}')
check(text != open(cfg_path, encoding="utf-8").read(), "（試験の準備: 設定ファイルの Tag 1 を書き換えた）")
open(cfg_path, "w", encoding="utf-8").write(text)
check(z(1) == z1, "再読み込みの前は、いまの値のまま")
res = live.reload_settings()
check(z(1) == 0.71 and next(t["robot"] for t in live.cfg["tags"] if t["id"] == 1) == "RKGR", "再読み込みで、設定ファイルの新しい値（高さ 0.71・名前 RKGR）になる")
check(isinstance(res, dict) and res["tags"] == len(live.cfg["tags"]) and res["anchors"] == len(live.cfg["anchors"]), f"結果に Anchor・Tag の数が出る: {res}")
check(live.snapshot()["tags"][0]["robot"] == "RKGR", "画面の状態にも反映される")

print("[校正ページの保存（calibration.json）を書き換えて、再読み込み]")
st = C.CalibStore(calib, False)
st.load()
st.tags[2] = dict(antenna_z=0.77)
st.save()
live.reload_settings()
check(z(2) == 0.77, "ディスクの校正ファイルで高さを変えて再読み込みすると、その値になる")

print("[おかしなファイル]")
open(cfg_path, "w", encoding="utf-8").write("anchors: [unclosed")
before = (z(1), z(2), live.league)
try:
    live.reload_settings()
    bad_ok = False
except ValueError:
    bad_ok = True
check(bad_ok and (z(1), z(2), live.league) == before, "読めない設定ファイルは ValueError で、いまの設定のまま（何も変えない）")
open(cfg_path, "w", encoding="utf-8").write(text)

print("[HTTP API]")
httpd = ThreadingHTTPServer(("127.0.0.1", 0), L.make_handler(live))
httpd.daemon_threads = True
threading.Thread(target=httpd.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{httpd.server_address[1]}"


def post(path, body=None):
    rq = urllib.request.Request(base + path, data=json.dumps(body or {}).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(rq, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


code, j = post("/api/settings/reload")
check(code == 200 and j["ok"] and j["tags"] == len(live.cfg["tags"]), "POST /api/settings/reload で再読み込みできる")
open(cfg_path, "w", encoding="utf-8").write("anchors: [unclosed")
code, j = post("/api/settings/reload")
check(code == 400 and not j["ok"], "読めないファイルは 400")
with urllib.request.urlopen(base + "/", timeout=10) as r:
    body = r.read()
check(b"reloadBtn" in body and b"/api/settings/reload" in body, "ダッシュボードに RELOAD SETTINGS ボタンがある")

print("\nOK" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
