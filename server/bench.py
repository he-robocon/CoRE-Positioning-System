#!/usr/bin/env python3
"""測位サーバの負荷試験（本番相当: Anchor 6・Tag 10・基準点 1 → 11 ノード × 20Hz の UDP）

シミュレータのログ（simulator/out/raw.log、60 秒・約 13000 パケット）を、実時間の N 倍の速さで流して、
サーバ（live_server.Live）が追いつけるかを測る。2 通りの測り方がある:

  direct  Live.feed() に直接入れて、1 件あたりの処理時間と「何倍速まで追いつくか」を測る（ネットワークなし）
  udp     別プロセスから本物の UDP で、実時間の N 倍の速さで送り、受信から位置を出すまでの遅れと取りこぼしを測る
          （遅れは、カーネルが UDP を受け取った時刻 → Live.feed() が終わった時刻。受信の待ち行列も入る）

使い方:
  python3 server/bench.py                          # direct を最高速で 1 回、udp を 1・3・5 倍速で測って表にする
  python3 server/bench.py --mode direct            # direct だけ
  python3 server/bench.py --mode udp --speeds 1,3,6
  python3 server/bench.py --profile                # direct を cProfile にかけて、重い関数を表示する
  python3 server/bench.py --dump out.npz           # 位置の出力を保存（計算を変えていないことの確認用）
  python3 server/bench.py --check out.npz          # 保存した出力と 1e-9 m 以内で一致するか確かめる
  python3 server/bench.py --quick                  # 短い（先頭 20 秒）で測る（テスト用）

合格の目安（docs/tasks/T02）: 3 倍速以上を処理でき、遅れの p99 が 50ms 以下。
"""
from __future__ import annotations

import argparse
import os
import platform
import socket
import struct
import subprocess
import sys
import threading
import time

import numpy as np
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import live_server as L  # noqa: E402

P = L.P
DEFAULT_LOG = os.path.join(HERE, "..", "simulator", "out", "raw.log")
DEFAULT_CFG = os.path.join(HERE, "..", "simulator", "config", "server.yaml")
GOAL_SPEED = 3.0            # 合格: これ以上の倍速で追いつく
GOAL_P99_MS = 50.0          # 合格: 受信から位置を出すまでの遅れの p99 [ms]
SNAPSHOT_PERIOD = 0.2       # ダッシュボード（SSE 5Hz）1 人分
ROBOTS_PERIOD = 0.05        # 配信 API（20Hz）1 人分


def pct(a, q):
    return float(np.percentile(a, q)) if len(a) else float("nan")


def machine_info() -> str:
    cpu = "?"
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("model name"):
                    cpu = line.split(":", 1)[1].strip()
                    break
    except OSError:
        cpu = platform.processor() or "?"
    return (f"{cpu} x{os.cpu_count()} / {platform.system()} {platform.release()} / "
            f"Python {platform.python_version()} / numpy {np.__version__}")


