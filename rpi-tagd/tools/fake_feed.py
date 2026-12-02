#!/usr/bin/env python3
"""試験用：シミュレータが作ったデータを「チップが受信したフレーム」として uwb-tagd（radio=fake）に流す。

  python3 fake_feed.py --log ../../simulator/out/raw.log --node tag:1 --port 47201
  python3 fake_feed.py --log raw.log --all --base-port 47200   # 全ノード（Tag i → base+i、基準点 → base+0）
  python3 fake_feed.py --log raw.log --paced 1.0 --base-port 47200   # ログの時刻どおり（1.0 = 実時間。2.0 = 2 倍速）に全ノードへ流す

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


def timeline(log, base_port, seconds=None):
    """ログを分解して、(ログの時刻 [s]、送り先ポート、フレーム) を時刻順に並べる。
    ログの時刻は報告をサーバが受け取った時刻。1 つの報告に入っている受信は、同じ時刻に送る"""
    out = []
    t0 = log[0][0] if log else 0.0
    for t, b in log:
        if seconds is not None and t - t0 > seconds:
            break
        r = P.Report.decode(b)
        port = base_port + (0 if r.node_type == P.NODE_REF else r.node_id)
        for rec in r.records:
            aid, seq = rec.payload[2], rec.payload[3]
            frame = P.build_frame(seq, 0x1000 + aid, rec.payload)
            pkt = b"FR" + P.pack_u40(rec.rx_ts) + struct.pack("<hhB", int(round(rec.fp_pwr * 100)),
                                                                 int(round(rec.rx_pwr * 100)), len(frame)) + frame
            out.append((t - t0, port, pkt))
    return out


def run_paced(log, base_port, speed, seconds=None):
    """ログの時刻どおり（speed 倍速）に、全ノードの受信フレームをデーモンへ送る。送った数を返す"""
    tl = timeline(log, base_port, seconds)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    start = time.monotonic()
    for t, port, pkt in tl:
        d = start + t / speed - time.monotonic()
        if d > 0.002:
            time.sleep(d)
        s.sendto(pkt, ("127.0.0.1", port))
    return len(tl)


def main():
    ap = argparse.ArgumentParser(description="Feed simulated UWB frames to uwb-tagd (radio = fake)")
    ap.add_argument("--log", required=True)
    ap.add_argument("--node", help="tag:<id> または ref:<id>")
    ap.add_argument("--port", type=int, default=47201)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--base-port", type=int, default=47200)
    ap.add_argument("--rate", type=float, default=2000.0, help="frames per second per node (not paced by the log time)")
    ap.add_argument("--paced", type=float, metavar="SPEED", help="send all nodes at the log's own timing, SPEED x real time (1.0 = real time)")
    ap.add_argument("--seconds", type=float, help="with --paced: only the first N seconds of the log")
    args = ap.parse_args()

    if args.paced:
        n = run_paced(P.read_log(args.log), args.base_port, args.paced, args.seconds)
        print(f"sent {n} frames to 127.0.0.1:{args.base_port}+node (paced x{args.paced:g})")
        return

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
