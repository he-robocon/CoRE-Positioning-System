"""配信（審判・観客向け）: 全ロボットの位置を、決まった形（スキーマ v1）で UDP・WebSocket・HTTP に出す

HTTP のサーバや時計に依存しない部分（フレームの組み立て・品質の判定・WebSocket の符号化・配信の部品）だけを
ここに置く（実機なしでテストできるように live_server.py から分けてある）。形式の説明は docs/API.md。

  quality(row, sysinfo, cfg)    ロボット 1 台の品質 "ok" / "degraded" / "lost" / "acquiring"
  build_frame(state, seq, unix) 1 回分の配信フレーム（dict）。state は Live.robots_state()
  encode_datagrams(frame)       UDP 用に、1 データグラムが大きくなりすぎないよう robots を分けて JSON にする
  Publisher                     一定の周期でフレームを作り、UDP の宛先と WebSocket の購読者へ渡す
  ws_*                          WebSocket（RFC 6455）の送信専用の最小実装（標準ライブラリだけ）
"""
from __future__ import annotations

import base64
import hashlib
import json
import select
import socket
import struct
import threading
import time

SCHEMA = 1
MAX_DATAGRAM = 1400            # UDP 1 つの大きさの目安 [byte]。Wi-Fi・イーサネットの MTU（約 1500）に収まるように
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

# 品質の判定の既定値（サーバの設定 distribution で変えられる）
DEFAULTS = dict(
    hz=5.0,                    # 配信の周期 [Hz]
    stale_s=1.0,               # 最後の更新からこれ以上たったら "lost"
    degraded_sigma_m=0.30,     # 位置の不確かさ（EKF の標準偏差）がこれ以上なら "degraded"
    degraded_rate_hz=3.0,      # 位置の更新レートがこれ未満なら "degraded"
    min_anchors=3,             # 受信できている Anchor がこれ未満なら、全ロボットを "degraded"
    robots=None,               # 配信するロボット（名前・チームコード・Tag の ID の並び）。None は全ロボット
)


def _cfg(cfg: dict | None) -> dict:
    c = dict(DEFAULTS)
    c.update({k: v for k, v in (cfg or {}).items() if k in DEFAULTS})
    return c


# ---------------------------------------------------------------------------
def quality(row: dict, sysinfo: dict, cfg: dict | None = None) -> str:
    """ロボット 1 台の品質。row は Live.robots_state() の robots の 1 要素。
      acquiring  まだ位置が 1 回も出ていない（受信は始まっている）
      lost       受信がない（NO DATA）か、最後の更新から stale_s 以上たった
      degraded   位置は出ているが、不確かさが大きい・更新が遅い・受信できる Anchor が少ない
      ok         上のどれでもない"""
    c = _cfg(cfg)
    st = row.get("status")
    if st == "ACQUIRING":
        return "acquiring"
    if st in (None, "NO DATA", "STALE") or row.get("age") is None or row["age"] >= c["stale_s"]:
        return "lost"
    # 設定の Anchor が min_anchors より少なくても（設定ページで台数を減らしたとき）、全部届いていれば degraded にしない
    if sysinfo.get("anchors_fresh", 0) < min(c["min_anchors"], sysinfo.get("anchors_total", c["min_anchors"])):
        return "degraded"
    sig, rate = row.get("sigma"), row.get("rate")
    if sig is not None and sig >= c["degraded_sigma_m"]:
        return "degraded"
    if rate is not None and rate < c["degraded_rate_hz"]:
        return "degraded"
    return "ok"


def parse_only(spec) -> frozenset | None:
    """配信するロボットの指定 → 絞り込みの集合。None（または空）は「絞らない = 全ロボット」。
    spec: ロボット名・チームコード・Tag の ID の並び（["RKGR", "TKG", 3]）か、カンマ区切りの 1 つの文字列。
      名前は大文字小文字・前後の空白を無視。"TKG" のようにチームコードだけ書くと "TKG/Attacker" など / の前が同じ全ロボット。
      数字だけのものは Tag の ID（"#3" の形で持つ）"""
    if spec is None:
        return None
    items = spec.split(",") if isinstance(spec, str) else list(spec)
    out = set()
    for it in items:
        t = str(it).strip()
        if not t:
            continue
        out.add("#" + str(int(t)) if t.lstrip("-").isdigit() else t.lower())
    return frozenset(out) or None


def _wanted(row: dict, only: frozenset | None) -> bool:
    if only is None:
        return True
    name = str(row.get("robot", "")).strip().lower()
    return "#" + str(int(row["id"])) in only or name in only or name.split("/")[0] in only