def load(cfg_path, log_path, seconds):
    with open(cfg_path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    log = P.read_log(log_path)
    if seconds:
        t0 = log[0][0]
        log = [(t, b) for t, b in log if t - t0 <= seconds]
    return cfg, log


def new_live(cfg):
    live = L.Live(cfg, None, "BENCH")
    live.note = lambda text: None        # 新しい Tag などのお知らせを端末に出さない（表が読めなくなる）
    return live


def outputs_of(live):
    """Tag ごとの位置の出力を、Live が間引く前の形で集める（feed のたびに差分を取る）ための入れ物は別にある。ここは今あるぶん"""
    return {k: list(v) for k, v in live.srv.outputs.items()}


class Collector:
    """feed のたびに、増えた出力を溜める（Live は 400 件を超えると古いものを捨てるため）"""

    def __init__(self, live):
        self.live = live
        self.rows = {}
        self.before = {}

    def pre(self):
        self.before = {k: len(v) for k, v in self.live.srv.outputs.items()}

    def post(self):
        for k, v in self.live.srv.outputs.items():
            n0 = self.before.get(k, 0)
            if len(v) < n0:         # Live が古い出力を捨てた
                n0 = 0
            for o in v[n0:]:
                self.rows.setdefault(k, []).append((float(o[0]), float(o[1]), float(o[2])))

    def array(self):
        out = {}
        for k, rows in sorted(self.rows.items()):
            out[f"tag{k}"] = np.array(rows, dtype=float)
        return out


def run_direct(cfg, log, collect=False):
    """Live.feed に直接入れて、最高速で処理する。(結果の dict, 出力 or None)"""
    live = new_live(cfg)
    col = Collector(live) if collect else None
    t0 = log[0][0]
    feed_dt = []
    snap_dt = []
    rob_dt = []
    next_snap = next_rob = next_sample = 0.0
    cpu0, wall0 = time.process_time(), time.perf_counter()
    for t, b in log:
        ts = t - t0
        if col:
            col.pre()
        a = time.perf_counter()
        live.feed(b, server_t=ts)
        feed_dt.append(time.perf_counter() - a)
        if col:
            col.post()
        if ts >= next_sample:
            live.now = (lambda x=ts: x)
            live.sample()
            next_sample = ts + 0.2
        if ts >= next_snap:                 # ダッシュボード 1 人分
            a = time.perf_counter()
            live.snapshot()
            snap_dt.append(time.perf_counter() - a)
            next_snap = ts + SNAPSHOT_PERIOD
        if ts >= next_rob:                  # 配信 API 1 人分
            a = time.perf_counter()
            live.robots_state()
            rob_dt.append(time.perf_counter() - a)
            next_rob = ts + ROBOTS_PERIOD
    wall = time.perf_counter() - wall0
    cpu = time.process_time() - cpu0
    dur = log[-1][0] - t0
    res = dict(
        packets=len(log), log_s=dur, wall_s=wall, cpu_s=cpu, speed=dur / wall,
        feed_mean_ms=1e3 * float(np.mean(feed_dt)), feed_p50_ms=1e3 * pct(feed_dt, 50),
        feed_p99_ms=1e3 * pct(feed_dt, 99), feed_max_ms=1e3 * max(feed_dt),
        snap_mean_ms=1e3 * float(np.mean(snap_dt)), snap_max_ms=1e3 * max(snap_dt),
        rob_mean_ms=1e3 * float(np.mean(rob_dt)),
        cpu_at_1x_pct=100.0 * cpu / dur,
    )
    return res, (col.array() if col else None)


# ---------------------------------------------------------------------------------------------
# UDP
# ---------------------------------------------------------------------------------------------
SO_TIMESTAMPNS = getattr(socket, "SO_TIMESTAMPNS", 35)


def sender_main(host, port, speed, log_path, seconds):
    """別プロセス: ログの時刻どおり（speed 倍速）に UDP を送る。最後に「送った数」を標準出力に出す"""
    log = P.read_log(log_path)
    t0 = log[0][0]
    if seconds:
        log = [(t, b) for t, b in log if t - t0 <= seconds]
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.connect((host, port))
    start = time.perf_counter()
    for t, b in log:
        target = start + (t - t0) / speed
        while True:
            d = target - time.perf_counter()
            if d <= 0:
                break
            time.sleep(d * 0.5 if d > 0.0005 else 0)
        s.send(b)
    print(len(log), flush=True)


def run_udp(cfg, log_path, speed, seconds):
    live = new_live(cfg)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
    try:
        sock.setsockopt(socket.SOL_SOCKET, SO_TIMESTAMPNS, 1)
        kernel_ts = True
    except OSError:
        kernel_ts = False
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(0.5)
    port = sock.getsockname()[1]
    lat = []
    got = 0
    stop = threading.Event()

    def periodic():           # ダッシュボードと配信 API を 1 人ずつ繋いだときの負荷
        n = 0
        while not stop.is_set():
            time.sleep(ROBOTS_PERIOD)
            n += 1
            try:
                live.robots_state()
                if n % int(SNAPSHOT_PERIOD / ROBOTS_PERIOD) == 0:
                    live.sample()
                    live.snapshot()
            except Exception as e:      # ベンチを止めない
                print("periodic error:", e, file=sys.stderr)

    th = threading.Thread(target=periodic, daemon=True)
    proc = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--send", "127.0.0.1", str(port), repr(speed),
                             log_path, str(seconds or 0)], stdout=subprocess.PIPE, text=True)
    th.start()
    cpu0, wall0 = time.process_time(), time.perf_counter()
    idle_after_exit = 0
    while True:
        try:
            data, anc, _flags, addr = sock.recvmsg(65535, 256)
        except socket.timeout:
            if proc.poll() is not None:
                idle_after_exit += 1
                if idle_after_exit >= 2:
                    break
            continue
        rx = None
        if kernel_ts:
            for level, typ, d in anc:
                if level == socket.SOL_SOCKET and typ == SO_TIMESTAMPNS and len(d) >= 16:
                    sec, nsec = struct.unpack("ll", d[:16])
                    rx = sec + nsec * 1e-9
        if rx is None:
            rx = time.time()
        live.feed(data, addr=addr)
        lat.append(time.time() - rx)
        got += 1
    wall = time.perf_counter() - wall0
    cpu = time.process_time() - cpu0
    stop.set()
    sent = int((proc.communicate()[0] or "0").strip().splitlines()[-1])
    return dict(speed=speed, sent=sent, got=got, lost=sent - got, wall_s=wall, cpu_pct=100.0 * cpu / wall,
                lat_p50_ms=1e3 * pct(lat, 50), lat_p99_ms=1e3 * pct(lat, 99), lat_max_ms=1e3 * max(lat),
                kernel_ts=kernel_ts)


