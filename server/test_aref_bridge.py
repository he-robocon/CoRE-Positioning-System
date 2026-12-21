#!/usr/bin/env python3
"""審判システムへの橋渡し（server/aref_bridge.py）のテスト。実機・審判システムなしで、自分の PC の中だけで確かめる
  python3 test_aref_bridge.py ../simulator/out/raw.log

確かめること:
  1. 変換: 配信 API のフレーム → position/raw の positions（ID の対応・送らないもの・theta を付けない・丸め）
  2. UDP のフレームの組み立て（大きくて分けて送られたもの）
  3. MQTT の送信の形（QoS 0・retain なし・購読しない）
  4. 一方的に送るだけ: ブローカーに送るのは CONNECT / PUBLISH(position/raw) / PINGREQ / DISCONNECT だけ
  5. 審判システム側が止まっても、遅くても、測位側（配信を出す側）に影響しない。戻ったらつなぎ直す
  6. 本物の mosquitto で、position/raw にこちらの位置が届く（mosquitto が入っていれば）
"""
import json
import math
import os
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import aref_bridge as B  # noqa: E402
import live_server as L  # noqa: E402
import publish as PUB  # noqa: E402

fails = 0


def check(c, msg):
    global fails
    print(("  ok   " if c else "  FAIL ") + msg)
    fails += 0 if c else 1


def wait_for(cond, timeout=5.0, step=0.02):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(step)
    return cond()


def free_port(kind=socket.SOCK_STREAM):
    s = socket.socket(socket.AF_INET, kind)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def robot(i, name, x=1.0, y=2.0, quality="ok", age=100, **kw):
    r = dict(id=i, name=name, team="red" if name.startswith("RED") else "blue" if name.startswith("BLUE") else "neutral",
             x=x, y=y, quality=quality, age_ms=age, sigma_m=0.04, rate_hz=20.0,
             vx=0.5, vy=0.1, speed_mps=0.51, heading_deg=11.3, heading_sigma_deg=3.0, heading_quality="moving")
    r.update(kw)
    return r


def frame(robots, seq=1, mode="LIVE", t=1764300000.123):
    return dict(schema=1, seq=seq, t=t, mode=mode, field=dict(w=12.0, h=8.0),
                system=dict(anchors_fresh=4, anchors_total=4, reference_online=True, output_lag_s=0.3), robots=robots)


# ---------------------------------------------------------------------------
print("[ID の対応（ロボット名 → 審判システムの AllianceID）]")
check(B.alliance_id("RED 1") == "Red1" and B.alliance_id("BLUE 7") == "Blue7", "RED 1 → Red1、BLUE 7 → Blue7")
check(B.alliance_id("red 3") == "Red3" and B.alliance_id("Blue  2") == "Blue2", "大文字小文字・空白の数は気にしない")
check(B.alliance_id("RED BASE") == "RedBase" and B.alliance_id("BLUE BASE") == "BlueBase", "RED BASE → RedBase（陣地）")
check(B.alliance_id("RED 8") is None and B.alliance_id("RED 0") is None, "審判システムに無い番号（0 と 8 以上）は対応させない")
check(B.alliance_id("TAG 3") is None and B.alliance_id("") is None and B.alliance_id(None) is None, "チームの分からない名前は対応させない")

print("[変換: フレーム → positions]")
fr = frame([
    robot(1, "RED 1", x=2.29149, y=5.73051),
    robot(2, "RED 2", quality="degraded"),
    robot(3, "RED 3", quality="lost", x=3.0, y=3.0, age=2500),
    robot(4, "RED 4", quality="acquiring", x=None, y=None, age=None),
    robot(8, "BLUE 1", x=10.0, y=1.5),
    robot(20, "SPARE", x=5.0, y=5.0),
])
pos = B.to_positions(fr)
ids = [p["id"] for p in pos]
check(ids == ["Red1", "Red2", "Blue1"], f"追跡中（ok・degraded）だけ送る。lost・acquiring・名前の対応がないものは送らない: {ids}")
check(pos[0] == {"id": "Red1", "x": 2.291, "y": 5.731}, f"x, y は mm まで（3 桁）。{pos[0]}")
check(all(set(p) == {"id", "x", "y"} for p in pos), "theta（機体の向き）は付けない。進行方向は機体の向きではないので")
check([p["id"] for p in B.to_positions(fr, send_degraded=False)] == ["Red1", "Blue1"], "degraded を送らない設定にもできる")
check(B.to_positions(fr, id_map={20: "Red5"})[-1] == {"id": "Red5", "x": 5.0, "y": 5.0}, "ID の対応を設定で足せる（Tag の ID → AllianceID）")
check([p["id"] for p in B.to_positions(fr, id_map={1: "Blue5"})][0] == "Blue5", "設定の対応は名前からの対応より優先")
dup = frame([robot(1, "RED 1", x=1.0, y=1.0, quality="degraded", age=50), robot(11, "RED 1", x=9.0, y=9.0, quality="ok", age=300)])
slots_t = {"Red1": ("TKG", ""), "Blue1": ("ABC", "")}
ids_fr = frame([robot(1, "TKG", quality="lost"), robot(2, "ABC"), robot(3, "ZZZ"), robot(4, "RED 1")])
check(B.sortie_tag_ids(ids_fr, None, slots_t, "team") == [1, 2], "出撃中の Tag の ID: チームコードが同じものだけ（追跡が途切れた Tag も含む）")
check(B.sortie_tag_ids(ids_fr, {3: "Red1"}, slots_t, "team") == [1, 2, 3], "ID の対応（id_map）で出撃枠に当たる Tag も含む")
check(B.sortie_tag_ids(ids_fr, None, slots_t, "slot") == [4], "match=slot ではロボット名 RED 1 → Red1 で決める")
check(B.sortie_tag_map(ids_fr, {3: "Red1"}, slots_t, "team").get(3) == "Red1", "Tag の ID → 出撃枠の対応（画面で HP を Tag に結びつける）")
_gs = B.game_summary({"teamStatus": [{"allianceId": "Red", "victoryPoints": 3, "resourcePoints": 50}],
                      "robotStatus": [{"allianceId": "Red1", "currentHp": 80, "maxHp": 100, "isAlive": True},
                                      {"allianceId": "Red2", "currentHp": 1.7976931348623157e308, "maxHp": 1.7976931348623157e308}],
                      "remainingTime": 120, "isPaused": False})
check(_gs["teams"]["red"]["vp"] == 3 and _gs["robots"]["Red1"]["hp"] == 80 and _gs["remaining_s"] == 120, "試合の情報: 得点・HP・残り時間を読む")
check(_gs["robots"]["Red2"]["hp"] is None, "試合の情報: 未使用枠の無効な HP（Number.MAX_VALUE）は None")
check(B.to_positions(dup) == [{"id": "Red1", "x": 9.0, "y": 9.0}], "同じ ID に 2 台が当たったら、品質の良いほうを 1 つだけ送る")
check(B.to_positions(frame([])) == [] and B.to_positions(frame([robot(1, "RED 1", quality="lost")])) == [],
      "送れるものがなければ空（送らない）")
check(B.to_positions(frame([robot(1, "RED 1", x=float("nan"))])) == [], "x が nan のものは送らない（審判システムも捨てる）")

print("[payload]")
payload = json.loads(B.build_payload(pos, fr["t"]))
check(set(payload) == {"positions", "timestamp"} and payload["positions"] == pos, "positions と timestamp だけ")
check(payload["timestamp"] == "2025-11-28T03:20:00.123Z", f"timestamp は UTC の ISO8601（フレームの t から）: {payload['timestamp']}")
check(b" " not in B.build_payload(pos, fr["t"]), "余計な空白を入れない（短くする）")

# ---------------------------------------------------------------------------
print("[UDP のフレームの組み立て]")
A = B.FrameAssembler()
small = frame([robot(1, "RED 1")], seq=7)
check(A.feed(json.dumps(small).encode()) == small, "分けていないフレームはそのまま返す")
big = frame([robot(k, f"RED {k % 7 + 1}" if k < 7 else f"BLUE {k % 7 + 1}", x=float(k), y=1.0) for k in range(1, 15)], seq=8)
dgs = PUB.encode_datagrams(dict(big, robots=[dict(big["robots"][k % 14], id=k + 1, name=f"ROBOT NAME NUMBER {k + 1}") for k in range(60)]))
check(len(dgs) >= 2, f"大きいフレームは分かれて送られる（{len(dgs)} 個）")
got = None
for d in dgs:
    got = A.feed(d) or got
check(got is not None and len(got["robots"]) == 60 and got["seq"] == 8 and "part" not in got, "同じ seq の part を集めて 1 つにする（60 台）")
A2 = B.FrameAssembler()
res = [A2.feed(d) for d in dgs[:-1]]
check(all(r is None for r in res), "一部が欠けたフレームは返さない（捨てる）")
check(A2.feed(b"not json") is None and A2.feed(b"[1,2]") is None and A2.feed(b"{}") is None, "壊れたデータ・形の違うデータは捨てる（落ちない）")
for k in range(10, 30):
    A2.feed(json.dumps(dict(seq=k, part=0, parts=2, robots=[])).encode())
