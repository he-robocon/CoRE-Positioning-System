#!/usr/bin/env python3
"""Tag の台帳（取得元の IP など）と、Tag の高さの入力のテスト（実機なし）
  python3 server/test_tags.py [simulator/out/raw.log]

  1. 報告の先頭から、送り元のノード（種類・id）が読めること（protocol.peek_node）
  2. 台帳（registry.NodeRegistry）: 取得元の IP・ポート・初めて見た時刻・取得元が変わったこと・同時に別の IP から来ていること
  3. 高さ・ロボット名の検査（calibration.clean_tags）
  4. ライブ: UDP で受けた報告の取得元が台帳に残る。設定にない Tag（未登録）も台帳に出る
  5. 高さの入力: 未登録の Tag に高さを入れると測位が始まる。高さを変えると、その高さで計算し直す（正しい高さと違う高さで結果が変わる）
  6. 保存: calibration.json に残り、起動し直しても使う。リーグごとに別。戻せる
  7. HTTP: GET /api/tags、POST /api/calib/tags、/api/state の nodes に取得元が出る。application/json 以外は断る
  8. 本物の UDP ソケット: udp_loop で受けると、送り元の IP が台帳に入る
"""
import copy
import json
import os
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import calibration as C  # noqa: E402
import live_server as L  # noqa: E402
import registry as R  # noqa: E402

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


cfg = yaml.safe_load(open(os.path.join(HERE, "..", "simulator", "config", "server.yaml"), encoding="utf-8"))
log = P.read_log(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "simulator", "out", "raw.log"))


def relabel(data: bytes, new_id: int) -> bytes:
    """Tag の報告の node_id だけを付け替える（設定にない Tag が報告してきた、という状況を作る）"""
    rep = P.Report.decode(data)
    return P.Report(rep.node_type, new_id, rep.udp_seq, rep.host_ms, rep.records).encode()


def node_of(data: bytes):
    return P.peek_node(data)


# ---------------------------------------------------------------------------
print("[報告から送り元のノードを読む]")
tag1 = next(b for _, b in log if node_of(b) == (P.NODE_TAG, 1))
check(P.peek_node(tag1) == (P.NODE_TAG, 1), "Tag 1 の報告 → (Tag, 1)")
check(any(P.peek_node(b) == (P.NODE_REF, 100) for _, b in log), "基準点の報告 → (ref, 100)")
check(P.peek_node(b"") is None and P.peek_node(b"XX\x01\x00\x01") is None and P.peek_node(b"hello world, not a report") is None,
      "報告でないバイト列（空・短い・マジックが違う）は None")
check(P.peek_node(tag1[:5]) is None, "ヘッダが途中で切れていれば None")

# ---------------------------------------------------------------------------
print("[台帳: 取得元の IP・取得元の変化]")
reg = R.NodeRegistry()
k = (P.NODE_TAG, 3)
r = reg.seen(k, ("10.42.0.51", 40001), 1.0, "12:00:00")
check(r == "new", f"初めて見たら new: {r}")
check(reg.seen(k, ("10.42.0.51", 40001), 1.05, "12:00:00") is None, "同じ取得元なら何も起きない")
e = reg.info(k, 1.1)
check(e["ip"] == "10.42.0.51" and e["port"] == 40001 and e["first_seen"] == "12:00:00" and e["reports"] == 2,
      f"IP・ポート・初めて見た時刻・報告数: {e['ip']}:{e['port']} {e['first_seen']} {e['reports']}")
check(abs(e["age"] - 0.05) < 1e-9 and e["multi_source"] is False, "最後に見てからの時間、別の IP は同時には来ていない")
r = reg.seen(k, ("10.42.0.77", 40002), 100.0, "12:01:40")
check(r == ("moved", "10.42.0.51", "10.42.0.77"), f"長い間隔のあとで IP が変わった → moved（RPi の IP が変わった）: {r}")
check(reg.info(k, 100.1)["ip"] == "10.42.0.77" and reg.info(k, 100.1)["multi_source"] is False, "いまの取得元は新しい IP")
r = reg.seen(k, ("10.42.0.51", 40003), 100.2, "12:01:40")
check(r == ("conflict", "10.42.0.77", "10.42.0.51"), f"直後に別の IP からも来たら conflict（同じ id を 2 台が使っている）: {r}")
e = reg.info(k, 100.3)
check(e["multi_source"] is True and sorted(s["ip"] for s in e["sources"]) == ["10.42.0.51", "10.42.0.77"],
      "同時に 2 つの IP から来ている（multi_source）")
