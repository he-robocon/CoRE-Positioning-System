#!/usr/bin/env python3
"""配信（server/publish.py）のテスト。UDP・WebSocket・HTTP は自分の PC の中だけで確かめる（実機なし）
  python3 test_publish.py ../simulator/out/raw.log
"""
import json
import math
import os
import socket
import sys
import threading
import time
from http.server import ThreadingHTTPServer

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "examples"))
import live_server as L  # noqa: E402
import publish as PUB  # noqa: E402
import robots_client as RC  # noqa: E402

fails = 0


def check(c, msg):
    global fails
    print(("  ok   " if c else "  FAIL ") + msg)
    fails += 0 if c else 1


try:
    import jsonschema
    SCHEMA = json.load(open(os.path.join(HERE, "robots_frame.schema.json")))
except ImportError:
    jsonschema = None


def valid(frame):
    """スキーマに合うか（jsonschema がなければ、必須の項目だけの自前の検査）"""
    if jsonschema:
        try:
            jsonschema.validate(frame, SCHEMA)
            return True
        except jsonschema.ValidationError as e:
            print("   ", e.message)
            return False
    keys = {"schema", "seq", "t", "mode", "field", "system", "robots"}
    rk = {"id", "name", "team", "x", "y", "quality", "age_ms", "sigma_m", "rate_hz"}
    return keys <= set(frame) and all(rk <= set(r) for r in frame["robots"])


print("[品質の判定]")
ok_sys = dict(anchors_fresh=6, anchors_total=6)
row = dict(status="TRACKING", age=0.2, sigma=0.05, rate=5.0)
check(PUB.quality(row, ok_sys) == "ok", "追跡中で不確かさが小さく、レートも十分 → ok")
check(PUB.quality(dict(row, sigma=0.5), ok_sys) == "degraded", "不確かさが大きい → degraded")
check(PUB.quality(dict(row, rate=1.0), ok_sys) == "degraded", "更新が遅い → degraded")
check(PUB.quality(row, dict(anchors_fresh=2, anchors_total=4)) == "degraded", "受信できる Anchor が 3 台未満 → degraded")
check(PUB.quality(dict(row, age=1.5, status="STALE"), ok_sys) == "lost", "1 秒以上更新がない → lost")
check(PUB.quality(dict(status="NO DATA", age=None, sigma=None, rate=0.0), ok_sys) == "lost", "受信が一度もない → lost")
check(PUB.quality(dict(status="ACQUIRING", age=None, sigma=None, rate=0.0), ok_sys) == "acquiring", "受信はあるが位置がまだ → acquiring")
check(PUB.quality(row, ok_sys, dict(degraded_sigma_m=0.04)) == "degraded", "閾値は設定で変えられる")

