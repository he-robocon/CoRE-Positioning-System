#!/usr/bin/env python3
"""選んだロボット（Tag）の測位だけをやり直す（リセット）機能のテスト（実機なし）
  python3 server/test_reset_tags.py [simulator/out/raw.log]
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
import live_server as L  # noqa: E402

fails = 0


def check(c, msg):
    global fails
    print(("  ok   " if c else "  FAIL ") + msg)
    fails += 0 if c else 1


cfg = yaml.safe_load(open(os.path.join(HERE, "..", "simulator", "config", "server.yaml"), encoding="utf-8"))
log = L.P.read_log(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "simulator", "out", "raw.log"))
tmp = tempfile.mkdtemp()
live = L.Live(cfg, None, "TEST", bias_file=os.path.join(tmp, "b.json"), calib_file=os.path.join(tmp, "c.json"))
t0 = log[0][0]
state = dict(k=-1, i=0)


def feed_until(sec):
    """ログを sec 秒目まで流す（続きから）"""
    while state["i"] < len(log) and log[state["i"]][0] - t0 <= sec:
        t, b = log[state["i"]]
        state["i"] += 1
        live.now = (lambda tt=t - t0: tt)
        live.feed(b)
        k = int((t - t0) * 5)
        if k != state["k"]:
            live.sample()
            state["k"] = k


def tags():
    return {t["id"]: t for t in live.snapshot()["tags"]}


feed_until(20)
tg = tags()
check(sum(t["status"] == "TRACKING" for t in tg.values()) >= 5, "まず全部の Tag を追跡している")
print("[リセット]")
done = live.reset_tags([1, 2])
check(sorted(done) == [1, 2], f"reset_tags が、リセットした Tag の ID を返す: {done}")
live.sample()
tg = tags()
check(all(tg[i]["x"] is None and tg[i]["status"] != "TRACKING" and tg[i]["trail"] == [] for i in (1, 2)), "選んだ Tag の位置・軌跡が空になる（追跡していない）")
check(all(tg[i]["status"] == "TRACKING" for i in tg if i not in (1, 2) and tg[i]["status"] != "NO DATA"), "選ばなかった Tag は追跡をそのまま続ける")
others = [i for i in tg if i not in (1, 2) and tg[i]["status"] == "TRACKING"]
check(len(others) >= 3, f"ほかの Tag（{len(others)} 台）に影響しない")
check(1 not in live.heading_now and 1 not in live.heading_est and 1 not in live.out_count, "向き・速さ・出力数の記録も捨てている")
feed_until(32)
tg = tags()
check(all(tg[i]["status"] == "TRACKING" and tg[i]["x"] is not None for i in (1, 2)), "そのあと受信が続けば、測位をやり直して追跡に戻る")
try:
    live.reset_tags([999])
    unknown_ok = False
except ValueError:
    unknown_ok = True
check(unknown_ok, "知らない Tag の ID は ValueError")
check(live.reset_tags([]) == [], "空のリストは何もしない")

print("[HTTP API]")
httpd = ThreadingHTTPServer(("127.0.0.1", 0), L.make_handler(live))
httpd.daemon_threads = True
threading.Thread(target=httpd.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{httpd.server_address[1]}"


def req(path, body):
    rq = urllib.request.Request(base + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(rq, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


code, j = req("/api/tags/reset", {"tags": [3]})
live.sample()
check(code == 200 and j == {"ok": True, "reset": [3]} and tags()[3]["x"] is None, "POST /api/tags/reset で選んだ Tag をリセットできる")
code, j = req("/api/tags/reset", {"tags": [999]})
check(code == 400, "知らない Tag は 400")
code, j = req("/api/tags/reset", {"tags": "x"})
check(code == 400, "リストでない指定は 400")

code, body = 0, b""
with urllib.request.urlopen(base + "/", timeout=10) as r_:
    body = r_.read()
check(b"resetKept" in body and b"keptAfterReset" in body, "リセットしたロボットは、測位が戻るまで一覧から消えない")
check(b"pointerdown" in body and b"function resetTag" in body and b"Reset the positioning of ${nm}" not in body, "押した瞬間に動く（一覧の作り直しで押せなくならない）。リセットの確認画面はない")
check(b"data-rid" in body and b"/api/tags/reset" in body and b"tagResetBtn" not in body, "ダッシュボードの右側の一覧に、ロボットごとの RESET ボタンがある（まとめて押すボタンはない）")

print("\nOK" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