# ---------------------------------------------------------------------------------------------
def print_direct(r):
    print("\n[direct] Live.feed() at full speed (plus one dashboard client and one API client)")
    print(f"  packets               {r['packets']}   (log {r['log_s']:.1f} s)")
    print(f"  wall time             {r['wall_s']:.2f} s   -> {r['speed']:.1f}x real time")
    print(f"  per report            mean {r['feed_mean_ms']:.3f} ms   p50 {r['feed_p50_ms']:.3f} ms   "
          f"p99 {r['feed_p99_ms']:.3f} ms   max {r['feed_max_ms']:.2f} ms")
    print(f"  snapshot() (dashboard) mean {r['snap_mean_ms']:.2f} ms   max {r['snap_max_ms']:.2f} ms")
    print(f"  robots_state() (API)  mean {r['rob_mean_ms']:.3f} ms")
    print(f"  CPU at 1x real time   {r['cpu_at_1x_pct']:.1f} % of one core")


def print_udp(rows):
    print("\n[udp] real UDP from another process, paced at N x real time")
    print("  speed |   sent    got  lost | CPU %  | latency p50 [ms]   p99 [ms]   max [ms]")
    for r in rows:
        print(f"  {r['speed']:4.1f}x | {r['sent']:6d} {r['got']:6d} {r['lost']:5d} | {r['cpu_pct']:5.1f}  | "
              f"{r['lat_p50_ms']:16.2f} {r['lat_p99_ms']:10.2f} {r['lat_max_ms']:10.2f}")
    if rows and not rows[0]["kernel_ts"]:
        print("  note: kernel timestamps unavailable; latency excludes time waiting in the socket buffer")


