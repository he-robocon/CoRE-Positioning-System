#!/usr/bin/env python3
"""会場シミュレータ（CoRE-Venue-Sim）との連携の試験（実機・会場シミュレータなし。形は docs/VENUE_LINK.md）
  python3 server/test_venue_link.py

  1. サーバの設定 → シナリオ（リーグ・Anchor の id と座標・基準点・Tag の高さ）
  2. 案を送る: id の割り当て・検査（台数・リーグ・数でない値）。案は測位に使われない（Anchor は変わらない）
  3. 案は GET /api/calib の venue に出て、捨てられる。リーグを切り替えても残る（設定ページが警告する）
  4. 案をそのまま「適用」（set_anchors）すると、案のとおりになる（設定ページの流れ）
  5. HTTP: 経路・Content-Type・この PC からだけ開ける（403）
  6. 起動: 見つからない・すでに動いている・起動の引数（--server --pull --repo）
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
ROOT = os.path.normpath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "simulator"))
import live_server as L  # noqa: E402
import venue_link as VL  # noqa: E402

fails = 0


def check(c, msg):
    global fails
    print(("  ok   " if c else "  FAIL ") + msg)
    fails += 0 if c else 1


def raises_msg(f, *a):
    try:
        f(*a)
    except ValueError as e:
        return str(e)
    return None


cfg = yaml.safe_load(open(os.path.join(ROOT, "simulator", "config", "server.yaml"), encoding="utf-8"))
tmp = tempfile.mkdtemp(prefix="venue-link-")
live = L.Live(cfg, None, "TEST", calib_file=os.path.join(tmp, "calibration.json"))
ids = [x["id"] for x in [dict(id=i) for i in L.LG.ids(live.leagues)]]
corners = [dict(x=-0.3, y=-0.3, z=2.5), dict(x=12.3, y=-0.3, z=2.5), dict(x=12.3, y=8.3, z=2.5), dict(x=-0.3, y=8.3, z=2.5)]

print("1. server settings -> scenario")
s = VL.scenario_from_live(live)
sc = s["scenario"]
check(s["ok"] and s["schema"] == 1 and s["league"] == live.league and sc["league"] == live.league, "league is included")
check([a["id"] for a in sc["anchors"]] == sorted(a["id"] for a in live.cfg["anchors"]), "anchors keep the server's ids (hardware slots)")
a0 = next(a for a in live.cfg["anchors"] if a["id"] == sc["anchors"][0]["id"])
check([sc["anchors"][0][k] for k in "xyz"] == list(a0["pos"]), "anchor coordinates match")
r0 = live._cfg_refs()[0]
check(sc["reference"] and [sc["reference"][k] for k in "xyz"] == r0["pos"] and sc["reference"]["id"] == r0["id"], "first reference becomes `reference`")
check(len(s["references"]) == len(live._cfg_refs()), "all references are listed")
zs = [t["antenna_z"] for t in live.cfg["tags"] if t.get("enabled", True) and t["antenna_z"] > 0]
check(sc.get("tag_z") == min(zs), "tag_z is the lowest enabled Tag height")
check(s["field"] == [float(v) for v in live.field], "field size is included")

print("2. propose: ids and validation; the live anchors do not change")
before = json.dumps(live.cfg["anchors"], sort_keys=True)
p = live.venue.propose(dict(league=live.league, anchors=corners, reference=dict(x=6, y=-1, z=1)), ids)
check([a["id"] for a in p["anchors"]] == [0, 1, 2, 3], "anchors without id get 0, 1, 2, 3 in order")
check(p["reference"] == [6.0, -1.0, 1.0], "reference position is kept")
p = live.venue.propose(dict(league=live.league, anchors=[dict(corners[0], id=5), corners[1], dict(corners[2], id=5), corners[3]]), ids)
check(sorted(a["id"] for a in p["anchors"]) == [0, 1, 2, 5] and p["reference"] is None, "a duplicate id is replaced by the smallest free id")
p = live.venue.propose(dict(league=live.league, anchors=[dict(corners[0], id=7), dict(corners[1], id=3), dict(corners[2], id=9), dict(corners[3], id=4)]), ids)
check([a["id"] for a in p["anchors"]] == [3, 4, 7, 9], "given ids are kept (sorted by id)")
check(json.dumps(live.cfg["anchors"], sort_keys=True) == before, "a proposal does not change the anchors in use")
check(raises_msg(live.venue.propose, dict(league=live.league, anchors=corners[:2]), ids) is not None, "2 anchors are refused")
check(raises_msg(live.venue.propose, dict(league=live.league, anchors=[dict(corners[0])] * 4), ids) is not None, "anchors closer than 5 cm are refused")
check(raises_msg(live.venue.propose, dict(league="nope", anchors=corners), ids) is not None, "an unknown league is refused")
check(raises_msg(live.venue.propose, dict(league=live.league, anchors=[dict(corners[0], x="a")] + corners[1:]), ids) is not None, "a non-number is refused")
check(raises_msg(live.venue.propose, dict(league=live.league, anchors=corners, reference=dict(x=1, y=2)), ids) is not None, "a reference without z is refused")
check(raises_msg(live.venue.propose, dict(league=live.league, anchors=corners * 4), ids) is not None, "16 anchors are refused (the server takes 3 to 12)")
check(live.venue.state()["proposal"]["anchors"][0]["id"] == 3, "a refused proposal does not replace the stored one")

print("3. the proposal is visible in /api/calib, can be dropped, and stays across a league switch")
live.venue.propose(dict(league=live.league, anchors=corners, note="x" * 500), ids)
v = live.calib_state()["venue"]
check(v["proposal"] and v["league"] == live.league and len(v["proposal"]["note"]) == 200, "venue.proposal and venue.league are in calib_state (note is cut to 200)")
other = next(i for i in ids if i != live.league)
live.switch_league(other)
v = live.calib_state()["venue"]
check(v["proposal"]["league"] != v["league"], "after a league switch the page can see the proposal is for another league")
live.switch_league(v["proposal"]["league"])
live.venue.clear()
check(live.calib_state()["venue"]["proposal"] is None, "clear() drops it")

print("4. applying the proposal (what the setup page does) gives the proposed anchors")
live.venue.propose(dict(league=live.league, anchors=[dict(c, z=2.2) for c in corners] + [dict(x=6.0, y=-0.3, z=2.2)]), ids)
prop = live.venue.state()["proposal"]
out = L.calib_action(live, "set_anchors", dict(anchors=prop["anchors"]))
now = {a["id"]: a["pos"] for a in live.cfg["anchors"]}
check(len(now) == 5 and all(now[a["id"]] == a["pos"] for a in prop["anchors"]), "set_anchors with the proposal's anchors applies them (5 anchors)")

print("5. HTTP")
httpd = ThreadingHTTPServer(("127.0.0.1", 0), L.make_handler(live))
threading.Thread(target=httpd.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{httpd.server_address[1]}"


def call(method, path, body=None, ctype="application/json"):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method=method, headers={"Content-Type": ctype} if data is not None else {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


code, j = call("GET", "/api/venue/scenario")
check(code == 200 and j["scenario"]["league"] == live.league and len(j["scenario"]["anchors"]) == 5, "GET /api/venue/scenario")
code, j = call("POST", "/api/venue/propose", dict(league=live.league, anchors=corners))
check(code == 200 and j["ok"] and len(j["proposal"]["anchors"]) == 4, "POST /api/venue/propose")
code, j = call("POST", "/api/venue/propose", dict(league=live.league, anchors=corners), ctype="text/plain")
check(code == 400, "POST with a Content-Type other than application/json is refused (400)")
code, j = call("POST", "/api/venue/propose", dict(league=live.league, anchors=corners[:2]))
check(code == 400 and not j["ok"] and j["error"], "a bad proposal returns 400 and a message")
code, j = call("GET", "/api/venue/status")
check(code == 200 and "found" in j and "running" in j and j["proposal"], "GET /api/venue/status")
code, j = call("POST", "/api/venue/clear", {})
check(code == 200 and live.venue.state()["proposal"] is None, "POST /api/venue/clear")
code, j = call("GET", "/api/venue/nothing")
check(code == 404, "an unknown path is 404")
code, j = VL.handle(live, "POST", "/api/venue/open", {}, "192.168.1.20", 8080)
check(code == 403, "opening the window from another PC is refused (403)")

print("6. launch")
orig_find, orig_running = VL.VenueLink.__dict__["find"], VL.VenueLink.__dict__["running_url"]      # staticmethod のまま取っておく
VL.VenueLink.find = staticmethod(lambda: None)
code, j = VL.handle(live, "POST", "/api/venue/open", {}, "127.0.0.1", 8080)
check(code == 400 and "CoRE-Venue-Sim" in j["error"], "not found -> 400 with a message")
fake = os.path.join(tmp, "CoRE-Venue-Sim")
os.makedirs(fake)
argfile = os.path.join(tmp, "args.json")
open(os.path.join(fake, "venue_sim.py"), "w").write(f"import json, sys\njson.dump(sys.argv[1:], open({argfile!r}, 'w'))\n")
VL.VenueLink.find = staticmethod(lambda: fake)
VL.VenueLink.running_url = staticmethod(lambda ports=None: "http://127.0.0.1:8765/")
code, j = VL.handle(live, "POST", "/api/venue/open", {}, "127.0.0.1", 8080)
check(code == 200 and j["already"] and not j["started"] and j["url"].endswith(":8765/") and not os.path.exists(argfile), "already running -> not started again")
VL.VenueLink.running_url = staticmethod(lambda ports=None: None)
code, j = VL.handle(live, "POST", "/api/venue/open", {}, "::1", 8123)
check(code == 200 and j["started"], "starts when not running (from ::1 too)")
live.venue.proc.wait(timeout=10)
args = json.load(open(argfile))
check(args[:3] == ["--server", "http://127.0.0.1:8123", "--pull"] and "--repo" in args and args[args.index("--repo") + 1] == VL.REPO_ROOT,
      "it passes --server (this server's port), --pull and --repo (this repository)")
VL.VenueLink.find, VL.VenueLink.running_url = orig_find, orig_running
st = VL.VenueLink().status()
check(st["ok"] and isinstance(st["found"], bool) and st["running"] in (True, False), "status() works with the real lookup")

httpd.shutdown()
print("FAILED" if fails else "ALL OK", fails)
sys.exit(1 if fails else 0)