check(len(A2.pending) <= 6, f"欠けたままのものを溜め込まない（{len(A2.pending)} 件）")

# ---------------------------------------------------------------------------
print("[MQTT の送信の形（MQTT 3.1.1）]")
check(B.mqtt_connect(b"cid", 30) == bytes([0x10, 15, 0, 4]) + b"MQTT" + bytes([4, 2, 0, 30, 0, 3]) + b"cid",
      "CONNECT: clean session・keepalive・client id。ユーザー名・パスワード・will は無し")
pk = B.mqtt_publish("position/raw", b"x" * 5)
check(pk == bytes([0x30, 2 + 12 + 5]) + (12).to_bytes(2, "big") + b"position/raw" + b"xxxxx", "PUBLISH: QoS 0・retain なし・DUP なし（先頭 0x30）")
long = B.mqtt_publish("position/raw", b"y" * 300)
check(long[0] == 0x30 and long[1] == (2 + 12 + 300) % 128 | 0x80 and long[2] == (2 + 12 + 300) // 128, "長さが 127 を超えても正しく符号化する")
check(B.mqtt_pingreq() == b"\xc0\x00" and B.mqtt_disconnect() == b"\xe0\x00", "PINGREQ・DISCONNECT")
check(B.mqtt_connect(b"c", 30)[0] == 0x10 and all(not (B.mqtt_publish("t", b"")[0] & 0x01) for _ in [0]), "retain ビットが立たない")


# ---------------------------------------------------------------------------
class FakeBroker(threading.Thread):
    """審判系ブローカーのまね。受け取ったパケットを全部記録する。
    mode: "ok"（CONNACK を返す）/ "refuse"（つないですぐ閉じる）/ "blackhole"（つながるが返事をしない）"""

    def __init__(self, port=0, mode="ok"):
        super().__init__(daemon=True)
        self.mode = mode
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", port))
        self.srv.listen(8)
        self.port = self.srv.getsockname()[1]
        self.packets = []        # (type, flags, body)
        self.subs = []           # 購読されたトピック
        self.subscribers = []
        self.conns = 0
        self.stop_flag = False
        self.kick = threading.Event()
        self.start()

    def run(self):
        self.srv.settimeout(0.1)
        while not self.stop_flag:
            try:
                c, _ = self.srv.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            self.conns += 1
            threading.Thread(target=self.serve, args=(c,), daemon=True).start()

    def serve(self, c):
        if self.mode == "refuse":
            c.close()
            return
        c.settimeout(0.1)
        buf = b""
        while not self.stop_flag:
            if self.kick.is_set():
                self.kick.clear()
                c.close()
                return
            try:
                d = c.recv(65536)
            except socket.timeout:
                continue
            except OSError:
                return
            if not d:
                return
            buf += d
            while len(buf) >= 2:
                n, k, mul = 0, 1, 1
                while True:
                    if len(buf) <= k:
                        break
                    b = buf[k]
                    n += (b & 127) * mul
                    mul *= 128
                    k += 1
                    if not b & 128:
                        break
                if len(buf) < k + n:
                    break
                self.packets.append((buf[0] >> 4, buf[0] & 15, buf[k:k + n]))
                if buf[0] >> 4 == 1 and self.mode == "ok":
                    c.sendall(b"\x20\x02\x00\x00")
                if buf[0] >> 4 == 12:
                    c.sendall(b"\xd0\x00")
                if buf[0] >> 4 == 8 and self.mode == "ok":         # SUBSCRIBE: 購読を覚えて SUBACK を返す
                    body = buf[k:k + n]
                    tl = int.from_bytes(body[2:4], "big")
                    self.subs.append(body[4:4 + tl].decode())
                    self.subscribers.append(c)
                    c.sendall(b"\x90\x03" + body[:2] + b"\x00")
                buf = buf[k + n:]

    def deliver(self, topic, obj, qos=0):
        """購読している相手へ PUBLISH を送る（審判システムの game/playerView のまね）"""
        body = B._utf8(topic.encode()) + (b"\x00\x01" if qos else b"") + json.dumps(obj).encode()
        pkt = bytes([0x30 | (qos << 1)]) + B._varint(len(body)) + body
        for c in list(self.subscribers):
            try:
                c.sendall(pkt)
            except OSError:
                pass

    def published(self):
        out = []
        for t, fl, body in self.packets:
            if t == 3:
                tl = int.from_bytes(body[:2], "big")
                out.append((body[2:2 + tl].decode(), fl, json.loads(body[2 + tl:])))
        return out

    def close(self):
        self.stop_flag = True
        self.srv.close()


def udp_to(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    return lambda frame_: [s.sendto(d, ("127.0.0.1", port)) for d in PUB.encode_datagrams(frame_)]


def start_bridge(udp_port, broker_port, rate=50.0, **kw):
    """橋渡しを別スレッドで動かす（本番は別プロセス。ここでは中の動きを見るためスレッド）"""
    sock = B.open_udp_listener(f"127.0.0.1:{udp_port}")
    pubr = B.MqttPublisher("127.0.0.1", broker_port, "test-bridge", keepalive=30, connect_timeout=0.5, send_timeout=0.5,
                           backoff=(0.1, 0.2, 0.3))
    br = B.Bridge(sock, pubr, rate_hz=rate, **kw)
    stop = threading.Event()
    th = threading.Thread(target=br.run, args=(stop,), daemon=True)
    th.start()
    return br, pubr, stop, th


# ---------------------------------------------------------------------------
print("[一方的に送るだけ]")
broker = FakeBroker()
up = free_port(socket.SOCK_DGRAM)
br, pubr, stop, th = start_bridge(up, broker.port)
send = udp_to(up)
for k in range(30):
    send(frame([robot(1, "RED 1", x=1.0 + k * 0.01), robot(8, "BLUE 1")], seq=k))
    time.sleep(0.02)
wait_for(lambda: len(broker.published()) >= 10)
stop.set()
th.join(3)
pubr.close()
time.sleep(0.2)
types = {t for t, _, _ in broker.packets}
check(types <= {1, 3, 12, 14}, f"ブローカーへ送ったのは CONNECT・PUBLISH・PINGREQ・DISCONNECT だけ（種類 {sorted(types)}。SUBSCRIBE=8 は無い）")
pubs = broker.published()
check(len(pubs) >= 10, f"position が届いた（{len(pubs)} 件）")
check(all(t == "position/raw" for t, _, _ in pubs), "トピックは position/raw だけ")
check(all(fl == 0 for _, fl, _ in pubs), "QoS 0・retain なし・DUP なし")
check(all([p["id"] for p in m["positions"]] == ["Red1", "Blue1"] and "theta" not in m["positions"][0] for _, _, m in pubs),
      "中身は Red1・Blue1 の位置だけ（theta なし）")
check(broker.packets[0][0] == 1 and broker.packets[-1][0] == 14, "つなぐときに CONNECT、止めるときに DISCONNECT で礼儀正しく閉じる")
check(broker.conns == 1, f"つなぎっぱなし（接続 {broker.conns} 回）")
broker.close()

print("[送る周期（受け取りは速くても、審判システムへは決めた周期まで）]")
broker = FakeBroker()
up = free_port(socket.SOCK_DGRAM)
br, pubr, stop, th = start_bridge(up, broker.port, rate=10.0)
send = udp_to(up)
t0 = time.time()
k = 0
while time.time() - t0 < 2.0:                 # 100Hz で 2 秒送る
    send(frame([robot(1, "RED 1")], seq=k))
    k += 1
    time.sleep(0.01)
time.sleep(0.2)
stop.set()
th.join(3)
n = len(broker.published())
check(14 <= n <= 24, f"2 秒間に {k} フレーム受けて、送ったのは {n} 件（10Hz なら約 20 件）")
broker.close()
pubr.close()

print("[配信が止まったら送るのも止める（審判システムの 3 秒失効に任せる）]")
broker = FakeBroker()
up = free_port(socket.SOCK_DGRAM)
br, pubr, stop, th = start_bridge(up, broker.port, rate=50.0)
send = udp_to(up)
send(frame([robot(1, "RED 1")], seq=1))
wait_for(lambda: len(broker.published()) >= 1)
time.sleep(0.5)
n1 = len(broker.published())
time.sleep(0.5)
check(len(broker.published()) == n1 and n1 >= 1, f"新しいフレームが来ない間は送り直さない（{n1} 件のまま）")
send(frame([robot(1, "RED 1", quality="lost")], seq=2))
send(frame([], seq=3))
time.sleep(0.3)
check(len(broker.published()) == n1, "送れるものが 1 つもないフレームは送らない")
send(frame([robot(1, "RED 1")], seq=4, mode="REPLAY x2"))
wait_for(lambda: len(broker.published()) > n1)
check(len(broker.published()) == n1 + 1, "既定では REPLAY のフレームも送る")
stop.set()
th.join(3)
broker.close()
pubr.close()
broker = FakeBroker()
up = free_port(socket.SOCK_DGRAM)
br, pubr, stop, th = start_bridge(up, broker.port, rate=50.0, live_only=True)
send = udp_to(up)
send(frame([robot(1, "RED 1")], seq=1, mode="REPLAY x2"))
time.sleep(0.3)
send(frame([robot(1, "RED 1")], seq=2, mode="LIVE"))
wait_for(lambda: len(broker.published()) >= 1)
time.sleep(0.2)
check(len(broker.published()) == 1, "live_only のときは LIVE のフレームだけ送る（ログの再生を本番の審判システムへ流さない）")
stop.set()
th.join(3)
broker.close()
pubr.close()

# ---------------------------------------------------------------------------
print("[審判システム側が止まっていても、測位側に影響しない]")
up = free_port(socket.SOCK_DGRAM)
dead_port = free_port()                           # 誰も待っていないポート（接続拒否）
br, pubr, stop, th = start_bridge(up, dead_port, rate=50.0)
send = udp_to(up)
t0 = time.time()
slow = 0
for k in range(100):
    t1 = time.time()
    send(frame([robot(1, "RED 1")], seq=k))      # 測位側が UDP を送る
    slow = max(slow, time.time() - t1)
    time.sleep(0.01)
check(slow < 0.05, f"UDP を送る側は待たされない（最大 {slow * 1000:.1f} ms）")
check(th.is_alive() and pubr.dropped > 0 and pubr.sent == 0, f"橋渡しは動き続け、送れない分は捨てる（捨てた {pubr.dropped} 件）")
check(pubr.connect_failures >= 2 and pubr.connect_failures < 40, f"つなぎ直しは間隔を空けて試す（{pubr.connect_failures} 回）")
stop.set()
th.join(3)
check(not th.is_alive(), "止められる")
pubr.close()

print("[審判システムが後から起動したら、つながる]")
port = free_port()
up = free_port(socket.SOCK_DGRAM)
br, pubr, stop, th = start_bridge(up, port, rate=50.0)
send = udp_to(up)
for k in range(30):
    send(frame([robot(1, "RED 1")], seq=k))
    time.sleep(0.01)
broker = FakeBroker(port)                         # ここで審判システムが起動した
for k in range(100, 160):
    send(frame([robot(1, "RED 1")], seq=k))
    time.sleep(0.02)
check(len(broker.published()) >= 5, f"起動したあとの位置が届く（{len(broker.published())} 件）")
check(pubr.sent >= 5 and pubr.dropped >= 1, f"起動前の分は捨てた（捨てた {pubr.dropped} 件。あとから溜めて送ったりしない）")
before = len(broker.published())
broker.kick.set()                                 # ブローカーが接続を切った
time.sleep(0.3)
for k in range(200, 260):
    send(frame([robot(1, "RED 1")], seq=k))
    time.sleep(0.02)
check(len(broker.published()) > before + 5 and broker.conns >= 2, f"切れたらつなぎ直して送り続ける（接続 {broker.conns} 回）")
stop.set()
th.join(3)
broker.close()
pubr.close()

print("[つながるが返事をしないブローカーでも、固まらない]")
broker = FakeBroker(mode="blackhole")
up = free_port(socket.SOCK_DGRAM)
br, pubr, stop, th = start_bridge(up, broker.port, rate=50.0)
send = udp_to(up)
t0 = time.time()
for k in range(40):
    send(frame([robot(1, "RED 1")], seq=k))
    time.sleep(0.02)
check(th.is_alive() and pubr.sent == 0, "CONNACK が来なくても橋渡しは動き続ける")
stop.set()
th.join(3)
check(not th.is_alive() and time.time() - t0 < 4, f"止めるときも待たされない（{time.time() - t0:.1f} 秒）")
broker.close()
pubr.close()

print("[起動前の検査]")
check(B.parse_id_map(["3=Red3", "12=BlueBase"]) == {3: "Red3", 12: "BlueBase"}, "--id-map 3=Red3")
for bad in (["x=Red1"], ["3=Nobody"], ["3"], ["3=Red1", "4=Red1"]):
    try:
        B.parse_id_map(bad)
        check(False, f"不正な指定を受け付けた: {bad}")
    except ValueError as e:
        check(True, f"不正な指定は起動前に断る: {bad} → {e}")
check(B.parse_hostport("192.168.3.100") == ("192.168.3.100", 1883) and B.parse_hostport("h:1884") == ("h", 1884), "ブローカーの指定は host か host:port（既定 1883）")

# ---------------------------------------------------------------------------
print("[本物の測位サーバのフレームで]")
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
real = PUB.Publisher(live.robots_state, cfg.get("distribution"), unix=lambda: 1700000000.0).step()
broker = FakeBroker()
up = free_port(socket.SOCK_DGRAM)
br, pubr, stop, th = start_bridge(up, broker.port, rate=50.0)
udp_to(up)(real)
wait_for(lambda: len(broker.published()) >= 1)
stop.set()
th.join(3)
pubr.close()
m = broker.published()[0][2] if broker.published() else {"positions": []}
check(len(m["positions"]) == 10, f"ロボット 10 台の位置が position/raw に出る: {[p['id'] for p in m['positions']]}")
names = [r["name"] for r in real["robots"]]
check({p["id"] for p in m["positions"]} == {n.title().replace(" ", "") for n in names} and len(names) == 10,
      f"サーバ設定のロボット名（{', '.join(names)}）が、そのまま Red1〜・Blue1〜 になる")
check(all(-1 < p["x"] < 13 and -1 < p["y"] < 9 for p in m["positions"]), "位置がフィールドのあたり（座標系は配信 API と同じ。変換なし）")
broker.close()

# ---------------------------------------------------------------------------
print("[ダミー（--dummy）: 測位サーバなしで、動くロボットの位置を作る]")
D = B.DummyFrames(robots_per_team=5, field=(12.0, 8.0))
f0, f1_ = D.frame(100.0), D.frame(100.05)
check(f0["schema"] == 1 and f0["mode"] == "DUMMY" and f0["field"] == {"w": 12.0, "h": 8.0} and f1_["seq"] == f0["seq"] + 1,
      "配信 API と同じ形のフレーム（schema 1・field・seq。mode は DUMMY で本物と区別できる）")
need = {"id", "name", "team", "x", "y", "quality", "age_ms", "sigma_m", "rate_hz", "vx", "vy", "speed_mps", "heading_deg", "heading_quality"}
check(len(f0["robots"]) == 10 and all(need <= set(r) for r in f0["robots"]), "赤 5 台・青 5 台、配信 API の項目がそろっている")
check([p["id"] for p in B.to_positions(f0)] == [f"Red{i}" for i in range(1, 6)] + [f"Blue{i}" for i in range(1, 6)],
      "本物と同じ変換を通って Red1〜5・Blue1〜5 になる")
inside = all(0 < r["x"] < 12 and 0 < r["y"] < 8 for k in range(0, 600, 7) for r in D.frame(k * 0.5)["robots"])
check(inside, "5 分間ずっとフィールドの中にいる")
moved = [abs(a["x"] - b["x"]) + abs(a["y"] - b["y"]) for a, b in zip(D.frame(10.0)["robots"], D.frame(11.0)["robots"])]
check(all(0.1 < m < 1.5 for m in moved), f"1 秒で動く距離がロボットらしい（{min(moved):.2f}〜{max(moved):.2f} m）")
gm, g0, gp = D.frame(49.9)["robots"], D.frame(50.0)["robots"], D.frame(50.1)["robots"]
check(all(abs((p_["x"] - m_["x"]) / 0.2 - a["vx"]) < 0.03 and abs((p_["y"] - m_["y"]) / 0.2 - a["vy"]) < 0.03 for m_, a, p_ in zip(gm, g0, gp)),
      "速度が位置の動きと合っている（前後 0.1 秒の位置の差と同じ）")
check(all(abs(math.hypot(r["vx"], r["vy"]) - r["speed_mps"]) < 2e-3 for r in g0), "速さ = 速度の大きさ")
a1, a2 = B.DummyFrames(robots_per_team=3).frame(42.0), B.DummyFrames(robots_per_team=3).frame(42.0)
check([(r["x"], r["y"]) for r in a1["robots"]] == [(r["x"], r["y"]) for r in a2["robots"]], "同じ時刻なら同じ位置（乱数なし。見比べやすい）")
check(len(B.DummyFrames(robots_per_team=7).frame(0.0)["robots"]) == 14, "1 チーム 7 台まで（CoRE-1）")
for bad in (0, 8):
    try:
        B.DummyFrames(robots_per_team=bad)
        check(False, f"台数 {bad} を受け付けた")
    except ValueError:
        check(True, f"台数 {bad} は断る（1〜7）")
Dd = B.DummyFrames(robots_per_team=2, dropout_s=5.0)
st = [Dd.frame(t)["robots"][0]["quality"] for t in (1.0, 4.0, 11.0, 14.0, 16.0)]
check(st == ["ok", "ok", "lost", "lost", "ok"], f"--dummy-dropout 5: RED 1 が周期的に lost になる（審判システムの 3 秒失効の確認用）: {st}")
lost_pos = [B.to_positions(Dd.frame(t)) for t in (11.0, 14.0)]
check(all("Red1" not in [p["id"] for p in ps] and "Red2" in [p["id"] for p in ps] for ps in lost_pos), "lost の間は Red1 だけ送られない")

print("[ダミーを審判システム（偽ブローカー）へ]")
broker = FakeBroker()
pubr = B.MqttPublisher("127.0.0.1", broker.port, "test-dummy", keepalive=30, connect_timeout=0.5, send_timeout=0.5, backoff=(0.1,))
br = B.Bridge(None, pubr, rate_hz=20.0, dummy=B.DummyFrames(robots_per_team=3))
stop = threading.Event()
th = threading.Thread(target=br.run, args=(stop,), daemon=True)
th.start()
wait_for(lambda: len(broker.published()) >= 8)
stop.set()
th.join(3)
pubr.close()
pb = broker.published()
check(len(pb) >= 8 and all(t == "position/raw" and fl == 0 for t, fl, _ in pb), f"UDP の入力なしで position/raw に届く（{len(pb)} 件）")
check(all([p["id"] for p in m["positions"]] == ["Red1", "Red2", "Red3", "Blue1", "Blue2", "Blue3"] for _, _, m in pb), "中身は 6 台の位置")
check(pb[0][2]["positions"] != pb[-1][2]["positions"], "位置が動いている")
check({t for t, _, _ in broker.packets} <= {1, 3, 12, 14}, "ダミーでも送るだけ（購読しない）")
broker.close()

print("[ダミーのコマンド]")
r = subprocess.run([sys.executable, os.path.join(HERE, "aref_bridge.py"), "--dummy", "--live-only"], capture_output=True, text=True, timeout=10)
check(r.returncode == 2 and "dummy" in r.stderr.lower(), "--dummy と --live-only は一緒に使えない（ダミーを本番に流さない）")
r = subprocess.run([sys.executable, os.path.join(HERE, "aref_bridge.py"), "--dummy", "--dummy-robots", "9"], capture_output=True, text=True, timeout=10)
check(r.returncode == 2, "--dummy-robots は 1〜7")
proc = subprocess.Popen([sys.executable, os.path.join(HERE, "aref_bridge.py"), "--dummy", "--dry-run", "--publish", "raw", "--rate", "20", "--stats-every", "0"],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
time.sleep(1.0)
proc.send_signal(2)
out, err = proc.communicate(timeout=5)
lines = out.strip().splitlines()
check(proc.returncode == 0 and len(lines) >= 5 and len(json.loads(lines[0])["positions"]) == 10, f"--dummy --dry-run は、UDP も ブローカーもなしで 10 台分を出す（{len(lines)} 行）")
check("DUMMY" in err, "起動時に「ダミーのデータを送っている」と大きく知らせる")

# ---------------------------------------------------------------------------
print("[別プロセス（コマンド）として]")
broker = FakeBroker()
up = free_port(socket.SOCK_DGRAM)
proc = subprocess.Popen([sys.executable, os.path.join(HERE, "aref_bridge.py"), "--udp", str(up), "--mqtt", f"127.0.0.1:{broker.port}",
                         "--select", "all", "--publish", "raw", "--rate", "20", "--stats-every", "0"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
send = udp_to(up)
for k in range(40):
    send(frame([robot(1, "RED 1")], seq=k))
    time.sleep(0.03)
check(len(broker.published()) >= 5, f"コマンドとして起動して送れる（{len(broker.published())} 件）")
proc.send_signal(2)                               # Ctrl-C
try:
    out, _ = proc.communicate(timeout=5)
except subprocess.TimeoutExpired:
    proc.kill()
    out, _ = proc.communicate()
check(proc.returncode == 0, f"Ctrl-C できれいに終わる（終了コード {proc.returncode}）")
check(any(t == 14 for t, _, _ in broker.packets), "終わるときに DISCONNECT を送る")
broker.close()
r = subprocess.run([sys.executable, os.path.join(HERE, "aref_bridge.py"), "--udp", "47101", "--id-map", "3=Nobody"], capture_output=True, text=True, timeout=10)
check(r.returncode == 2 and "Nobody" in r.stderr, f"不正な設定は起動せず終了コード 2: {r.stderr.strip()[:80]}")

print("[--dry-run（ブローカーなしで、送る内容を見る）]")
up = free_port(socket.SOCK_DGRAM)
proc = subprocess.Popen([sys.executable, os.path.join(HERE, "aref_bridge.py"), "--udp", str(up), "--dry-run", "--publish", "raw", "--rate", "20", "--stats-every", "0"],
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
send = udp_to(up)
for k in range(30):
    send(frame([robot(1, "RED 1")], seq=k))
    time.sleep(0.03)
proc.send_signal(2)
out = proc.communicate(timeout=5)[0].strip().splitlines()
check(len(out) >= 5 and json.loads(out[0])["positions"][0]["id"] == "Red1" and proc.returncode == 0,
      f"標準出力に position/raw の中身が 1 行 1 件で出る（{len(out)} 行）")

# ---------------------------------------------------------------------------
print("[出撃したロボットだけ送る: 枠の読み取りと対応づけ（game/playerView → 出撃枠）]")
PV = {"gamePhase": "Standby", "robotStatus": [
    {"allianceId": "Red1", "teamName": "TKG", "NodeType": "Attacker"},
    {"allianceId": "Red2", "teamName": "KSU", "NodeType": "Attacker"},
    {"allianceId": "Red3", "teamName": "KSU", "NodeType": "Builder"},
    {"allianceId": "Blue1", "teamName": "MINATO-ALBUS", "NodeType": "Attacker"},
    {"allianceId": "RedBase", "teamName": "TKG", "NodeType": "Base"},
    {"allianceId": "", "teamName": "X", "NodeType": "None"},                 # 枠なし（未設定）は無視
    {"allianceId": "Green9", "teamName": "Y", "NodeType": "Attacker"}]}      # 知らない枠は無視
SL = B.sortie_slots(PV)
check(set(SL) == {"Red1", "Red2", "Red3", "Blue1", "RedBase"}, f"出撃枠を読む（{sorted(SL)}。空・知らない枠は無視）")
check(B.sortie_slots({}) == {} and B.sortie_slots({"robotStatus": [1, None, "x"]}) == {}, "壊れた中身でも落ちない")
check(B.team_slot("TKG", SL) == "Red1" and B.team_slot(" tkg ", SL) == "Red1", "ロボット名がチームコードと同じ枠（大文字小文字・空白は無視）")
check(B.team_slot("MINATO-ALBUS", SL) == "Blue1", "ハイフンのあるチームコード")
check(B.team_slot("KSU", SL) is None, "同じチームが 2 つの枠にいてチームコードだけでは決められないときは、送らない")
check(B.team_slot("KSU/Builder", SL) == "Red3" and B.team_slot("ksu/attacker", SL) == "Red2", "チームコード/ノード種別 なら決まる")
check(B.team_slot("RED 1", SL) is None and B.team_slot(None, SL) is None and B.team_slot("", SL) is None, "枠の名前（RED 1）や空は、チームコードとは見なさない")

fr = frame([robot(1, "TKG", x=1.0), robot(2, "KSU/Builder", x=2.0), robot(3, "NOT-SORTIED", x=3.0), robot(4, "MINATO-ALBUS", x=4.0)])
pos = B.to_positions(fr, slots=SL, match="team")
check(sorted(p["id"] for p in pos) == ["Blue1", "Red1", "Red3"], f"出撃しているチームの Tag だけ送る（{[p['id'] for p in pos]}）")
check(all(set(p) == {"id", "x", "y"} for p in pos), "x・y だけ（theta なし）")
pos = B.to_positions(frame([robot(1, "TKG"), robot(2, "TKG", x=5.0, age=10)]), slots={"Red1": ("TKG", "")}, match="team")
check(len(pos) == 1 and pos[0]["x"] == 5.0, "同じ枠に 2 台なら、新しいほうを 1 つ")
pos = B.to_positions(frame([robot(1, "RED 1"), robot(8, "BLUE 1")]), slots={"Red1": ("TKG", "")}, match="slot")
check([p["id"] for p in pos] == ["Red1"], "match=slot: ロボット名 RED 1 → Red1 のうち、出撃している枠だけ")
pos = B.to_positions(frame([robot(7, "whatever")]), id_map={7: "Blue1"}, slots=SL, match="team")
check([p["id"] for p in pos] == ["Blue1"], "--id-map で決めた Tag は、チームコードがなくても送る（出撃していれば）")
pos = B.to_positions(frame([robot(7, "whatever")]), id_map={7: "Blue5"}, slots=SL, match="team")
check(pos == [], "--id-map の枠でも、出撃していなければ送らない")
check(B.to_positions(frame([robot(1, "RED 1")]), slots={}, match="slot") == [], "出撃が 0 件なら何も送らない")
check(len(B.to_positions(frame([robot(1, "RED 1")]), slots=None)) == 1, "枠を渡さなければ（--select all）絞らない")

now = [0.0]
tr = B.SortieTracker(stale_s=5.0, clock=lambda: now[0])
check(tr.slots() is None, "出撃の情報が来る前は「わからない」")
tr.on_message("game/playerView", json.dumps(PV).encode())
check(tr.slots() == SL, "playerView を受けたら出撃枠がわかる")
now[0] = 4.9
check(tr.slots() == SL, "4.9 秒まではそのまま")
now[0] = 5.1
check(tr.slots() is None, "5 秒来なければ「わからない」に戻る（古い出撃で送り続けない）")
tr.on_message("game/playerView", b"not json")
tr.on_message("game/playerView", b'{"x":1}')
check(tr.slots() is None and tr.updates == 1, "壊れた・robotStatus のない playerView は無視する")
tr.on_message("game/playerView", json.dumps({"robotStatus": []}).encode())
check(tr.slots() == {}, "出撃 0 件の playerView は「出撃なし」（わからないとは違う）")

# ---------------------------------------------------------------------------
print("[出撃したロボットだけ送る: 橋渡しの動き（偽ブローカーが playerView を出す）]")
broker = FakeBroker()
up = free_port(socket.SOCK_DGRAM)
tracker = B.SortieTracker(stale_s=0.8)
sock = B.open_udp_listener(f"127.0.0.1:{up}")
pubr = B.MqttPublisher("127.0.0.1", broker.port, "test-bridge", keepalive=30, connect_timeout=0.5, send_timeout=0.5, backoff=(0.1, 0.2, 0.3),
                       subscribe=[B.PLAYER_VIEW_TOPIC], on_message=tracker.on_message)
br = B.Bridge(sock, pubr, rate_hz=50.0, sortie=tracker, match="team")
stop = threading.Event()
th = threading.Thread(target=br.run, args=(stop,), daemon=True)
th.start()
send = udp_to(up)
ROBOTS = lambda: [robot(1, "TKG", x=1.0), robot(2, "KSU", x=2.0), robot(3, "MINATO-ALBUS", x=3.0)]
state = {"seq": 0}


def feed(n=10):
    for _ in range(n):
        state["seq"] += 1
        send(frame(ROBOTS(), seq=state["seq"]))
        time.sleep(0.02)


feed(10)
check(wait_for(lambda: B.PLAYER_VIEW_TOPIC in broker.subs, 3), f"つながったら game/playerView を購読する（{broker.subs}）")
check(len(broker.published()) == 0, "出撃の情報が来る前は、位置が来ていても何も送らない")
broker.deliver(B.PLAYER_VIEW_TOPIC, {"robotStatus": [{"allianceId": "Red1", "teamName": "TKG", "NodeType": "Attacker"},
                                                    {"allianceId": "Blue2", "teamName": "MINATO-ALBUS", "NodeType": "Attacker"}]})
wait_for(lambda: tracker.slots() is not None, 3)
n0 = len(broker.published())
feed(15)
wait_for(lambda: len(broker.published()) > n0, 3)
got = broker.published()[n0:]
check(got and all(sorted(p["id"] for p in m["positions"]) == ["Blue2", "Red1"] for _, _, m in got),
      f"出撃した TKG（Red1）と MINATO-ALBUS（Blue2）だけ。KSU は送らない（{[[p['id'] for p in m['positions']] for _, _, m in got[:1]]}）")
check(all(t == "position/raw" for t, _, _ in got), "送り先は position/raw だけ")
broker.deliver(B.PLAYER_VIEW_TOPIC, {"robotStatus": [{"allianceId": "Red4", "teamName": "KSU", "NodeType": "Attacker"}]}, qos=1)    # 出撃の入れ替え（QoS 1 でも読める）
time.sleep(0.2)
n1 = len(broker.published())
feed(15)
wait_for(lambda: len(broker.published()) > n1, 3)
got = broker.published()[n1:]
check(got and all([p["id"] for p in m["positions"]] == ["Red4"] for _, _, m in got), f"出撃が変わったら、次から追従する（{[[p['id'] for p in m['positions']] for _, _, m in got[:1]]}）")
broker.deliver(B.PLAYER_VIEW_TOPIC, {"robotStatus": []})
time.sleep(0.2)
n2 = len(broker.published())
feed(10)
check(len(broker.published()) == n2, "出撃が 0 件になったら何も送らない")
broker.deliver(B.PLAYER_VIEW_TOPIC, {"robotStatus": [{"allianceId": "Red1", "teamName": "TKG", "NodeType": "Attacker"}]})
time.sleep(0.2)
feed(5)
n3 = len(broker.published())
check(n3 > n2, "また出撃したら送り始める")
time.sleep(1.2)                                        # playerView が来ない（審判システムが止まった）
feed(10)
check(len(broker.published()) <= n3 + 2, f"出撃の情報が途切れたら（5 秒の設定を 0.8 秒にして試験）送るのをやめる（{len(broker.published()) - n3} 件増）")
stop.set()
th.join(3)
pubr.close()
time.sleep(0.2)
types = {t for t, _, _ in broker.packets}
check(types <= {1, 3, 8, 12, 14}, f"ブローカーへ送ったのは CONNECT・SUBSCRIBE・PUBLISH・PINGREQ・DISCONNECT だけ（種類 {sorted(types)}）")
check(broker.subs and set(broker.subs) == {"game/playerView"}, f"購読したのは game/playerView だけ（{set(broker.subs)}）")
check({t for t, _, _ in broker.published()} == {"position/raw"}, "出したのは position/raw だけ（game/playerView へは何も返さない）")
broker.close()

print("[出撃したロボットだけ送る: ブローカーがつながらなくても、あとからつながっても]")
up = free_port(socket.SOCK_DGRAM)
free = free_port()
tracker = B.SortieTracker(stale_s=5.0)
pubr = B.MqttPublisher("127.0.0.1", free, "test-bridge", keepalive=30, connect_timeout=0.3, send_timeout=0.3, backoff=(0.1, 0.2, 0.3),
                       subscribe=[B.PLAYER_VIEW_TOPIC], on_message=tracker.on_message)
br = B.Bridge(B.open_udp_listener(f"127.0.0.1:{up}"), pubr, rate_hz=50.0, sortie=tracker, match="team")
stop = threading.Event()
th = threading.Thread(target=br.run, args=(stop,), daemon=True)
th.start()
send = udp_to(up)
feed(10)
check(th.is_alive() and pubr.sent == 0, "審判システムが居なくても止まらず、何も送らない")
broker = FakeBroker(port=free)
for _ in range(60):
    feed(1)
    if broker.subs:
        break
check(bool(broker.subs), "あとから審判システムが起動したら、つないで購読する")
broker.deliver(B.PLAYER_VIEW_TOPIC, {"robotStatus": [{"allianceId": "Red1", "teamName": "TKG", "NodeType": "Attacker"}]})
feed(15)
check(wait_for(lambda: len(broker.published()) > 0, 3), "そこから出撃の枠の位置を送る")
stop.set()
th.join(3)
pubr.close()
broker.close()

print("[出撃したロボットだけ送る: コマンド（既定は出撃で絞る。--select all で絞らない）]")
broker = FakeBroker()
up = free_port(socket.SOCK_DGRAM)
proc = subprocess.Popen([sys.executable, os.path.join(HERE, "aref_bridge.py"), "--udp", str(up), "--mqtt", f"127.0.0.1:{broker.port}",
                         "--publish", "raw", "--rate", "20", "--stats-every", "0"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
send = udp_to(up)
for k in range(10):
    send(frame([robot(1, "TKG"), robot(2, "KSU")], seq=k))
    time.sleep(0.03)
check(wait_for(lambda: "game/playerView" in broker.subs, 5) and len(broker.published()) == 0, "既定で game/playerView を購読し、出撃が来るまでは送らない")
broker.deliver("game/playerView", {"gamePhase": "Running", "robotStatus": [{"allianceId": "Red1", "teamName": "TKG", "NodeType": "Attacker"}]})
time.sleep(0.3)
for k in range(30):
    send(frame([robot(1, "TKG"), robot(2, "KSU")], seq=100 + k))
    time.sleep(0.03)
got = broker.published()
check(len(got) >= 3 and all([p["id"] for p in m["positions"]] == ["Red1"] for _, _, m in got), f"出撃した TKG（Red1）の位置だけ届く（{len(got)} 件）")
proc.send_signal(2)
try:
    out, _ = proc.communicate(timeout=5)
except subprocess.TimeoutExpired:
    proc.kill()
    out, _ = proc.communicate()
check(proc.returncode == 0 and "sortie: Red1=TKG/Attacker" in out, "出撃の変化をログに出す（sortie: Red1=TKG/Attacker）")
broker.close()
r = subprocess.run([sys.executable, os.path.join(HERE, "aref_bridge.py"), "--dummy", "--mqtt", "127.0.0.1:1", "--match", "team"], capture_output=True, text=True, timeout=10)
check(r.returncode == 2, "--dummy（ロボット名が RED 1）と --match team は一緒に使えない")

# ---------------------------------------------------------------------------
print("[操縦者画面のトピックへ直接出す（--publish views）: position/red・blue・all]")
V = B.build_views([{"id": "Red1", "x": 1.0, "y": 2.0}, {"id": "Blue2", "x": 3.0, "y": 4.0}, {"id": "RedBase", "x": 0.5, "y": 0.5}], 1764300000.123, (12.0, 8.0))
vm = {t: json.loads(b) for t, b in V.items()}
check(set(V) == {"position/red", "position/blue", "position/all"}, "出すのは position/red・blue・all")
check([p["id"] for p in vm["position/red"]["positions"]] == ["Red1", "RedBase"], "position/red は赤（Red…）の位置だけ（陣地も赤）")
check([p["id"] for p in vm["position/blue"]["positions"]] == ["Blue2"], "position/blue は青の位置だけ（相手の位置が混ざらない）")
check(len(vm["position/all"]["positions"]) == 3, "position/all は全部")
check(vm["position/red"]["field"] == {"width": 12.0, "height": 8.0} and vm["position/red"]["updatedAt"] == "2025-11-28T03:20:00.123Z",
      f"形は PositionViewMessage（field.width・height・updatedAt）: {vm['position/red']}")
check(B.mqtt_publish("t", b"x", retain=True)[0] == 0x31 and B.mqtt_publish("t", b"x")[0] == 0x30, "retain ビットは retain=True のときだけ")

broker = FakeBroker()
up = free_port(socket.SOCK_DGRAM)
tracker = B.SortieTracker(stale_s=5.0)
pubr = B.MqttPublisher("127.0.0.1", broker.port, "test-bridge", keepalive=30, connect_timeout=0.5, send_timeout=0.5, backoff=(0.1, 0.2, 0.3),
                       subscribe=[B.PLAYER_VIEW_TOPIC], on_message=tracker.on_message)
br = B.Bridge(B.open_udp_listener(f"127.0.0.1:{up}"), pubr, rate_hz=50.0, sortie=tracker, match="team", mode="views")
stop = threading.Event()
th = threading.Thread(target=br.run, args=(stop,), daemon=True)
th.start()
send = udp_to(up)
ROB = [robot(1, "TKG", x=1.0), robot(2, "KSU", x=2.0), robot(3, "MINATO-ALBUS", x=3.0)]


def feed2(n=10):
    for _ in range(n):
        state["seq"] += 1
        send(frame(ROB, seq=state["seq"]))
        time.sleep(0.02)


feed2(8)
check(len(broker.published()) == 0, "出撃の情報が来る前は、どのトピックにも何も出さない")
broker.deliver(B.PLAYER_VIEW_TOPIC, {"robotStatus": [{"allianceId": "Red1", "teamName": "TKG", "NodeType": "Attacker"},
                                                      {"allianceId": "Blue2", "teamName": "MINATO-ALBUS", "NodeType": "Attacker"}]})
wait_for(lambda: tracker.slots() is not None, 3)
feed2(15)
wait_for(lambda: len(broker.published()) >= 3, 3)
pubs = broker.published()
topics = {t for t, _, _ in pubs}
check(topics == {"position/red", "position/blue", "position/all"}, f"出したのは position/red・blue・all だけ（{sorted(topics)}。position/raw・game/playerView へは出さない）")
check(all(fl == 1 for _, fl, _ in pubs), "retain 付き・QoS 0・DUP なし（後から開いた画面にも最新が届く）")
last = {t: m for t, _, m in pubs}
check([p["id"] for p in last["position/red"]["positions"]] == ["Red1"] and [p["id"] for p in last["position/blue"]["positions"]] == ["Blue2"],
      "赤のトピックには赤の出撃ロボットだけ、青のトピックには青だけ（KSU は出撃していないので出ない）")
check(last["position/red"]["field"] == {"width": 12.0, "height": 8.0}, "field は測位サーバのフレームのフィールドの大きさ（12 × 8 m）")
check(all("theta" not in p for m in last.values() for p in m["positions"]), "theta は付けない")
broker.deliver(B.PLAYER_VIEW_TOPIC, {"robotStatus": [{"allianceId": "Blue5", "teamName": "KSU", "NodeType": "Attacker"}]})
time.sleep(0.2)
n = len(broker.published())
feed2(15)
wait_for(lambda: len(broker.published()) > n + 2, 3)
last = {t: m for t, _, m in broker.published()[n:]}
check(last["position/red"]["positions"] == [] and [p["id"] for p in last["position/blue"]["positions"]] == ["Blue5"],
      "出撃が変わったら、出なくなった赤のトピックは空にする（地図から消える）")
stop.set()
th.join(3)
pubr.close()
broker.close()

up = free_port(socket.SOCK_DGRAM)
proc = subprocess.Popen([sys.executable, os.path.join(HERE, "aref_bridge.py"), "--udp", str(up), "--dry-run", "--rate", "20", "--stats-every", "0", "--field", "24,15"],
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
send = udp_to(up)
for k in range(20):
    send(frame([robot(1, "RED 1")], seq=k))
    time.sleep(0.03)
proc.send_signal(2)
out = proc.communicate(timeout=5)[0].strip().splitlines()
check(out and out[0].startswith("position/") and json.loads(out[0].split(" ", 1)[1])["field"] == {"width": 24.0, "height": 15.0} and len(out) % 3 == 0,
      f"--dry-run の既定は views（1 回に 3 行）、--field で大きさを変えられる（{len(out)} 行）")
r = subprocess.run([sys.executable, os.path.join(HERE, "aref_bridge.py"), "--udp", "47101", "--dry-run", "--field", "abc"], capture_output=True, text=True, timeout=10)
check(r.returncode == 2, "--field が不正なら起動しない")

# ---------------------------------------------------------------------------
print("[試合の状態: セッティング開始から位置を送り、試合終了で送らない（game/playerView の gamePhase）]")
check(B.DEFAULT_SEND_PHASES == frozenset({"Setting", "Ready", "Running", "Paused"}),
      f"既定で送る状態は Setting・Ready・Running（と、README の表にある一時停止）。Standby・Finished は送らない（{sorted(B.DEFAULT_SEND_PHASES)}）")
check(B.parse_phases("Setting,Ready") == frozenset({"Setting", "Ready"}) and B.parse_phases(" Running , Finished ") == frozenset({"Running", "Finished"}),
      "--phases は , 区切り（空白は無視）")
check(B.parse_phases("any") is None, "--phases any は、状態では絞らない（None）")
for bad in ("", "Setting,Foo", "setting", "Setting,,Ready"):
    try:
        B.parse_phases(bad)
        bad_ok = False
    except ValueError:
        bad_ok = True
    check(bad_ok, f"--phases {bad!r} は不正（Standby / Setting / Ready / Running / Paused / Finished か any。大文字小文字は審判システムと同じく区別する）")

now = [0.0]
tr = B.SortieTracker(stale_s=5.0, clock=lambda: now[0])
check(tr.phase() is None, "状態の情報が来る前は「わからない」")
tr.on_message("game/playerView", json.dumps({"gamePhase": "Setting", "robotStatus": []}).encode())
check(tr.phase() == "Setting", "playerView の gamePhase を読む")
now[0] = 4.9
check(tr.phase() == "Setting", "4.9 秒まではそのまま")
now[0] = 5.1
check(tr.phase() is None, "5 秒来なければ「わからない」に戻る（古い状態で送り続けない）")
tr.on_message("game/playerView", json.dumps({"robotStatus": [{"allianceId": "Red1", "teamName": "TKG", "NodeType": "Attacker"}]}).encode())
check(tr.phase() is None and set(tr.slots()) == {"Red1"}, "gamePhase のない playerView は、状態は「わからない」（出撃枠は読める）")
tr.on_message("game/playerView", json.dumps({"gamePhase": "", "robotStatus": []}).encode())
check(tr.phase() is None, "gamePhase が空（審判システムの GamePhase.None）も「わからない」")


class PhaseRig:
    """偽ブローカー + 橋渡し（出撃は Red1=TKG だけ。TKG と KSU の Tag が位置を出している）。
    phase() で game/playerView を出し（状態を指定）、feed() でフレームを流して、broker.published() で届いたものを見る"""
    RB = [{"allianceId": "Red1", "teamName": "TKG", "NodeType": "Attacker"}]

    def __init__(self, mode, phases):
        self.broker = FakeBroker()
        self.up = free_port(socket.SOCK_DGRAM)
        self.tracker = B.SortieTracker(stale_s=5.0)
        self.pubr = B.MqttPublisher("127.0.0.1", self.broker.port, "test-bridge", keepalive=30, connect_timeout=0.5, send_timeout=0.5,
                                    backoff=(0.1, 0.2, 0.3), subscribe=[B.PLAYER_VIEW_TOPIC], on_message=self.tracker.on_message)
        self.br = B.Bridge(B.open_udp_listener(f"127.0.0.1:{self.up}"), self.pubr, rate_hz=50.0, sortie=self.tracker, match="team",
                           mode=mode, phases=phases)
        self.stop = threading.Event()
        self.th = threading.Thread(target=self.br.run, args=(self.stop,), daemon=True)
        self.th.start()
        self.send = udp_to(self.up)
        self.seq = 0
        wait_for(lambda: B.PLAYER_VIEW_TOPIC in self.broker.subs, 3)

    def phase(self, p, **kw):
        """審判システムが game/playerView を出したまね。p が None なら gamePhase を付けない"""
        pv = {"robotStatus": self.RB, **kw}
        if p is not None:
            pv["gamePhase"] = p
        u = self.tracker.updates
        self.broker.deliver(B.PLAYER_VIEW_TOPIC, pv)
        wait_for(lambda: self.tracker.updates > u, 3)

    def feed(self, n=10):
        for _ in range(n):
            self.seq += 1
            self.send(frame([robot(1, "TKG", x=1.0), robot(2, "KSU", x=2.0)], seq=self.seq))
            time.sleep(0.02)
        time.sleep(0.15)                                   # 橋渡しが送り終わるのを待つ

    def count(self):
        return len(self.broker.published())

    def new(self, n):
        return self.broker.published()[n:]

    def red_ids(self, n):
        """n 件目より後の position/red の中身の ID（最後のもの）"""
        reds = [m for t, _, m in self.new(n) if t == "position/red"]
        return [p["id"] for p in reds[-1]["positions"]] if reds else None

    def close(self):
        self.stop.set()
        self.th.join(3)
        self.pubr.close()
        self.broker.close()


VIEW_TOPICS = {"position/red", "position/blue", "position/all"}
rig = PhaseRig("views", B.DEFAULT_SEND_PHASES)
rig.phase("Standby")
rig.feed(10)
check(rig.count() == 0, "Standby（セッティングの前）は、出撃の枠が読めていても何も送らない（まだ何も出していないので、地図を空にする必要もない）")
rig.phase("Setting")
rig.feed(10)
check(rig.count() > 0 and {t for t, _, _ in rig.new(0)} == VIEW_TOPICS and rig.red_ids(0) == ["Red1"],
      f"Setting になったら（セッティング開始）、出撃した TKG（Red1）の位置を送り始める（{rig.count()} 件）")
for ph, kw, label in (("Ready", {}, "Ready（開始の直前）"), ("Running", {}, "Running（試合中）"), ("Running", {"isPaused": True}, "試合の一時停止中（isPaused）")):
    n = rig.count()
    rig.phase(ph, **kw)
    rig.feed(8)
    check(rig.count() > n and rig.red_ids(n) == ["Red1"], f"{label}も送り続ける")
n = rig.count()
rig.phase("Finished")
rig.feed(10)
new = rig.new(n)
check(len(new) == 3 and {t for t, _, _ in new} == VIEW_TOPICS and all(m["positions"] == [] for _, _, m in new) and all(fl == 1 for _, fl, _ in new),
      f"Finished（試合終了）になったら、位置は送らず、出ていた分を 1 回だけ空にして地図から消す（retain 付き。{len(new)} 件: {[(t, m['positions']) for t, _, m in new]}）")
n = rig.count()
rig.feed(20)
check(rig.count() == n, "Finished のあいだは、フレームが来続けても何も送らない（空も繰り返さない）")
rig.phase("Standby")
rig.feed(10)
check(rig.count() == n, "次のラウンドの Standby も送らない")
rig.phase("Setting")
rig.feed(10)
check(rig.count() > n and rig.red_ids(n) == ["Red1"], "次のラウンドの Setting で、また送り始める")
n = rig.count()
rig.phase(None)
rig.feed(10)
new = rig.new(n)
check(len(new) == 3 and all(m["positions"] == [] for _, _, m in new),
      f"gamePhase が読めない playerView は、状態がわからないので送らない（出ていた分は 1 回だけ空にする。{len(new)} 件）")
rig.close()

rig = PhaseRig("raw", B.DEFAULT_SEND_PHASES)
rig.phase("Finished")
rig.feed(10)
check(rig.count() == 0, "position/raw: Finished では何も送らない")
rig.phase("Running")
rig.feed(10)
check(rig.count() > 0 and {t for t, _, _ in rig.new(0)} == {"position/raw"}, "position/raw: Running で送り始める")
n = rig.count()
rig.phase("Finished")
rig.feed(10)
check(rig.count() == n, "position/raw: Finished で止める（retain のないトピックなので空は出さない。審判システムが 3 秒で表示から外す）")
rig.close()

rig = PhaseRig("raw", frozenset({"Running"}))
rig.phase("Setting")
rig.feed(8)
check(rig.count() == 0, "--phases Running のように指定すれば、Setting は送らない（送る状態を変えられる）")
rig.phase("Running")
rig.feed(8)
check(rig.count() > 0, "…Running になったら送る")
rig.close()


def cli_phase_run(extra, pvs):
    """橋渡しのコマンドを起動し、game/playerView を 1 つずつ出して（そのたびにフレームを流して）、段階ごとに増えた position/raw の件数と、ログを返す"""
    br_ = FakeBroker()
    up_ = free_port(socket.SOCK_DGRAM)
    pr_ = subprocess.Popen([sys.executable, os.path.join(HERE, "aref_bridge.py"), "--udp", str(up_), "--mqtt", f"127.0.0.1:{br_.port}",
                            "--publish", "raw", "--rate", "20", "--stats-every", "0"] + extra,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    snd_ = udp_to(up_)
    wait_for(lambda: "game/playerView" in br_.subs, 5)
    counts, seq_ = [], 0
    for pv_ in pvs:
        br_.deliver("game/playerView", pv_)
        time.sleep(0.3)
        n_ = len(br_.published())
        for _ in range(15):
            seq_ += 1
            snd_(frame([robot(1, "TKG")], seq=seq_))
            time.sleep(0.03)
        time.sleep(0.2)
        counts.append(len(br_.published()) - n_)
    pr_.send_signal(2)
    try:
        out_, _ = pr_.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        pr_.kill()
        out_, _ = pr_.communicate()
    br_.close()
    return counts, out_


RED1 = [{"allianceId": "Red1", "teamName": "TKG", "NodeType": "Attacker"}]
PVS = [{"gamePhase": p, "robotStatus": RED1} for p in ("Standby", "Setting", "Running", "Finished", "Standby", "Setting")]
counts, out = cli_phase_run([], PVS)
check([c > 0 for c in counts] == [False, True, True, False, False, True], f"コマンドの既定: Standby は送らず、Setting・Running で送り、Finished・次の Standby は送らず、次の Setting でまた送る（件数 {counts}）")
check("game phase: Setting (sending positions)" in out and "game phase: Finished (not sending positions)" in out,
      "状態の変化をログに出す（game phase: Setting (sending positions)）")
counts, out = cli_phase_run(["--phases", "any"], [{"robotStatus": RED1}, {"gamePhase": "Standby", "robotStatus": RED1}, {"gamePhase": "Finished", "robotStatus": RED1}])
check(all(c > 0 for c in counts), f"--phases any: 状態では絞らない（gamePhase がなくても、Standby・Finished でも出撃していれば送る。件数 {counts}）")
counts, out = cli_phase_run(["--phases", "Running"], [{"gamePhase": "Setting", "robotStatus": RED1}, {"gamePhase": "Running", "robotStatus": RED1}])
check([c > 0 for c in counts] == [False, True], f"--phases Running: Running のときだけ送る（件数 {counts}）")
for bad_args in (["--phases", "Bogus"], ["--phases", ""]):
    r = subprocess.run([sys.executable, os.path.join(HERE, "aref_bridge.py"), "--udp", "47101", "--dry-run"] + bad_args, capture_output=True, text=True, timeout=10)
    check(r.returncode == 2 and "Standby" in r.stderr, f"{bad_args} は不正（使える値を表示して起動しない）")

# ---------------------------------------------------------------------------
print("[測位サーバのダミー（ダッシュボードの DUMMY ボタン）との整合]")
pos = B.to_positions(frame([robot(1, "TKG"), robot(2, "RED 2"), robot(3, "NOPE")]), slots={"Red1": ("TKG", ""), "Red2": ("KSU", "")}, match="team", slot_fallback=True)
check(sorted(p["id"] for p in pos) == ["Red1", "Red2"], "DUMMY のフレームは、チームコードの名前も RED 1 などの名前も枠に対応づける（出撃した枠だけ）")
pos = B.to_positions(frame([robot(2, "RED 2")]), slots={"Red2": ("KSU", "")}, match="team")
check(pos == [], "本物（LIVE）のフレームは、RED 2 という名前だけでは枠にしない（取り違えて別のチームの操縦者に送らない）")


def run_bridge_frames(frames, **kw):
    """偽ブローカー・出撃 Red1=TKG・Red2=KSU で、frames を送ったときに届いた position/red の中身を返す"""
    br_ = FakeBroker()
    up_ = free_port(socket.SOCK_DGRAM)
    tr_ = B.SortieTracker(stale_s=5.0)
    pb_ = B.MqttPublisher("127.0.0.1", br_.port, "test-bridge", keepalive=30, connect_timeout=0.5, send_timeout=0.5, backoff=(0.1, 0.2, 0.3),
                          subscribe=[B.PLAYER_VIEW_TOPIC], on_message=tr_.on_message)
    bg_ = B.Bridge(B.open_udp_listener(f"127.0.0.1:{up_}"), pb_, rate_hz=50.0, sortie=tr_, match="team", mode="views", **kw)
    st_ = threading.Event()
    th_ = threading.Thread(target=bg_.run, args=(st_,), daemon=True)
    th_.start()
    wait_for(lambda: B.PLAYER_VIEW_TOPIC in br_.subs, 3)
    br_.deliver(B.PLAYER_VIEW_TOPIC, {"robotStatus": [{"allianceId": "Red1", "teamName": "TKG", "NodeType": "Attacker"},
                                                       {"allianceId": "Red2", "teamName": "KSU", "NodeType": "Attacker"}]})
    wait_for(lambda: tr_.slots() is not None, 3)
    snd = udp_to(up_)
    for k in range(len(frames) * 6):
        snd(frames[k % len(frames)])
        time.sleep(0.02)
    time.sleep(0.2)
    st_.set()
    th_.join(3)
    pb_.close()
    got_ = [m for t, _, m in br_.published() if t == "position/red"]
    br_.close()
    return got_


FRS = lambda mode: [frame([robot(1, "TKG", x=1.0), robot(2, "RED 2", x=2.0)], seq=k, mode=mode) for k in range(1, 6)]
got = run_bridge_frames(FRS("DUMMY"), live_only=True)
check(got == [], "--live-only: DUMMY のフレームは送らない（ダミーを本番へ流さない）")
got = run_bridge_frames(FRS("DUMMY"), live_only=True, with_dummy=True)
check(got and all(sorted(p["id"] for p in m["positions"]) == ["Red1", "Red2"] for m in got), f"--with-dummy: DUMMY のフレームも送る（出撃した枠だけ。{len(got)} 件）")
got = run_bridge_frames(FRS("REPLAY x1"), live_only=True, with_dummy=True)
check(got == [], "--with-dummy でも、ログの再生（REPLAY）は送らない")
got = run_bridge_frames(FRS("LIVE"), live_only=True, with_dummy=True)
check(got and all([p["id"] for p in m["positions"]] == ["Red1"] for m in got), "--with-dummy でも、本物（LIVE）は RED 2 という名前だけでは枠にしない（TKG だけ Red1）")
r = subprocess.run([sys.executable, os.path.join(HERE, "aref_bridge.py"), "--with-dummy", "--live-only", "--dry-run"], capture_output=True, text=True, timeout=10)
check(r.returncode == 2, "--with-dummy と --live-only は一緒に使えない（--with-dummy が LIVE を含む）")

# ---------------------------------------------------------------------------
print("[本物のブローカー（mosquitto）で]")
mosq = subprocess.run(["which", "mosquitto"], capture_output=True, text=True).stdout.strip()
if not mosq or not subprocess.run(["which", "mosquitto_sub"], capture_output=True).returncode == 0:
    print("  SKIP mosquitto が入っていない")
else:
    port = free_port()
    with tempfile.TemporaryDirectory() as d:
        conf = os.path.join(d, "m.conf")
        open(conf, "w").write(f"listener {port} 127.0.0.1\nallow_anonymous true\npersistence false\n")
        mp = subprocess.Popen([mosq, "-c", conf], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            ok = wait_for(lambda: socket.socket().connect_ex(("127.0.0.1", port)) == 0, 5)
            check(ok, "mosquitto が起動した")
            sub = subprocess.Popen(["mosquitto_sub", "-h", "127.0.0.1", "-p", str(port), "-t", "position/raw", "-C", "3", "-W", "6"],
                                   stdout=subprocess.PIPE, text=True)
            time.sleep(0.5)
            up = free_port(socket.SOCK_DGRAM)
            proc = subprocess.Popen([sys.executable, os.path.join(HERE, "aref_bridge.py"), "--udp", str(up), "--mqtt", f"127.0.0.1:{port}",
                                     "--select", "all", "--publish", "raw", "--rate", "20", "--stats-every", "0"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            send = udp_to(up)
            for k in range(60):
                send(frame([robot(1, "RED 1", x=1.5), robot(8, "BLUE 1", x=8.25)], seq=k))
                time.sleep(0.03)
            out = sub.communicate(timeout=8)[0]
            msgs = [json.loads(x) for x in out.strip().splitlines() if x.strip()]
            check(len(msgs) == 3, f"mosquitto_sub が position/raw で 3 件受け取った（{len(msgs)} 件）")
            check(msgs and msgs[0]["positions"] == [{"id": "Red1", "x": 1.5, "y": 2.0}, {"id": "Blue1", "x": 8.25, "y": 2.0}],
                  f"中身: {msgs[0] if msgs else None}")
            proc.send_signal(2)
            proc.wait(5)
            # 出撃の絞り込み（既定）: 本物のブローカーの game/playerView を読んで、出撃した枠の位置だけ送る
            sub = subprocess.Popen(["mosquitto_sub", "-h", "127.0.0.1", "-p", str(port), "-t", "position/raw", "-C", "2", "-W", "6"],
                                   stdout=subprocess.PIPE, text=True)
            time.sleep(0.5)
            up = free_port(socket.SOCK_DGRAM)
            proc = subprocess.Popen([sys.executable, os.path.join(HERE, "aref_bridge.py"), "--udp", str(up), "--mqtt", f"127.0.0.1:{port}",
                                     "--publish", "raw", "--rate", "20", "--stats-every", "0"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            send = udp_to(up)
            pv = json.dumps({"gamePhase": "Running", "robotStatus": [{"allianceId": "Red1", "teamName": "TKG", "NodeType": "Attacker"}]})
            for k in range(80):
                if k % 10 == 0:                                    # 審判システムは 1 秒に 1 回以上出す（ここでは速めに）
                    subprocess.run(["mosquitto_pub", "-h", "127.0.0.1", "-p", str(port), "-t", "game/playerView", "-q", "1", "-m", pv], timeout=5)
                send(frame([robot(1, "TKG", x=1.5), robot(8, "NOT-SORTIED", x=8.25)], seq=k))
                time.sleep(0.03)
            out = sub.communicate(timeout=8)[0]
            msgs = [json.loads(x) for x in out.strip().splitlines() if x.strip()]
            check(len(msgs) == 2 and all(m["positions"] == [{"id": "Red1", "x": 1.5, "y": 2.0}] for m in msgs),
                  f"本物のブローカーで、出撃した TKG（Red1）の位置だけ届く（{msgs[:1]}）")
            proc.send_signal(2)
            proc.wait(5)
            # 操縦者画面のトピック（既定）: 赤の操縦者画面のつもりで position/red だけを読む。購読は後から（retain で最新が届く）
            up = free_port(socket.SOCK_DGRAM)
            proc = subprocess.Popen([sys.executable, os.path.join(HERE, "aref_bridge.py"), "--udp", str(up), "--mqtt", f"127.0.0.1:{port}",
                                     "--rate", "20", "--stats-every", "0"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            send = udp_to(up)
            pv_slots = [{"allianceId": "Red1", "teamName": "TKG", "NodeType": "Attacker"},
                        {"allianceId": "Blue1", "teamName": "KSU", "NodeType": "Attacker"}]
            pv = json.dumps({"gamePhase": "Setting", "robotStatus": pv_slots})
            for k in range(50):
                if k % 10 == 0:
                    subprocess.run(["mosquitto_pub", "-h", "127.0.0.1", "-p", str(port), "-t", "game/playerView", "-q", "1", "-m", pv], timeout=5)
                send(frame([robot(1, "TKG", x=1.5), robot(8, "KSU", x=8.25), robot(3, "NOT-SORTIED", x=5.0)], seq=k))
                time.sleep(0.03)

            def late_views():
                late_ = {}
                for tp in ("position/red", "position/blue"):
                    o = subprocess.run(["mosquitto_sub", "-h", "127.0.0.1", "-p", str(port), "-t", tp, "-C", "1", "-W", "3"], capture_output=True, text=True).stdout
                    late_[tp] = json.loads(o) if o.strip() else None
                return late_

            late = late_views()
            check(late["position/red"] and [p["id"] for p in late["position/red"]["positions"]] == ["Red1"]
                  and late["position/blue"] and [p["id"] for p in late["position/blue"]["positions"]] == ["Blue1"],
                  f"セッティング開始（Setting）から、後から購読した赤・青の操縦者画面に、retain された最新の自同盟の出撃ロボットだけが届く（{late}）")
            # 試合終了（Finished）: 位置を送るのをやめ、retain された最後の位置を空にする（後から開いた画面に、終わった試合の位置が出ない）
            pv = json.dumps({"gamePhase": "Finished", "robotStatus": pv_slots})
            for k in range(50, 80):
                if k % 10 == 0:
                    subprocess.run(["mosquitto_pub", "-h", "127.0.0.1", "-p", str(port), "-t", "game/playerView", "-q", "1", "-m", pv], timeout=5)
                send(frame([robot(1, "TKG", x=1.5), robot(8, "KSU", x=8.25)], seq=k))
                time.sleep(0.03)
            late = late_views()
            check(late["position/red"] is not None and late["position/red"]["positions"] == []
                  and late["position/blue"] is not None and late["position/blue"]["positions"] == [],
                  f"試合終了（Finished）のあとは、後から購読した赤・青の操縦者画面に位置が届かない（retain は空になる。{late}）")
            proc.send_signal(2)
            proc.wait(5)
        finally:
            mp.terminate()

print(f"\n{'OK' if not fails else 'NG'}: {fails} 件失敗")
sys.exit(1 if fails else 0)
