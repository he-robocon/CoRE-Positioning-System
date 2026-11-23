#!/usr/bin/env python3
"""サーバ側：Tag・基準点からのUDP報告を受け取り、生データログ（シミュレータと同じ形式）に保存する。

  python3 udp_logger.py --port 47100 --out raw.log
  → 保存したログは simulator/run_sim.py --replay raw.log でそのまま再生できる

5秒ごとに、ノードごとの受信数・UDPの欠落数・Anchorパケットの件数を表示する。
"""
import argparse
import os
import signal
import socket
import struct
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "simulator"))
from uwbsim import protocol as P  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=47100)
    ap.add_argument("--out", default="raw.log")
    ap.add_argument("--duration", type=float, default=0, help="この秒数で終了（0なら Ctrl-C まで）")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
    s.bind((args.host, args.port))
    s.settimeout(0.5)
    f = open(args.out, "wb")
    stop = False

    def on_sig(*_):
        nonlocal stop
        stop = True
    signal.signal(signal.SIGINT, on_sig)
    signal.signal(signal.SIGTERM, on_sig)

    t0 = time.monotonic()
    nodes = {}          # (type,id) -> dict(n, lost, last_seq, recs)
    last_print = t0
    total = 0
    while not stop:
        try:
            data, _ = s.recvfrom(65535)
        except socket.timeout:
            data = None
        now = time.monotonic()
        if data:
            f.write(P.LOG_REC.pack(now - t0, len(data)))
            f.write(data)
            total += 1
            try:
                r = P.Report.decode(data)
                st = nodes.setdefault((r.node_type, r.node_id), dict(n=0, lost=0, last=None, recs=0))
                if st["last"] is not None:
                    st["lost"] += (r.udp_seq - st["last"] - 1) & 0xFFFF
                st["last"] = r.udp_seq
                st["n"] += 1
                st["recs"] += len(r.records)
            except Exception as e:  # noqa: BLE001
                print("bad report:", e, file=sys.stderr)
        if not args.quiet and now - last_print >= 5:
            last_print = now
            line = " ".join(f"{'R' if k[0] else 'T'}{k[1]}:{v['n']}/{v['lost']}lost/{v['recs']}rec"
                            for k, v in sorted(nodes.items()))
            print(f"[{now - t0:6.1f}s] {total} pkts  {line}", flush=True)
        if args.duration and now - t0 > args.duration:
            break
    f.close()
    print(f"saved {total} reports -> {args.out}")


if __name__ == "__main__":
    main()