def build_frame(state: dict, seq: int, unix: float, cfg: dict | None = None, only: frozenset | None = None) -> dict:
    """1 回分の配信フレーム。座標は m（原点はフィールドの左下、x = 長辺、y = 短辺）。
    位置が 1 回も出ていないロボット（acquiring）は x, y が null。lost のロボットは最後の位置を持ち続け、
    age_ms が大きくなる（使うかどうかは受け取る側が決める）"""
    sysinfo = state["system"]
    robots = []
    for r in state["robots"]:
        if not _wanted(r, only):         # 配信するロボットを指定しているとき（distribution.robots）、それ以外は出さない
            continue
        q = quality(r, sysinfo, cfg)
        has_pos = r.get("x") is not None and q != "acquiring"
        m = (r.get("motion") or {}) if has_pos else {}
        # 速度・向きは lost のとき（古い位置）は出さない。動きから求めた進行方向で、機体の向きではない（docs/API.md）
        moving_ok = q in ("ok", "degraded")
        robots.append(dict(
            id=int(r["id"]), name=r.get("robot", ""), team=r.get("team", "neutral"),
            x=r["x"] if has_pos else None, y=r["y"] if has_pos else None,
            quality=q,
            age_ms=None if r.get("age") is None else int(round(r["age"] * 1000)),
            sigma_m=r.get("sigma"), rate_hz=r.get("rate"),
            vx=m.get("vx") if moving_ok else None, vy=m.get("vy") if moving_ok else None,
            speed_mps=m.get("speed_mps") if moving_ok else None,
            heading_deg=m.get("heading_deg") if moving_ok else None,
            heading_sigma_deg=m.get("heading_sigma_deg") if moving_ok else None,
            heading_quality=(m.get("quality") if moving_ok else None) or "unknown",
        ))
    return dict(schema=SCHEMA, seq=int(seq), t=round(float(unix), 3), mode=state.get("mode", ""),
                field=dict(w=state["field"][0], h=state["field"][1]),
                system=dict(sysinfo), robots=robots)