check(reg.info(k, 120.0)["multi_source"] is False, "しばらく片方が来なければ、衝突は解消")
check(reg.seen((P.NODE_TAG, 9), None, 5.0, "x") == "new" and reg.info((P.NODE_TAG, 9), 5.0)["ip"] is None,
      "再生（取得元なし）でも台帳に出る。IP は None")
check(reg.info((P.NODE_TAG, 200), 0.0) is None, "知らないノードは None")
reg2 = R.NodeRegistry()
for i in range(40):
    reg2.seen((P.NODE_TAG, 1), (f"10.0.0.{i}", 1000), 1000.0 + i * 100, "t")
check(len(reg2.info((P.NODE_TAG, 1), 5000.0)["sources"]) <= R.NodeRegistry.MAX_SOURCES, "取得元の記録は増え続けない")
reg.bad(("10.9.9.9", 5000))
reg.bad(("10.9.9.9", 5001))
check(reg.bad_sources() == [dict(ip="10.9.9.9", count=2)], f"報告として読めないパケットの送り元も数える: {reg.bad_sources()}")

# ---------------------------------------------------------------------------
print("[高さ・ロボット名の検査]")
ok = C.clean_tags([dict(id=3, antenna_z=0.62, robot="RED 3"), dict(id=50, antenna_z=0.4)])
check(ok == {3: dict(robot="RED 3", antenna_z=0.62), 50: dict(robot="", antenna_z=0.4)}, f"整える: {ok}")
check(C.clean_tags([dict(id=1, antenna_z="0.5000001")])[1]["antenna_z"] == 0.5, "文字列でも数値にして、0.1mm に丸める")
check(C.clean_tags([dict(id=1, antenna_z=0.5, robot="  A\tB\n" + "x" * 80)])[1]["robot"].startswith("A B") and
      len(C.clean_tags([dict(id=1, antenna_z=0.5, robot="x" * 80)])[1]["robot"]) <= 32, "ロボット名は印字できる文字だけ・32 文字まで")
bad = [
    ("高さがない", [dict(id=1)]),
    ("負", [dict(id=1, antenna_z=-0.1)]),
    ("3m より高い", [dict(id=1, antenna_z=3.5)]),
    ("NaN", [dict(id=1, antenna_z=float("nan"))]),
    ("文字", [dict(id=1, antenna_z="abc")]),
    ("id が範囲外", [dict(id=256, antenna_z=0.5)]),
    ("id が負", [dict(id=-1, antenna_z=0.5)]),
    ("id が小数", [dict(id=1.5, antenna_z=0.5)]),
    ("id の重複", [dict(id=1, antenna_z=0.5), dict(id=1, antenna_z=0.6)]),
    ("配列でない", dict(id=1, antenna_z=0.5)),
    ("空", []),
    ("要素が辞書でない", [1]),
]
for name, v in bad:
    check(raises(ValueError, C.clean_tags, v), f"断る: {name}")

# ---------------------------------------------------------------------------
print("[ライブ: 取得元が台帳に残る・未登録の Tag が出る]")
tmp = tempfile.mkdtemp()
calib = os.path.join(tmp, "calibration.json")
live = L.Live(cfg, None, "TEST", calib_file=calib)
ADDR = {}          # (種類, id) -> 取得元（Tag ごとに別の IP。基準点は別）
ghost = 50         # 設定にない Tag
half = len(log) // 2
for t, b in log[:half]:
    key = node_of(b)
    ADDR.setdefault(key, (f"10.42.0.{10 + key[1]}" if key[0] == P.NODE_TAG else "10.42.0.99", 40000 + key[1]))
    live.feed(b, t, addr=ADDR[key])
    if key == (P.NODE_TAG, 1):          # Tag 1 と同じ測定を、設定にない Tag 50 が報告してきたことにする
        live.feed(relabel(b, ghost), t, addr=("10.42.0.150", 40050))
live.sample()
ts = live.tags_state()
rows = {r["id"]: r for r in ts["tags"]}
check(rows[1]["ip"] == "10.42.0.11" and rows[1]["port"] == 40001, f"Tag 1 の取得元 {rows[1]['ip']}:{rows[1]['port']}")
check(rows[2]["ip"] == "10.42.0.12", "Tag 2 は別の IP")
check(rows[1]["registered"] and rows[1]["z"] == 0.60 and rows[1]["z_source"] == "config", "設定にある Tag は、高さが設定ファイルの値")
check(rows[1]["reports"] > 0 and rows[1]["first_seen"] and rows[1]["age"] is not None and rows[1]["age"] < 5, "報告数・初めて見た時刻・最後に見てからの時間")
check(ghost in rows and rows[ghost]["registered"] is False and rows[ghost]["z"] is None and rows[ghost]["z_source"] == "none",
      f"設定にない Tag 50 が「未登録」で出る: {rows.get(ghost, {}).get('status')}")
