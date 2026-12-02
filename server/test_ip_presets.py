#!/usr/bin/env python3
"""取得元 IP の事前登録のテスト（実機なし）
  python3 server/test_ip_presets.py simulator/out/raw.log

Tag・基準点の RPi の取得元 IP を、報告が来る前に登録して保存しておける（校正ページの Tag タブ）。確かめること:
  1. IP の検査（IPv4・IPv6・空・不正・Tag どうしの重複）
  2. 登録 → 保存 → 起動し直しても残る（リーグごと）。書かなければ今のまま。設定ファイルの値に戻せる
  3. 台帳の状態: none（予定なし）→ waiting（予定あり・まだ報告なし）→ match / mismatch（実際の取得元との照合）
  4. 予定と違う IP から報告が来たら、イベントに残り、ダッシュボードの受信ノードの ip_status が mismatch になる
  5. 「いまの取得元を予定にする」（adopt_ips）。報告のないノード・未登録のノードは飛ばす
  6. 基準点にも同じことができる
  7. HTTP（POST /api/calib/tags・adopt_ips、GET /api/tags）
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


def raises(exc, f, *a, **k):
    try:
        f(*a, **k)
    except exc:
        return True
    except Exception:
        return False
    return False


cfg = yaml.safe_load(open(os.path.join(HERE, "..", "simulator", "config", "server.yaml"), encoding="utf-8"))
log = L.P.read_log(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "simulator", "out", "raw.log"))
t0 = log[0][0]
tmp = tempfile.mkdtemp()
calib = os.path.join(tmp, "c.json")


def new_live(**kw):
    live = L.Live(cfg, None, "LIVE", bias_file=os.path.join(tmp, "b.json"), calib_file=calib, **kw)
    live.note = lambda text: live.events.append(("", text))     # 端末に出さずに、イベントだけ残す
    live.sample()
    return live


def feed(live, n, ip_of):
    """ログの先頭 n 件を流す。ip_of(node_type, node_id) = その報告の取得元 IP（None なら取得元なし）"""
    for t, b in log[:n]:
        live.now = (lambda tt=t - t0: tt)
        k = L.P.peek_node(b)
        ip = ip_of(*k)
        live.feed(b, addr=(ip, 40000 + k[1]) if ip else None)
    live.sample()


print("[IP の検査]")
check(C.clean_ip(" 192.168.1.10 ") == "192.168.1.10" and C.clean_ip("fe80::1") == "fe80::1", "IPv4・IPv6 を受け付ける（前後の空白は取る）")
check(C.clean_ip("") is None and C.clean_ip(None) is None and C.clean_ip("  ") is None, "空は「予定なし」")
check(all(raises(ValueError, C.clean_ip, bad) for bad in ("999.1.1.1", "abc", "1.2.3", 5, True, ["1.1.1.1"])), "不正な IP は断る")
check(raises(ValueError, C.clean_tags, [dict(id=1, antenna_z=0.5, ip="1.1.1.1"), dict(id=2, antenna_z=0.5, ip="1.1.1.1")]), "Tag どうしで同じ IP は断る")
check("ip" not in C.clean_tags([dict(id=1, antenna_z=0.5)])[1] and C.clean_tags([dict(id=1, antenna_z=0.5, ip="")])[1]["ip"] is None,
      "ip を書かなければ結果に入らない（「そのまま」）。空を書くと None（「消す」）")
check(raises(ValueError, C.clean_references, [dict(id=100, pos=[0, 0, 1], ip="x")]) and
      C.clean_references([dict(id=100, pos=[0, 0, 1], ip="10.0.0.9")])[0]["ip"] == "10.0.0.9", "基準点の IP も同じ検査")

print("[登録 → 保存 → 起動し直しても残る]")
live = new_live()
st0 = live.tags_state()
check(all(t["expected_ip"] is None and t["ip_status"] == "none" for t in st0["tags"]), "最初は予定なし（none）")
res = live.set_tags([dict(id=1, antenna_z=0.6, ip="10.0.1.1"), dict(id=2, antenna_z=0.45, ip="10.0.1.2")])
check(res["1"]["ip"] == "10.0.1.1" and res["2"]["ip"] == "10.0.1.2", "set_tags の戻り値に ip がある")
tg = {t["id"]: t for t in live.tags_state()["tags"]}
check(tg[1]["expected_ip"] == "10.0.1.1" and tg[1]["ip_status"] == "waiting" and tg[1]["ip"] is None, "予定はあるがまだ報告がない: waiting")
check(live.store.tags[1]["ip"] == "10.0.1.1" and json.load(open(calib))["tags"]["1"]["ip"] == "10.0.1.1", "calibration.json に保存される")
live.set_tags([dict(id=1, antenna_z=0.7)])
check(live.tags_state()["tags"][0]["expected_ip"] == "10.0.1.1" and live.tags_state()["tags"][0]["z"] == 0.7, "ip を書かなければ、IP の予定はそのまま（高さだけ変わる）")
live2 = new_live()
tg2 = {t["id"]: t for t in live2.tags_state()["tags"]}
check(tg2[1]["expected_ip"] == "10.0.1.1" and tg2[2]["expected_ip"] == "10.0.1.2" and tg2[1]["z"] == 0.7, "起動し直しても、IP の予定と高さが残る")
before = live.tags_state()["tags"]
check(raises(ValueError, live.set_tags, [dict(id=3, antenna_z=0.8, ip="10.0.1.1")]) and live.tags_state()["tags"] == before,
      "ほかの Tag の予定と同じ IP は断る（何も変えない）")
check(raises(ValueError, live.set_tags, [dict(id=3, antenna_z=0.8, ip="10.0.1.3"), dict(id=4, antenna_z=0.35, ip="bad")]) and
      live.tags_state()["tags"][2]["expected_ip"] is None, "1 つでも不正なら全部変えない")
live.set_tags([dict(id=2, antenna_z=0.45, ip="")])
check(live.tags_state()["tags"][1]["expected_ip"] is None and "ip" not in live.store.tags[2], "空を書くと予定が消える（保存からも消える）")
live.tags_revert([1])
check(live.tags_state()["tags"][0]["expected_ip"] is None and live.tags_state()["tags"][0]["z"] == 0.6, "tags_revert で、設定ファイルの値（IP の予定なし・高さ 0.6）に戻る")
live.set_tags([dict(id=1, antenna_z=0.6, ip="10.0.1.1")])

print("[実際の取得元との照合]")
live = new_live()
live.set_tags([dict(id=1, antenna_z=0.6, ip="10.0.1.1"), dict(id=2, antenna_z=0.45, ip="10.0.1.2"), dict(id=3, antenna_z=0.8, ip="10.0.1.99")])
feed(live, 400, lambda typ, nid: f"10.0.1.{nid}")
tg = {t["id"]: t for t in live.tags_state()["tags"]}
check(tg[1]["ip_status"] == "match" and tg[2]["ip_status"] == "match", "予定の IP から来ている: match")
check(tg[3]["ip_status"] == "mismatch" and tg[3]["ip"] == "10.0.1.3" and tg[3]["expected_ip"] == "10.0.1.99", "予定と違う IP から来ている: mismatch")
check(tg[4]["ip_status"] == "none" and tg[4]["ip"] == "10.0.1.4", "予定がなければ none（取得元だけ出る）")
check(any("予定と違う IP" in t and "10.0.1.99" in t for _, t in live.events), "予定と違う IP のイベントが残る")
n_ev = sum("予定と違う IP" in t for _, t in live.events)
check(n_ev == 1, f"同じ警告を何度も出さない（{n_ev} 件）")
nodes = {(n["type"], n["id"]): n for n in live.snapshot()["nodes"]}
check(nodes[("tag", 3)]["ip_status"] == "mismatch" and nodes[("tag", 3)]["expected_ip"] == "10.0.1.99" and nodes[("tag", 1)]["ip_status"] == "match",
      "ダッシュボードの受信ノードに ip_status が出る")
check(nodes[("tag", 5)]["ip_status"] == "none" and nodes[("tag", 5)]["expected_ip"] is None, "予定がなければ none")

print("[同じ id を別の IP も使い始めた（2 台目）]")
live.now = lambda: 100.0
live.feed(next(b for t, b in log if L.P.peek_node(b) == (0, 1)), server_t=100.0, addr=("10.0.1.77", 41111))
tg = {t["id"]: t for t in live.tags_state()["tags"]}
check(tg[1]["ip_status"] == "mismatch", "予定の IP のほかに、別の IP からも来ていたら mismatch")

print("[「いまの取得元を予定にする」（adopt_ips）]")
live = new_live()
live.tags_revert()
live.set_tags([dict(id=1, antenna_z=0.6, ip="")])
check(raises(ValueError, live.adopt_ips, "tag") and raises(ValueError, live.adopt_ips, "bogus") and raises(ValueError, live.adopt_ips, "tag", "x"),
      "報告が来ていない・kind が違う・ids が配列でない → 断る")
feed(live, 400, lambda typ, nid: f"10.0.2.{nid}" if nid != 5 else None)       # Tag 5 は取得元なし（再生と同じ）
live.tags_revert()
res = live.adopt_ips("tag", [1, 2, 5, 99])
check(res == {"1": "10.0.2.1", "2": "10.0.2.2"}, f"報告のある登録済み Tag だけ採用する（5 は取得元なし、99 は未登録）: {res}")
tg = {t["id"]: t for t in live.tags_state()["tags"]}
check(tg[1]["expected_ip"] == "10.0.2.1" and tg[1]["ip_status"] == "match" and tg[3]["expected_ip"] is None, "採用した Tag だけ予定が入る")
check(live.store.tags[1]["ip"] == "10.0.2.1" and live.store.tags[1]["antenna_z"] == 0.6, "高さは変えずに保存される")
res = live.adopt_ips("tag")
check(set(res) == {str(i) for i in range(1, 11) if i != 5}, f"ids なし = 報告のある登録済み Tag すべて（{len(res)} 台）")
live3 = new_live()
check({t["id"]: t["expected_ip"] for t in live3.tags_state()["tags"]}[4] == "10.0.2.4", "起動し直しても残る")
srv_before = id(live.srv.nodes[(0, 1)].ekf)
live.adopt_ips("tag", [1])
check(id(live.srv.nodes[(0, 1)].ekf) == srv_before, "IP を保存しても、測位（推定器）は作り直さない")

print("[基準点の IP]")
live = new_live()
rf = live.tags_state()["refs"][0]
check(rf["expected_ip"] is None and rf["ip_status"] == "none", "基準点も、最初は予定なし")
live.calib_set_references([dict(id=100, pos=cfg["reference"]["pos"], ip="10.0.3.100")])
rf = live.tags_state()["refs"][0]
check(rf["expected_ip"] == "10.0.3.100" and rf["ip_status"] == "waiting", "基準点の予定を登録できる（waiting）")
check(live.calib_state()["reference"]["refs"][0]["ip"] == "10.0.3.100", "校正の状態（/api/calib）の基準点に ip がある")
feed(live, 400, lambda typ, nid: f"10.0.3.{nid}")
check(live.tags_state()["refs"][0]["ip_status"] == "match", "基準点も照合される: match")
live.calib_set_references([dict(id=100, pos=cfg["reference"]["pos"], ip="")])
live.adopt_ips("ref")
check(live.tags_state()["refs"][0]["expected_ip"] == "10.0.3.100", "adopt_ips('ref') で基準点の予定も入る")
live4 = new_live()
check(live4.tags_state()["refs"][0]["expected_ip"] == "10.0.3.100", "基準点の予定も、起動し直しても残る")
live4.calib_set_references([dict(id=100, pos=[1.0, 2.0, 1.0])])          # 位置だけ変える（ip を書かない）
check(live4.tags_state()["refs"][0]["expected_ip"] == "10.0.3.100", "基準点の位置だけ変えても、IP の予定は残る（ip を書かなければそのまま）")

print("[HTTP]")
live = new_live()
httpd = ThreadingHTTPServer(("127.0.0.1", 0), L.make_handler(live))
httpd.daemon_threads = True
threading.Thread(target=httpd.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{httpd.server_address[1]}"


def req(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    rq = urllib.request.Request(base + path, data=data, method="POST" if data is not None else "GET")
    if data is not None:
        rq.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(rq, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


code, out = req("/api/calib/tags", dict(values=[dict(id=1, antenna_z=0.6, ip="10.9.9.1")]))
check(code == 200 and out["ok"] and out["tags"]["1"]["ip"] == "10.9.9.1", "POST /api/calib/tags に ip を入れられる")
code, out = req("/api/calib/tags", dict(values=[dict(id=2, antenna_z=0.6, ip="10.9.9.1")]))
check(code == 400 and not out["ok"] and "同じ IP" in out["error"], f"重複は 400: {out.get('error')}")
code, out = req("/api/calib/tags", dict(values=[dict(id=2, antenna_z=0.6, ip="nope")]))
check(code == 400 and not out["ok"] and "IP" in out["error"], "不正な IP は 400")
code, out = req("/api/tags")
check(code == 200 and out["tags"][0]["expected_ip"] == "10.9.9.1" and "ip_status" in out["tags"][0], "GET /api/tags に expected_ip・ip_status がある")
code, out = req("/api/calib/adopt_ips", dict(kind="tag"))
check(code == 400 and not out["ok"], "報告が来ていないときの adopt_ips は 400")
feed(live, 400, lambda typ, nid: f"10.9.8.{nid}")
code, out = req("/api/calib/adopt_ips", dict(kind="tag", ids=[2, 3]))
check(code == 200 and out["adopted"] == {"2": "10.9.8.2", "3": "10.9.8.3"}, f"POST /api/calib/adopt_ips: {out.get('adopted')}")
httpd.shutdown()

print(f"\n{'OK: 0 件失敗' if not fails else f'NG: {fails} 件失敗'}")
sys.exit(1 if fails else 0)