def encode_datagrams(frame: dict, max_bytes: int = MAX_DATAGRAM) -> list[bytes]:
    """UDP 用の JSON。1 つに収まらなければ robots を分け、どれにも part（0 から）と parts を付ける
    （同じ seq。system・field・t は全部に入れる）。分けないときは part・parts を付けない"""
    def enc(d):
        return json.dumps(d, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

    whole = enc(frame)
    if len(whole) <= max_bytes:
        return [whole]
    robots = frame["robots"]
    head = {k: v for k, v in frame.items() if k != "robots"}
    base = len(enc(dict(head, robots=[], part=99, parts=99)))
    chunks, cur, size = [], [], base
    for r in robots:
        n = len(enc(r)) + 1
        if cur and size + n > max_bytes:
            chunks.append(cur)
            cur, size = [], base
        cur.append(r)
        size += n
    if cur:
        chunks.append(cur)
    return [enc(dict(head, part=k, parts=len(chunks), robots=ch)) for k, ch in enumerate(chunks)]


# ---------------------------------------------------------------------------
# WebSocket（送信専用の最小実装）
def ws_accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()


def ws_frame(payload: bytes, opcode: int = 0x1) -> bytes:
    """サーバから送るフレーム（マスクなし、分割なし）"""
    n = len(payload)
    if n < 126:
        head = struct.pack("!BB", 0x80 | opcode, n)
    elif n < 65536:
        head = struct.pack("!BBH", 0x80 | opcode, 126, n)
    else:
        head = struct.pack("!BBQ", 0x80 | opcode, 127, n)
    return head + payload


def ws_read_frame(sock: socket.socket) -> tuple[int, bytes] | None:
    """クライアントのフレームを 1 つ読む（マスクを外す）。切れていれば None"""
    def exact(n):
        b = b""
        while len(b) < n:
            c = sock.recv(n - len(b))
            if not c:
                raise ConnectionError
            b += c
        return b
    try:
        b0, b1 = exact(2)
        n = b1 & 0x7F
        if n == 126:
            n = struct.unpack("!H", exact(2))[0]
        elif n == 127:
            n = struct.unpack("!Q", exact(8))[0]
        if n > 1 << 20:
            return None
        mask = exact(4) if b1 & 0x80 else b""
        data = exact(n)
        if mask:
            data = bytes(c ^ mask[k % 4] for k, c in enumerate(data))
        return b0 & 0x0F, data
    except (ConnectionError, OSError):
        return None


def serve_ws(handler, pub: "Publisher", keepalive_s: float = 15.0):
    """HTTP ハンドラ（BaseHTTPRequestHandler）の GET /ws から呼ぶ。新しいフレームが出るたびに JSON を送る。
    クライアントが切れるか close を送るまで戻らない"""
    h = handler.headers
    key = h.get("Sec-WebSocket-Key")
    if "websocket" not in (h.get("Upgrade") or "").lower() or not key or h.get("Sec-WebSocket-Version") != "13":
        handler.send_response(400)
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return
    handler.send_response(101, "Switching Protocols")
    handler.send_header("Upgrade", "websocket")
    handler.send_header("Connection", "Upgrade")
    handler.send_header("Sec-WebSocket-Accept", ws_accept_key(key))
    handler.end_headers()
    handler.close_connection = True
    sock = handler.connection
    last = -1
    last_sent = time.monotonic()
    try:
        while True:
            r, _, _ = select.select([sock], [], [], 0)
            if r:                                          # クライアントからのフレーム（ping・close）
                fr = ws_read_frame(sock)
                if fr is None or fr[0] == 0x8:
                    sock.sendall(ws_frame(b"", 0x8))
                    return
                if fr[0] == 0x9:
                    sock.sendall(ws_frame(fr[1], 0xA))
            got = pub.wait_next(last, timeout=0.2)
            if got is not None:
                last, data = got
                sock.sendall(ws_frame(data))
                last_sent = time.monotonic()
            elif time.monotonic() - last_sent > keepalive_s:
                sock.sendall(ws_frame(b"", 0x9))
                last_sent = time.monotonic()
    except (OSError, ConnectionError):
        return


# ---------------------------------------------------------------------------
def parse_target(s: str) -> tuple[str, int]:
    """"host:port" → (host, port)"""
    host, _, port = s.rpartition(":")
    if not host or not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError(f"publish target must be host:port: {s}")
    return host, int(port)


def make_udp_sender(targets: list[tuple[str, int]]):
    """UDP の送信口。宛先はブロードキャスト（255.255.255.255 や x.x.x.255）・マルチキャスト（224〜239.x.x.x）・
    ふつうのアドレスのどれでもよい。送信に失敗しても（ネットワークがないなど）測位は止めない"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 4)

    def send(datagrams: list[bytes]):
        for d in datagrams:
            for t in targets:
                try:
                    s.sendto(d, t)
                except OSError:
                    pass
    return send


class Publisher:
    """一定の周期で source() からフレームを作り、UDP の宛先と WebSocket の購読者へ渡す。
    source: () -> state（Live.robots_state()）。unix: () -> 時刻（テストで差し替える）"""

    def __init__(self, source, cfg: dict | None = None, udp_targets: list[tuple[str, int]] | None = None,
                 unix=time.time):
        self.source = source
        self.cfg = _cfg(cfg)
        self.only = parse_only(self.cfg.get("robots"))      # 配信するロボットの指定（None = 全ロボット）。set_only で実行中に変えられる
        self.unix = unix
        self.udp = make_udp_sender(udp_targets) if udp_targets else None
        self.udp_targets = list(udp_targets or [])
        self.seq = 0
        self.frame: dict | None = None
        self.data: bytes = b""                 # 最後のフレームの JSON（HTTP・WebSocket 用。全ロボットを 1 つで）
        self.cv = threading.Condition()
        self.errors = 0
        self.sent = 0

    def step(self) -> dict:
        """フレームを 1 つ作って配る（周期のスレッドから呼ぶ。テストからも直接呼べる）"""
        frame = build_frame(self.source(), self.seq, self.unix(), self.cfg, self.only)
        data = json.dumps(frame, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        with self.cv:
            self.seq += 1
            self.frame, self.data = frame, data
            self.cv.notify_all()
        if self.udp:
            self.udp(encode_datagrams(frame))
        self.sent += 1
        return frame

    def set_only(self, spec) -> None:
        """配信するロボットを指定する（parse_only の形。None・空なら全ロボット）。次のフレームから効く"""
        self.only = parse_only(spec)

    def only_list(self) -> list | None:
        """いまの指定（絞っていなければ None）。Tag の ID は "3" の形"""
        return None if self.only is None else sorted(x[1:] if x.startswith("#") else x for x in self.only)

    def wait_next(self, last_seq: int, timeout: float):
        """last_seq より新しいフレームが出るまで待つ。(seq, JSON) か、時間切れなら None"""
        with self.cv:
            if self.frame is None or self.frame["seq"] <= last_seq:
                self.cv.wait(timeout)
            if self.frame is not None and self.frame["seq"] > last_seq:
                return self.frame["seq"], self.data
        return None

    def run(self):
        period = 1.0 / max(float(self.cfg["hz"]), 0.1)
        nxt = time.monotonic()
        while True:
            try:
                self.step()
            except Exception as e:             # 配信の失敗で測位を止めない
                self.errors += 1
                if self.errors in (1, 10, 100):
                    print(f"ERROR: publish failed (#{self.errors}): {e!r}", flush=True)
            nxt += period
            time.sleep(max(nxt - time.monotonic(), 0.0))
            if nxt < time.monotonic() - 1.0:   # 大きく遅れたときは、取り戻そうとせず今から数え直す
                nxt = time.monotonic()

    def start(self) -> threading.Thread:
        th = threading.Thread(target=self.run, daemon=True)
        th.start()
        return th
