#!/usr/bin/env python3
"""サーバのログから、1台のノードが受信したフレームを取り出してテキストにする（uwb-probe check の試験用）

  python3 log_to_frames.py LOG --node 1 [--type tag|ref] --out frames.txt
出力: 1行目 "# duration <秒>"、以降 "rx_ts fp_pwr rx_pwr payload(hex)"
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "simulator"))
from uwbsim import protocol as P  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("log")
ap.add_argument("--node", type=int, default=1)
ap.add_argument("--type", choices=["tag", "ref"], default="tag")
ap.add_argument("--out", required=True)
a = ap.parse_args()
nt = P.NODE_TAG if a.type == "tag" else P.NODE_REF
lines, t0, t1 = [], None, None
for t, b in P.read_log(a.log):
    rep = P.Report.decode(b)
    if rep.node_type != nt or rep.node_id != a.node:
        continue
    t0 = t if t0 is None else t0
    t1 = t
    for r in rep.records:
        lines.append(f"{r.rx_ts} {r.fp_pwr:.2f} {r.rx_pwr:.2f} {r.payload.hex()}")
with open(a.out, "w") as f:
    f.write(f"# duration {(t1 - t0) if t0 is not None else 0:.3f}\n")
    f.write("\n".join(lines) + "\n")
print(f"{len(lines)} frames -> {a.out}")