check(rows[ghost]["ip"] == "10.42.0.150", "未登録の Tag の取得元も出る")
check(rows[ghost]["x"] is None and rows[ghost]["status"] == "UNREGISTERED", "未登録の Tag は位置を出さない（高さが分からないため）")
check(ts["refs"][0]["id"] == 100 and ts["refs"][0]["ip"] == "10.42.0.99" and ts["refs"][0]["registered"], "基準点ノードの取得元も出る")
check([r["id"] for r in ts["tags"]] == sorted(r["id"] for r in ts["tags"]), "id 順")
check(any("Tag 50" in text and "10.42.0.150" in text for _, text in live.events), "新しい Tag を見つけたら、デバッグのイベントに出る")
check(json.dumps(ts) and json.dumps(live.calib_state()["tags"]), "JSON にできる")
nodes = {(n["type"], n["id"]): n for n in live.snapshot()["nodes"]}
check(nodes[("tag", 1)]["ip"] == "10.42.0.11" and nodes[("ref", 100)]["ip"] == "10.42.0.99", "/api/state の nodes にも取得元が出る")
check(not any(t["id"] == ghost for t in live.snapshot()["tags"]), "未登録の Tag はダッシュボードの Tag の一覧には入らない（位置がないので）")

# ---------------------------------------------------------------------------
print("[高さを入れる: 未登録の Tag の測位が始まる / 高さが違えば結果が変わる]")
check(raises(ValueError, live.set_tags, [dict(id=ghost, antenna_z=9.0)]), "おかしな高さは断る（状態は変わらない）")
check(ghost not in live.store.tags, "断ったときは保存しない")
live.set_tags([dict(id=ghost, antenna_z=0.60, robot="GHOST")])
check(any(t["id"] == ghost and t["antenna_z"] == 0.6 for t in live.cfg["tags"]), "設定に Tag 50 が入る")
for t, b in log[half:]:
    key = node_of(b)
    live.feed(b, t, addr=ADDR.get(key))
    if key == (P.NODE_TAG, 1):
        live.feed(relabel(b, ghost), t, addr=("10.42.0.150", 40050))
live.sample()
st = {t["id"]: t for t in live.snapshot()["tags"]}
check(ghost in st and st[ghost]["robot"] == "GHOST", "ダッシュボードの Tag の一覧に入る（ロボット名つき）")
tag1_out, ghost_out = live.srv.outputs.get(1, []), live.srv.outputs.get(ghost, [])
check(len(ghost_out) > 20, f"Tag 50 の位置が出始める: {len(ghost_out)} 点")
if ghost_out and tag1_out:
    d = ((ghost_out[-1][1] - tag1_out[-1][1]) ** 2 + (ghost_out[-1][2] - tag1_out[-1][2]) ** 2) ** 0.5
    check(d < 0.5, f"Tag 1 と同じ測定・同じ高さなので、同じあたりに出る（差 {d * 100:.0f} cm）")
rows = {r["id"]: r for r in live.tags_state()["tags"]}
check(rows[ghost]["registered"] and rows[ghost]["z_source"] == "entered" and rows[ghost]["z"] == 0.6 and rows[ghost]["robot"] == "GHOST",
      "台帳では「入力した高さ」")

# 高さが違えば、その高さで計算する（同じ測定を、違う高さの Tag に入れて比べる）
def run_with_z(z):
    lv = L.Live(cfg, None, "TEST")
    lv.set_tags([dict(id=ghost, antenna_z=z)])
    for t, b in log:
        if node_of(b) == (P.NODE_TAG, 1):
            lv.feed(relabel(b, ghost), t)
        elif node_of(b)[0] == P.NODE_REF:
            lv.feed(b, t)
    return lv.srv.outputs.get(ghost, [])


