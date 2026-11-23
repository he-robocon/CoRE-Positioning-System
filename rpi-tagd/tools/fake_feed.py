#!/usr/bin/env python3
"""試験用：シミュレータが作ったデータを「チップが受信したフレーム」として uwb-tagd（radio=fake）に流す。

  python3 fake_feed.py --log ../../simulator/out/raw.log --node tag:1 --port 47201
  python3 fake_feed.py --log raw.log --all --base-port 47200   # 全ノード（Tag i → base+i、基準点 → base+0）

シミュレータのログ（＝本来サーバが受け取るUDP報告）を分解して、1受信ずつ
"FR"(2) | rx_ts(5) | fp(int16) | rx(int16) | len(1) | frame(FCS込み)
の形でデーモンへ送る。デーモンが組み立て直したUDP報告が、元のものと一致すれば合格。
"""
import argparse
import os
import socket
import struct
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "simulator"))
from uwbsim import protocol as P  # noqa: E402


def frames_by_node(log):
    out = {}
    for _, b in log:
        r = P.Report.decode(b)
        lst = out.setdefault((r.node_type, r.node_id), [])
        for rec in r.records:
            aid, seq = rec.payload[2], rec.payload[3]
            frame = P.build_frame(seq, 0x1000 + aid, rec.payload)
            pkt = b"FR" + P.pack_u40(rec.rx_ts) + struct.pack("<hhB", int(round(rec.fp_pwr * 100)),
                                                                 int(round(rec.rx_pwr * 100)), len(frame)) + frame
            lst.append(pkt)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", required=True)
    ap.add_argument("--node", help="tag:<id> または ref:<id>")
    ap.add_argument("--port", type=int, default=47201)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--base-port", type=int, default=47200)
    ap.add_argument("--rate", type=float, default=2000.0, help="1ノードあたり毎秒何フレーム送るか")
    args = ap.parse_args()

    per_node = frames_by_node(P.read_log(args.log))
    targets = []
    if args.all:
        for (t, i), fr in per_node.items():
            targets.append((args.base_port + (0 if t == P.NODE_REF else i), fr, (t, i)))
    else:
        kind, nid = args.node.split(":")
        key = (P.NODE_REF if kind == "ref" else P.NODE_TAG, int(nid))
        targets.append((args.port, per_node[key], key))
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    n = max(len(t[1]) for t in targets)
    dt = 1.0 / args.rate
    t_next = time.monotonic()
    for k in range(n):
        for port, fr, _ in targets:
            if k < len(fr):
                s.sendto(fr[k], ("127.0.0.1", port))
        t_next += dt
        d = t_next - time.monotonic()
        if d > 0:
            time.sleep(d)
    for port, fr, key in targets:
        print(f"node {key} -> 127.0.0.1:{port}: {len(fr)} frames")


if __name__ == "__main__":
    main()