print("[ログを流し込んでフレームを作る]")
cfg = yaml.safe_load(open(os.path.join(HERE, "..", "simulator", "config", "server.yaml"), encoding="utf-8"))
log = L.P.read_log(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "simulator", "out", "raw.log"))
live = L.Live(cfg, None, "TEST")
t0 = log[0][0]
last_k = -1
for t, b in log[: len(log) // 2]:
    live.now = (lambda tt=t - t0: tt)
    live.feed(b)
    k = int((t - t0) * 5)
    if k != last_k:
        live.sample()
        last_k = k
pub = PUB.Publisher(live.robots_state, cfg.get("distribution"), unix=lambda: 1700000000.0)
f1 = pub.step()
f2 = pub.step()
check(valid(f1), "フレームがスキーマに合う")
check(f2["seq"] == f1["seq"] + 1 and f1["t"] == 1700000000.0, "seq が 1 ずつ増える")
check(len(f1["robots"]) == 10 and f1["field"] == dict(w=12.0, h=8.0), "ロボット 10 台とフィールドの大きさ")
check(all(r["quality"] == "ok" for r in f1["robots"]), f"追跡中の 10 台はすべて ok: {[r['quality'] for r in f1['robots']]}")
check(all(r["x"] is not None and -1 < r["x"] < 13 and -1 < r["y"] < 9 for r in f1["robots"]), "位置がフィールドのあたり")
check(f1["system"]["anchors_fresh"] == 6 and f1["system"]["reference_online"], "Anchor 6 台・基準点オンライン")
check({r["team"] for r in f1["robots"]} == {"red", "blue"}, "チーム（red / blue）")
dg1 = PUB.encode_datagrams(f1)
check(len(json.dumps(f1)) < 6000 and len(dg1) <= 2 and all(len(d) <= PUB.MAX_DATAGRAM for d in dg1),
      f"10 台なら UDP は 2 つ以内に収まる（{len(dg1)} 個、{[len(d) for d in dg1]} byte）")
print("[速度・向き（進行方向）]")
check(all("heading_quality" in r and "speed_mps" in r for r in f1["robots"]), "全ロボットに速度・向きの項目がある（分からないときは null / unknown）")
mv = [r for r in f1["robots"] if r["heading_deg"] is not None]
check(len(mv) >= 5, f"動いているロボットには向きが出る（{len(mv)} / 10 台）")
check(all(-180 <= r["heading_deg"] <= 180 and r["heading_quality"] in ("moving", "held") and 0 <= r["speed_mps"] < 6 for r in mv),
      "向きは -180〜180°、速さは 0〜6 m/s")
check(all(abs(math.hypot(r["vx"], r["vy"]) - r["speed_mps"]) < 0.01 for r in mv), "速さ = 速度の大きさ")

print("[位置がまだ出ていないロボットの扱い]")
st = live.robots_state()
st["robots"][0].update(status="ACQUIRING", x=None, y=None, age=None, sigma=None)
st["robots"][1].update(status="STALE", age=3.0)
f = PUB.build_frame(st, 0, 0.0)
check(f["robots"][0]["quality"] == "acquiring" and f["robots"][0]["x"] is None, "acquiring は x, y が null")
check(f["robots"][1]["quality"] == "lost" and f["robots"][1]["x"] is not None and f["robots"][1]["age_ms"] == 3000,
      "lost は最後の位置と age_ms を持ち続ける")
check(valid(f), "それでもスキーマに合う")

print("[大きいフレームは UDP を分ける]")
big = dict(f1, robots=[dict(f1["robots"][k % 10], id=k, name=f"ROBOT NAME {k}") for k in range(60)])
dgs = PUB.encode_datagrams(big)
dec = [json.loads(d) for d in dgs]
check(len(dgs) > 1 and all(len(d) <= PUB.MAX_DATAGRAM for d in dgs), f"{len(dgs)} 個に分かれ、どれも {PUB.MAX_DATAGRAM} byte 以下")
check(all(d["parts"] == len(dgs) and d["seq"] == big["seq"] for d in dec) and [d["part"] for d in dec] == list(range(len(dgs))),
      "part と parts が付く（seq は同じ）")
check([r["id"] for d in dec for r in d["robots"]] == list(range(60)) and all(valid(d) for d in dec), "ロボットが抜けず・重ならず、各部分もスキーマに合う")
jp = dict(f1, robots=[dict(f1["robots"][0], name="赤 1")])
check(json.loads(PUB.encode_datagrams(jp)[0])["robots"][0]["name"] == "赤 1", "日本語の名前も UTF-8 のまま")

print("[UDP]")
rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
rx.bind(("127.0.0.1", 0))
rx.settimeout(2.0)
pub_u = PUB.Publisher(live.robots_state, None, [("127.0.0.1", rx.getsockname()[1])])
pub_u.step()
got = json.loads(rx.recv(65535))
parts = [got]
while len(parts) < got.get("parts", 1):      # 10 台は 2 つに分かれる（速度・向きの項目を足したため）。同じ seq の part を集める
    parts.append(json.loads(rx.recv(65535)))
got = dict(parts[0], robots=[r for d in sorted(parts, key=lambda d: d.get("part", 0)) for r in d["robots"]])
check(all(valid(d) for d in parts) and len(got["robots"]) == 10, f"UDP で届いたフレーム（{len(parts)} 個）がスキーマに合い、10 台そろう")
check(PUB.parse_target("239.255.47.101:47101") == ("239.255.47.101", 47101), "宛先 host:port の読み取り")
for bad in ["47101", "host:", "host:0", "host:99999", ":5"]:
    try:
        PUB.parse_target(bad)
        ok = False
    except ValueError:
        ok = True
    check(ok, f"おかしな宛先 {bad!r} は断る")
bad_udp = PUB.Publisher(live.robots_state, None, [("192.0.2.1", 9)])     # 届かない宛先でも例外にならない
try:
    bad_udp.step()
    ok = True
except Exception:
    ok = False
check(ok, "UDP の宛先に問題があっても配信は止まらない")

print("[WebSocket と HTTP]")
check(PUB.ws_accept_key("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=", "ハンドシェイクのキー（RFC 6455 の例）")
live.pub = None
httpd = ThreadingHTTPServer(("127.0.0.1", 0), L.make_handler(live))
httpd.daemon_threads = True
port = httpd.server_address[1]
threading.Thread(target=httpd.serve_forever, daemon=True).start()
host = f"127.0.0.1:{port}"
try:
    RC.get_http(host)
    ok = False
except Exception as e:
    ok = "503" in str(e)
check(ok, "配信を切っているとき /api/robots は 503")
live.pub = PUB.Publisher(live.robots_state, cfg.get("distribution"))
live.pub.step()
h = RC.get_http(host)
check(valid(h) and len(h["robots"]) == 10, "/api/robots でフレームが取れる")
check(live.snapshot()["api_version"] == 1, "/api/state に api_version")
th = live.pub.start()
it = RC.iter_ws(host, timeout=5.0)
w1, w2, w3 = next(it), next(it), next(it)
check(valid(w1) and w2["seq"] > w1["seq"] and w3["seq"] > w2["seq"], f"WebSocket でフレームが順に届く（seq {w1['seq']}, {w2['seq']}, {w3['seq']}）")
t_a = time.monotonic()
for _ in range(5):
    next(it)
rate = 5 / (time.monotonic() - t_a)
hz = float(cfg["distribution"]["hz"])
check(0.7 * hz < rate < 1.3 * hz, f"配信の周期は設定（{hz:g} Hz）どおり（{rate:.1f} Hz）")
it.close()
# 2 台が同時につないでも、どちらも届く
its = [RC.iter_ws(host, timeout=5.0) for _ in range(2)]
check(all(valid(next(i)) for i in its), "2 つのクライアントが同時につないでも届く")
for i in its:
    i.close()
# WebSocket でない GET /ws は 400
s = socket.create_connection(("127.0.0.1", port), timeout=3)
s.sendall(b"GET /ws HTTP/1.1\r\nHost: x\r\n\r\n")
check(b" 400 " in s.recv(200).split(b"\r\n")[0], "WebSocket の要求でない GET /ws は 400")
s.close()
httpd.shutdown()

print(f"\n{'OK' if not fails else 'NG'}: {fails} 件失敗")
sys.exit(1 if fails else 0)