o_ok, o_bad = run_with_z(0.60), run_with_z(1.60)
if o_ok and o_bad:
    n = min(len(o_ok), len(o_bad))
    dd = [((o_ok[i][1] - o_bad[i][1]) ** 2 + (o_ok[i][2] - o_bad[i][2]) ** 2) ** 0.5 for i in range(n // 2, n)]
    check(len(dd) > 10 and sum(dd) / len(dd) > 0.02, f"高さを 1m 間違えると位置がずれる（平均 {1000 * sum(dd) / max(len(dd), 1):.0f} mm）＝ 高さが計算に使われている")
else:
    check(False, "高さの違いを比べる出力がない")

# 動いている Tag の高さを変える
e0 = live.srv.nodes[(P.NODE_TAG, 1)].ekf
live.set_tags([dict(id=1, antenna_z=0.65)])
e1 = live.srv.nodes[(P.NODE_TAG, 1)].ekf
check(e1 is not e0 and e1.z == 0.65 and live.srv.tag_z[1] == 0.65, "高さを変えた Tag は、新しい高さの推定器で作り直す")
live.set_tags([dict(id=1, antenna_z=0.65)])
check(live.srv.nodes[(P.NODE_TAG, 1)].ekf is e1, "同じ高さをもう一度入れても、作り直さない（追従を邪魔しない）")
check(next(t for t in live.cfg["tags"] if t["id"] == 1)["robot"] == "RED 1", "高さだけ入れても、ロボット名はそのまま")
live.set_tags([dict(id=1, antenna_z=0.65, robot="")])
check(next(t for t in live.cfg["tags"] if t["id"] == 1)["robot"] == "", "robot を空で渡せば名前を消せる")
live.set_tags([dict(id=1, antenna_z=0.65, robot="RED 1")])
rows = {r["id"]: r for r in live.tags_state()["tags"]}
check(rows[1]["z"] == 0.65 and rows[1]["z_source"] == "entered", "入力した高さが台帳に出る")
check(next(t for t in live.snapshot()["tags"] if t["id"] == 1)["z"] == 0.65, "ダッシュボードの Tag の高さ（3D 表示）も変わる")
check(next(t for t in live.calib_state()["tags"] if t["id"] == 1)["z"] == 0.65, "校正ページの Tag の一覧（静止点の Tag の選択）も同じ")

# ---------------------------------------------------------------------------
print("[保存・戻す・リーグごと]")
saved = json.load(open(calib, encoding="utf-8"))
check(saved["tags"]["1"]["antenna_z"] == 0.65 and saved["tags"][str(ghost)] == dict(robot="GHOST", antenna_z=0.6), f"calibration.json に残る: {saved['tags']}")
live2 = L.Live(cfg, None, "TEST", calib_file=calib)
z2 = {t["id"]: t["antenna_z"] for t in live2.cfg["tags"]}
check(z2[1] == 0.65 and z2[ghost] == 0.6 and z2[2] == 0.45, "起動し直しても使う（入力しなかった Tag は設定ファイルのまま）")
check(live2.srv.tag_z[ghost] == 0.6, "測位（Server）も入力した高さで始まる")
check(os.path.exists(calib) and "tags" in saved and saved["version"] == 1, "保存の形式は version 1 のまま（古いファイルも読める）")
old = dict(saved); old.pop("tags")
json.dump(old, open(os.path.join(tmp, "old.json"), "w"))
live_old = L.Live(cfg, None, "TEST", calib_file=os.path.join(tmp, "old.json"))
check({t["id"]: t["antenna_z"] for t in live_old.cfg["tags"]}[1] == 0.60, "tags のない古い calibration.json でも起動できる")
# 別のリーグ
live2.switch_league("core-1")
z_c1 = {t["id"]: t["antenna_z"] for t in live2.cfg["tags"]}
check(z_c1[1] == 0.60 and ghost not in z_c1, "CoRE-1 には CoRE-2 で入れた高さは混ざらない")
live2.set_tags([dict(id=14, antenna_z=0.33)])
check(os.path.exists(os.path.join(tmp, "calibration.core-1.json")) and
      json.load(open(os.path.join(tmp, "calibration.core-1.json")))["tags"]["14"]["antenna_z"] == 0.33, "CoRE-1 の分は別のファイル")
live2.switch_league("core-2")
check({t["id"]: t["antenna_z"] for t in live2.cfg["tags"]}[1] == 0.65, "CoRE-2 に戻すと、CoRE-2 の高さ")
live2.feed(tag1, 1.0, addr=("10.42.0.11", 40001))
live2.switch_league("core-1")
check({r["id"]: r for r in live2.tags_state()["tags"]}[1]["ip"] == "10.42.0.11", "台帳（取得元）はリーグを切り替えても続く（同じ RPi だから）")
live2.switch_league("core-2")

# 戻す
live.tags_revert([1])
check(live.srv.tag_z[1] == 0.60 and live.srv.nodes[(P.NODE_TAG, 1)].ekf.z == 0.60, "設定ファイルにある Tag は、設定の高さに戻る")
check("1" not in json.load(open(calib, encoding="utf-8"))["tags"], "保存からも消える")
live.tags_revert([ghost])
check(ghost not in {t["id"] for t in live.cfg["tags"]} and ghost not in live.srv.tag_z and live.srv.nodes[(P.NODE_TAG, ghost)].ekf is None,
      "設定になかった Tag は、登録が消える（また未登録に戻る）")
check({r["id"]: r for r in live.tags_state()["tags"]}[ghost]["registered"] is False and not any(t["id"] == ghost for t in live.snapshot()["tags"]),
      "戻した Tag は、台帳には残り、未登録として出る")
live.set_tags([dict(id=7, antenna_z=0.5)])
live.tags_revert(None)
check(json.load(open(calib, encoding="utf-8"))["tags"] == {} and live.srv.tag_z[7] == 0.50, "ids なしですべて戻す")
check(raises(ValueError, live.tags_revert, "abc"), "ids がおかしければ断る")

# ---------------------------------------------------------------------------
print("[HTTP]")
httpd = ThreadingHTTPServer(("127.0.0.1", 0), L.make_handler(live))
httpd.daemon_threads = True
threading.Thread(target=httpd.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{httpd.server_address[1]}"


def get(path):
    with urllib.request.urlopen(base + path) as r:
        return r.status, json.loads(r.read())


def post(path, body, ctype="application/json"):
    req = urllib.request.Request(base + path, json.dumps(body).encode(), {"Content-Type": ctype}, method="POST")
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


s, j = get("/api/tags")
check(s == 200 and {"tags", "refs", "bad_sources", "t"} <= set(j) and any(r["id"] == 1 for r in j["tags"]), "GET /api/tags")
s, j = post("/api/calib/tags", dict(values=[dict(id=ghost, antenna_z=0.7, robot="RED 9")]))
check(s == 200 and j["ok"] and j["tags"][str(ghost)]["antenna_z"] == 0.7, f"POST /api/calib/tags: {s}")
check({r["id"]: r for r in get("/api/tags")[1]["tags"]}[ghost]["z"] == 0.7, "入れた高さが GET /api/tags に出る")
s, j = post("/api/calib/tags", dict(values=[dict(id=ghost, antenna_z=-1)]))
check(s == 400 and j["ok"] is False and "高さ" in j["error"], f"おかしな高さは 400: {j.get('error')}")
s, j = post("/api/calib/tags", dict(values=[dict(id=ghost, antenna_z=0.5)]), "text/plain")
check(s == 400, "application/json 以外は断る")
s, j = post("/api/calib/tags_revert", dict(ids=[ghost]))
check(s == 200 and j["ok"], "POST /api/calib/tags_revert")
s, j = post("/api/calib/tags_revert", dict(ids="abc"))
check(s == 400, "ids がおかしければ 400")
with urllib.request.urlopen(base + "/calibration") as r:
    page = r.read().decode()
check('data-tab="tags"' in page and 'id="tab-tags"' in page and "/api/tags" in page, "校正ページに Tag タブがある")
httpd.shutdown()

# ---------------------------------------------------------------------------
print("[本物の UDP ソケット]")
s0 = socket.socket()
s0.bind(("127.0.0.1", 0))
port = s0.getsockname()[1]
s0.close()
lu = L.Live(cfg, None, "TEST")
threading.Thread(target=L.udp_loop, args=(lu, "127.0.0.1", port), daemon=True).start()
time.sleep(0.3)
tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
tx.bind(("127.0.0.1", 0))
for _, b in log[:30]:
    tx.sendto(b, ("127.0.0.1", port))
tx.sendto(b"this is not a report", ("127.0.0.1", port))
time.sleep(0.5)
tr = {r["id"]: r for r in lu.tags_state()["tags"] + lu.tags_state()["refs"]}
seen = [r for r in lu.tags_state()["tags"] if r["ip"]]
check(seen and all(r["ip"] == "127.0.0.1" and r["port"] == tx.getsockname()[1] for r in seen),
      f"UDP で受けた報告の送り元（IP・ポート）が台帳に入る: {[(r['id'], r['ip'], r['port']) for r in seen]}")
check(lu.tags_state()["bad_sources"] == [dict(ip="127.0.0.1", count=1)], f"読めないパケットの送り元: {lu.tags_state()['bad_sources']}")

print()
print("OK" if fails == 0 else f"{fails} FAILED")
sys.exit(1 if fails else 0)
