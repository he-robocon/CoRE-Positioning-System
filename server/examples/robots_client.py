#!/usr/bin/env python3
"""配信（全ロボットの位置）を受け取って表示するサンプル。標準ライブラリだけで動く。形式は docs/API.md。

  python3 robots_client.py ws   localhost:8080       # WebSocket（観客用の画面・審判ツール向け。サーバが送ってくる）
  python3 robots_client.py http localhost:8080       # HTTP で 1 回だけ取る
  python3 robots_client.py udp  47101                # UDP（サーバの --pub-udp の宛先に自分を入れておく）
                                                     #   マルチキャストなら 239.255.47.101:47101 のように ip:port で指定すると参加する

自分のプログラムに取り込むときは、iter_ws / iter_udp / get_http をそのまま使える（どれも dict を返す）。
"""
from __future__ import annotations

import base64
import json
import os
import socket
import struct
import sys
import urllib.request


def get_http(host: str = "localhost:8080") -> dict:
    with urllib.request.urlopen(f"http://{host}/api/robots", timeout=3) as r:
        return json.load(r)


def _recv_exact(sock, n):
    b = b""
    while len(b) < n:
        c = sock.recv(n - len(b))
        if not c:
            raise ConnectionError("closed")
        b += c
    return b


def iter_ws(host: str = "localhost:8080", timeout: float = 10.0):
    """WebSocket でフレーム（dict）を受け取り続ける"""
    h, _, p = host.partition(":")
    sock = socket.create_connection((h, int(p or 80)), timeout=timeout)
    key = base64.b64encode(os.urandom(16)).decode()
    sock.sendall((f"GET /ws HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                  f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        buf += _recv_exact(sock, 1)
    if b" 101 " not in buf.split(b"\r\n")[0]:
        raise ConnectionError(buf.split(b"\r\n")[0].decode(errors="replace"))
    try:
        while True:
            b0, b1 = _recv_exact(sock, 2)
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack("!H", _recv_exact(sock, 2))[0]
            elif n == 127:
                n = struct.unpack("!Q", _recv_exact(sock, 8))[0]
            data = _recv_exact(sock, n)
            op = b0 & 0x0F
            if op == 0x1:
                yield json.loads(data)
            elif op == 0x8:
                return
            elif op == 0x9:      # ping → pong（クライアントのフレームはマスクが必要）
                mask = os.urandom(4)
                sock.sendall(bytes([0x8A, 0x80 | len(data)]) + mask + bytes(c ^ mask[k % 4] for k, c in enumerate(data)))
    finally:
        sock.close()


def iter_udp(target: str = "47101", timeout: float = 10.0):
    """UDP でフレーム（dict）を受け取り続ける。target は port か ip:port（マルチキャストのときは参加する）。
    大きくて分けて送られたフレーム（part / parts）は、同じ seq のものを集めて 1 つにして返す"""
    ip, _, port = target.rpartition(":")
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("", int(port)))
    if ip and 224 <= int(ip.split(".")[0]) <= 239:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, struct.pack("4s4s", socket.inet_aton(ip), socket.inet_aton("0.0.0.0")))
    s.settimeout(timeout)
    parts: dict[int, dict] = {}
    while True:
        f = json.loads(s.recv(65535))
        if "parts" not in f:
            yield f
            continue
        got = parts.setdefault(f["seq"], {})
        got[f["part"]] = f
        for old in [k for k in parts if k < f["seq"] - 5]:
            del parts[old]
        if len(got) == f["parts"]:
            whole = {k: v for k, v in f.items() if k not in ("part", "parts", "robots")}
            whole["robots"] = [r for k in sorted(got) for r in got[k]["robots"]]
            del parts[f["seq"]]
            yield whole


def show(f: dict):
    print(f"seq {f['seq']}  field {f['field']['w']:g}x{f['field']['h']:g} m  "
          f"anchors {f['system']['anchors_fresh']}/{f['system']['anchors_total']}")
    for r in f["robots"]:
        pos = "      -        " if r["x"] is None else f"({r['x']:6.2f}, {r['y']:6.2f}) m"
        print(f"  {r['id']:>3} {r['name']:<8} {r['team']:<7} {pos}  {r['quality']:<9} age {r['age_ms']} ms")


def main(argv):
    if len(argv) < 3 or argv[1] not in ("ws", "http", "udp"):
        print(__doc__)
        return 2
    if argv[1] == "http":
        show(get_http(argv[2]))
        return 0
    try:
        for f in (iter_ws(argv[2]) if argv[1] == "ws" else iter_udp(argv[2])):
            show(f)
    except (KeyboardInterrupt, ConnectionError, socket.timeout):
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
