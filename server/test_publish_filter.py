#!/usr/bin/env python3
"""配信を「指定したロボットだけ」に絞るテスト（server/publish.py。実機なし）
  python3 server/test_publish_filter.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import publish as PUB  # noqa: E402

fails = 0


def check(c, msg):
    global fails
    print(("  ok   " if c else "  FAIL ") + msg)
    fails += 0 if c else 1


def state():
    rows = [(1, "RKGR"), (2, "FLBR"), (3, "TKG/Attacker"), (4, "TKG/Builder"), (5, "RED 1")]
    return dict(mode="LIVE", field=[12, 8], system=dict(anchors_fresh=4, anchors_total=4),
                robots=[dict(id=i, robot=n, team="neutral", x=1.0 * i, y=1.0, sigma=0.05, age=0.1, rate=20.0, status="TRACKING") for i, n in rows])


def names(frame):
    return [r["name"] for r in frame["robots"]]


print("[絞り込みの判定]")
check(PUB.parse_only(None) is None and PUB.parse_only([]) is None and PUB.parse_only("") is None, "指定なし（None・空）は全ロボット（絞らない）")
check(names(PUB.build_frame(state(), 0, 0.0, None, only=None)) == ["RKGR", "FLBR", "TKG/Attacker", "TKG/Builder", "RED 1"], "only なしは全ロボット")
f = PUB.build_frame(state(), 0, 0.0, None, only=PUB.parse_only(["rkgr", " FLBR "]))
check(names(f) == ["RKGR", "FLBR"], "ロボット名で指定（大文字小文字・前後の空白は無視）")
f = PUB.build_frame(state(), 0, 0.0, None, only=PUB.parse_only(["TKG"]))
check(names(f) == ["TKG/Attacker", "TKG/Builder"], "チームコード（/ の前）で指定すると、そのチームの全ロボット")
f = PUB.build_frame(state(), 0, 0.0, None, only=PUB.parse_only(["TKG/Builder"]))
check(names(f) == ["TKG/Builder"], "TKG/Builder と全部書けば、その 1 台だけ")
f = PUB.build_frame(state(), 0, 0.0, None, only=PUB.parse_only([3, "5"]))
check([r["id"] for r in f["robots"]] == [3, 5], "数字は Tag の ID（数字でも文字列でも）")
f = PUB.build_frame(state(), 0, 0.0, None, only=PUB.parse_only("RKGR, 2"))
check([r["id"] for r in f["robots"]] == [1, 2], "カンマ区切りの 1 つの文字列でもよい")
f = PUB.build_frame(state(), 0, 0.0, None, only=PUB.parse_only(["NOSUCH"]))
check(f["robots"] == [], "どれにも合わなければ空（全ロボットには戻さない）")
check(f["schema"] == PUB.SCHEMA and "system" in f and "field" in f, "絞っても、フレームの形（schema・system・field）は同じ")

print("[Publisher]")
p = PUB.Publisher(state, dict(robots=["RKGR"]), None, unix=lambda: 1.0)
check(names(p.step()) == ["RKGR"], "設定 distribution.robots で最初から絞る")
p.set_only(["FLBR", 5])
check([r["id"] for r in p.step()["robots"]] == [2, 5], "set_only で実行中に変えられる")
import json  # noqa: E402
check([r["id"] for r in json.loads(p.data)["robots"]] == [2, 5], "HTTP・WebSocket 用のデータにも同じ絞り込みが効く")
sent = []
p.udp = lambda dgs: sent.extend(dgs)
p.step()
check(sent and all([r["id"] for r in json.loads(d)["robots"]] == [2, 5] for d in sent), "UDP にも同じ絞り込みが効く")
p.set_only(None)
check(len(p.step()["robots"]) == 5, "set_only(None) で全ロボットに戻る")
check(p.only_list() is None, "only_list() は絞っていなければ None")
p.set_only(["RKGR", "3"])
check(p.only_list() == ["3", "rkgr"] or sorted(p.only_list()) == ["3", "rkgr"], "only_list() はいまの指定を返す")

print("[HTTP API]")
import threading, urllib.request, urllib.error, tempfile  # noqa: E402
from http.server import ThreadingHTTPServer  # noqa: E402
import yaml  # noqa: E402
import live_server as L  # noqa: E402
cfg = yaml.safe_load(open(os.path.join(HERE, "..", "simulator", "config", "server.yaml"), encoding="utf-8"))
tmp = tempfile.mkdtemp()
live = L.Live(cfg, None, "TEST", bias_file=os.path.join(tmp, "b.json"), calib_file=os.path.join(tmp, "c.json"))
live.sample()
live.pub = PUB.Publisher(live.robots_state, dict(cfg.get("distribution") or {}), None)
httpd = ThreadingHTTPServer(("127.0.0.1", 0), L.make_handler(live))
httpd.daemon_threads = True
threading.Thread(target=httpd.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{httpd.server_address[1]}"


def req(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    rq = urllib.request.Request(base + path, data=data, headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(rq, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


code, j = req("/api/distribution/robots")
check(code == 200 and j == {"robots": None}, "GET /api/distribution/robots: 最初は絞っていない（null）")
live.pub.step()
n_all = len(json.loads(live.pub.data)["robots"])
code, j = req("/api/distribution/robots", {"robots": ["RED 1", 2]})
check(code == 200 and j["ok"] and sorted(j["robots"]) == ["2", "red 1"], "POST で配信するロボットを指定できる")
live.pub.step()
got = json.loads(live.pub.data)["robots"]
check(n_all > 2 and sorted(r["id"] for r in got) == [1, 2], f"/api/robots のフレームが指定した 2 台だけになる（全部で {n_all} 台 → {len(got)} 台）")
live.sample()
sn = live.snapshot()
check(sn["dist_filter"] is True and sorted(t["id"] for t in sn["tags"] if t["dist"]) == [1, 2], "状態（/api/state）の各 Tag に、配信の対象かどうか（dist）が出る。複数台（ここでは 2 台）を同時に選べる")
code, j = req("/api/distribution/robots", {"robots": [1, 2, 6]})
live.sample()
check(sorted(t["id"] for t in live.snapshot()["tags"] if t["dist"]) == [1, 2, 6], "選ぶ台数に決まりはない（3 台でも選べる）")
code, j = req("/api/distribution/robots", {"robots": None})
live.sample()
sn = live.snapshot()
check(sn["dist_filter"] is False and all(t["dist"] for t in sn["tags"]), "選択をなくすと dist_filter = false、全 Tag が dist = true")
code, j = req("/api/distribution/robots", {"robots": ["RED 1", 2]})
live.pub.step()
code, j = req("/api/distribution/robots", {"robots": None})
live.pub.step()
check(code == 200 and j["robots"] is None and len(json.loads(live.pub.data)["robots"]) == n_all, "null で全ロボットに戻る")
code, j = req("/api/distribution/robots", {"robots": 5})
check(code == 400, "リストでも文字列でもない指定は 400")
live.pub = None
code, j = req("/api/distribution/robots", {"robots": ["RED 1"]})
check(code == 503, "配信が切れているときは 503")

with urllib.request.urlopen(base + "/", timeout=10) as r_:
    page = r_.read()
check(b'data-did' in page and b"sendAllBtn" in page and b"SEND ON" in page and b"SEND OFF" in page, "ダッシュボードの右側の一覧に、ロボットごとの SEND ON / OFF ボタンと SEND ALL ボタンがある")
check(b"sortieSeen" in page and b"trackSortie(state)" in page, "試合中に SEND OFF にした出撃中のロボットは、画面から消えない（灰色で残す）")
check(b'closest("#tags .tag[data-tid]")' not in page, "カードを押すだけで選択が切り替わる動きはなくした（ボタンだけ）")

print("\nOK" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