def verdict(direct, udp_rows):
    ok = True
    print("\n[result]")
    if direct:
        good = direct["speed"] >= GOAL_SPEED
        ok &= good
        print(f"  {'PASS' if good else 'FAIL'}: direct throughput {direct['speed']:.1f}x (goal >= {GOAL_SPEED:g}x)")
    for r in udp_rows:
        if r["speed"] >= GOAL_SPEED - 1e-9:
            good = r["lat_p99_ms"] <= GOAL_P99_MS and r["lost"] == 0
            ok &= good
            print(f"  {'PASS' if good else 'FAIL'}: udp {r['speed']:g}x latency p99 {r['lat_p99_ms']:.1f} ms "
                  f"(goal <= {GOAL_P99_MS:g} ms), lost {r['lost']}")
    return ok


def main():
    ap = argparse.ArgumentParser(description="Load test for the positioning server (11 nodes x 20 Hz)")
    ap.add_argument("--log", default=DEFAULT_LOG, help="raw log made by the simulator")
    ap.add_argument("--config", default=DEFAULT_CFG)
    ap.add_argument("--mode", choices=["both", "direct", "udp"], default="both")
    ap.add_argument("--speeds", default="1,3,5", help="UDP speeds (x real time), comma separated")
    ap.add_argument("--quick", action="store_true", help="use only the first 20 s of the log")
    ap.add_argument("--seconds", type=float, default=0.0, help="use only the first N s of the log")
    ap.add_argument("--profile", action="store_true", help="run direct mode under cProfile and print the heaviest functions")
    ap.add_argument("--dump", metavar="NPZ", help="save the position outputs")
    ap.add_argument("--check", metavar="NPZ", help="compare the position outputs with a saved file (<= 1e-9 m)")
    ap.add_argument("--send", nargs=5, metavar=("HOST", "PORT", "SPEED", "LOG", "SECONDS"), help=argparse.SUPPRESS)
    a = ap.parse_args()

    if a.send:
        host, port, speed, logp, secs = a.send
        sender_main(host, int(port), float(speed), logp, float(secs) or None)
        return 0

    seconds = 20.0 if a.quick else (a.seconds or None)
    if not os.path.exists(a.log):
        print(f"ERROR: {a.log} not found -> run: (cd simulator && python3 run_sim.py)")
        return 2
    cfg, log = load(a.config, a.log, seconds)
    print(f"machine: {machine_info()}")
    print(f"log: {a.log}  ({len(log)} packets, {log[-1][0] - log[0][0]:.1f} s)")

    ok = True
    direct = None
    if a.mode in ("both", "direct") or a.dump or a.check or a.profile:
        want = bool(a.dump or a.check)
        if a.profile:
            import cProfile
            import pstats
            pr = cProfile.Profile()
            pr.enable()
            direct, arr = run_direct(cfg, log, want)
            pr.disable()
            print_direct(direct)
            print("\n[profile] top 25 by cumulative time (profiling makes everything slower)")
            pstats.Stats(pr).sort_stats("cumulative").print_stats(25)
        else:
            direct, arr = run_direct(cfg, log, want)
            print_direct(direct)
        if a.dump:
            np.savez_compressed(a.dump, **arr)
            print(f"\nsaved outputs: {a.dump} ({sum(len(v) for v in arr.values())} fixes)")
        if a.check:
            ref = np.load(a.check)
            worst = 0.0
            same = set(ref.files) == set(arr)
            for k in ref.files:
                if k in arr and ref[k].shape == arr[k].shape:
                    worst = max(worst, float(np.abs(ref[k] - arr[k]).max()))
                else:
                    same = False
            good = same and worst <= 1e-9
            ok &= good
            print(f"\n{'PASS' if good else 'FAIL'}: outputs vs {a.check}: max difference {worst:.3g} (goal <= 1e-9)"
                  + ("" if same else "  (different number of fixes / tags)"))
    udp_rows = []
    if a.mode in ("both", "udp") and not (a.profile or a.dump or a.check):
        for sp in [float(x) for x in a.speeds.split(",") if x.strip()]:
            udp_rows.append(run_udp(cfg, a.log, sp, seconds))
        print_udp(udp_rows)
    if not (a.profile or a.dump or a.check):
        ok &= verdict(direct, udp_rows)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
