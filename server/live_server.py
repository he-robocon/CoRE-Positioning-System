#!/usr/bin/env python3
"""リアルタイム測位サーバ ＋ Web ダッシュボード

Tag・基準点（uwb-tagd）からの UDP 報告を受け取り、その場で位置を計算して、
ブラウザのダッシュボードに表示する。受け取った生データはそのままログに保存する
（simulator/run_sim.py --replay / --calibrate でそのまま使える形式）。

  python3 live_server.py                                   # UDP 47100 で受信、http://localhost:8080
  python3 live_server.py --replay ../simulator/out/raw.log # 保存したログを実時間で再生（実機なしの確認用）
  python3 live_server.py --replay raw.log --speed 2 --loop

API:
  GET  /             ダッシュボード
  GET  /api/state    いまの状態（JSON）。ほかのツール（自動審判など）からも使える
  GET  /events       状態を 5Hz で流す（Server-Sent Events）
  POST /api/reset_baseline   Anchor 移動検知の基準を取り直す
  POST /api/marker   {"label": "P1"}  試験の区切り（マーカー）を記録する。ログと同じ時刻で
                     <ログ名>.markers.jsonl に保存し、fieldtest/evaluate_points.py が区間分けに使う
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "simulator"))
from uwbsim import protocol as P  # noqa: E402
from uwbsim.server import Server  # noqa: E402

WEB = os.path.join(HERE, "web")
SUPERFRAME_HZ = 20.0


def team_of(name: str) -> str:
    n = (name or "").lower()
    if "赤" in n or "red" in n:
        return "red"
    if "青" in n or "blue" in n:
        return "blue"
    return "neutral"


class Live:
    def __init__(self, cfg: dict, log_dir: str | None, mode: str):
        self.cfg = cfg
        self.mode = mode
        self.lock = threading.Lock()
        self.srv = Server(cfg)
        self.t0 = time.monotonic()
        self.bytes = 0
        self.packets = 0
        self.hist = collections.deque(maxlen=20)        # (t, 集計) 直近の履歴（レート計算用）
        self.trails = collections.defaultdict(lambda: collections.deque(maxlen=15))   # 約3秒分
        self.out_count = collections.Counter()           # Tag ごとの出力数（累計）
        self.log = None
        self.log_name = ""
        self.markers = []                                # [(server_t, label)]
        self.marker_file = None
        if log_dir:
            os.makedirs(log_dir, exist_ok=True)
            self.log_name = time.strftime("raw_%Y%m%d_%H%M%S.log")
            self.log = open(os.path.join(log_dir, self.log_name), "wb")
            self.marker_file = open(os.path.join(log_dir, self.log_name + ".markers.jsonl"), "a", encoding="utf-8")
        cal = cfg.get("calibration", {})
        self.move_thr = cal.get("move_alert_m", 0.05)

    def now(self) -> float:
        return time.monotonic() - self.t0

    def feed(self, data: bytes, server_t: float | None = None):
        t = self.now() if server_t is None else server_t
        with self.lock:
            before = {k: len(v) for k, v in self.srv.outputs.items()}
            self.srv.feed(t, data)
            for k, v in self.srv.outputs.items():
                self.out_count[k] += len(v) - before.get(k, 0)
            self.packets += 1
            self.bytes += len(data)
            if self.log:
                self.log.write(P.LOG_REC.pack(t, len(data)))
                self.log.write(data)
            # 出力の履歴が増え続けないようにする
            for o in self.srv.outputs.values():
                if len(o) > 400:
                    del o[:-200]

    # ---- 状態のスナップショット ----
    def _totals(self):
        s = self.srv
        return dict(
            anchors={a: st["count"] for a, st in s.anchor_status.items()},
            nodes={k: (ns.reports, ns.records) for k, ns in s.nodes.items()},
            tags=dict(self.out_count),
            tag_last={t: (o[-1] if o else None) for t, o in s.outputs.items()},
            packets=self.packets, bytes=self.bytes,
            ok=s.counters["ok"], reject=s.counters["reject"],
        )

    def sample(self):
        """0.2秒ごとに呼ぶ。レート計算用に累計値を記録する"""
        with self.lock:
            self.hist.append((self.now(), self._totals()))

    def snapshot(self) -> dict:
        with self.lock:
            now = self.now()
            tot = self._totals()
            # 約2秒前の集計と比べてレートを出す
            ref_t, ref = self.hist[0]
            for t, h in self.hist:
                if now - t >= 2.0:
                    ref_t, ref = t, h
            dt = max(now - ref_t, 1e-3)

            def rate(cur, old):
                return (cur - old) / dt if now - ref_t > 0.2 else 0.0

            s = self.srv
            # Anchor
            moves = s.twr.move_check(self.move_thr)
            anchors = []
            for a in self.cfg["anchors"]:
                aid = a["id"]
                st = s.anchor_status.get(aid)
                moved = [k for k, v in moves.items() if v["moved"] and aid in k]
                anchors.append(dict(
                    id=aid, pos=a["pos"][:2],
                    rate=round(rate(tot["anchors"].get(aid, 0), ref["anchors"].get(aid, 0)), 1),
                    age=round(now - st["last_t"], 2) if st else None,
                    master=bool(st and st.get("flags", 0) & P.AnchorPacket.FLAG_MASTER and now - st["last_t"] < 1),
                    sync_lost=bool(st and st.get("flags", 0) & P.AnchorPacket.FLAG_SYNC_LOST),
                    cfg_ok=bool(st is None or st.get("cfg_ver") == self.cfg["cfg_ver"]),
                    n_rx=st.get("n_rx") if st else None,
                    moved=len(moved) >= 2,      # 2ペア以上で変化 → その Anchor が動いた
                    seen=st is not None,
                ))
            # Tag
            tags = []
            for tc in self.cfg["tags"]:
                tid = tc["id"]
                ns = s.nodes.get((P.NODE_TAG, tid))
                last = tot["tag_last"].get(tid)
                x = y = sig = None
                status = "NO DATA"
                age = None
                if last is not None:
                    age = now - last[3]
                    x, y = last[1], last[2]
                    status = "TRACKING" if age < 1.0 else "STALE"
                    if age < 1.0:
                        self.trails[tid].append((round(x, 3), round(y, 3)))
                    ekf = ns.ekf if ns else None
                    if ekf is not None and ekf.P is not None:
                        sig = math.sqrt(max(ekf.P[0, 0] + ekf.P[1, 1], 0.0))
                elif ns is not None:
                    status = "ACQUIRING"
                tags.append(dict(
                    id=tid, robot=tc.get("robot", ""), team=team_of(tc.get("robot", "")),
                    x=None if x is None else round(x, 3), y=None if y is None else round(y, 3),
                    sigma=None if sig is None else round(sig, 3),
                    rate=round(rate(tot["tags"].get(tid, 0), ref["tags"].get(tid, 0)), 1),
                    age=None if age is None else round(age, 2), status=status,
                    trail=list(self.trails[tid]) if status == "TRACKING" else [],
                ))
            # 受信ノード（Tag・基準点の RPi）
            nodes = []
            for k, ns in sorted(s.nodes.items()):
                old = ref["nodes"].get(k, (0, 0))
                total = ns.reports + ns.udp_lost
                nodes.append(dict(
                    type="ref" if k[0] == P.NODE_REF else "tag", id=k[1],
                    report_hz=round(rate(ns.reports, old[0]), 1),
                    records_hz=round(rate(ns.records, old[1]), 1),
                    udp_loss=round(100.0 * ns.udp_lost / total, 2) if total else 0.0,
                    nlos=round(100.0 * ns.nlos_records / ns.records, 1) if ns.records else 0.0,
                    age=round(now - ns.last_server_t, 2),
                ))
            ref_cfg = self.cfg["reference"]
            ref_ns = s.nodes.get((P.NODE_REF, ref_cfg["id"]))
            pairs = [dict(i=k[0], j=k[1], baseline=round(v["baseline"], 4), current=round(v["current"], 4),
                          delta=round(v["delta"], 4), moved=v["moved"]) for k, v in sorted(moves.items())]
            return dict(
                mode=self.mode, t=round(now, 2), clock=time.strftime("%H:%M:%S"),
                field=[12.0, 8.0],
                anchors=anchors, tags=tags, nodes=nodes, pairs=pairs,
                reference=dict(id=ref_cfg["id"], pos=ref_cfg["pos"][:2],
                               online=bool(ref_ns and now - ref_ns.last_server_t < 1.0),
                               bias_pairs=sum(1 for b in s.bias.values() if b[1] >= self.srv.s["bias_min_samples"])),
                traffic=dict(pps=round(rate(tot["packets"], ref["packets"]), 1),
                             kbps=round(rate(tot["bytes"], ref["bytes"]) / 1000, 1)),
                solver=dict(ok_hz=round(rate(tot["ok"], ref["ok"]), 1),
                            reject_hz=round(rate(tot["reject"], ref["reject"]), 1)),
                log=self.log_name,
                markers=[dict(t=round(t, 1), label=l, ago=round(now - t, 1)) for t, l in self.markers[-5:]],
            )

    def add_marker(self, label: str):
        label = "".join(c for c in str(label).strip()[:32] if c.isprintable()) or "MARK"
        with self.lock:
            t = self.now()
            self.markers.append((t, label))
            if self.marker_file:
                self.marker_file.write(json.dumps({"t": round(t, 3), "label": label}) + "\n")
                self.marker_file.flush()
        return t, label

    def reset_baseline(self):
        with self.lock:
            self.srv.twr.reset_baseline()


# ---------------------------------------------------------------------------
def udp_loop(live: Live, host: str, port: int):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
    s.bind((host, port))
    print(f"UDP {host}:{port} で受信します", flush=True)
    while True:
        data, _ = s.recvfrom(65535)
        live.feed(data)


def replay_loop(live: Live, path: str, speed: float, loop: bool):
    log = P.read_log(path)
    print(f"再生: {path}（{len(log)} パケット、速度 x{speed}）", flush=True)
    while True:
        t_log0 = log[0][0]
        t_wall0 = live.now()
        for t, b in log:
            target = t_wall0 + (t - t_log0) / speed
            d = target - live.now()
            if d > 0:
                time.sleep(d)
            live.feed(b)
        if not loop:
            print("再生が終わりました", flush=True)
            return
        with live.lock:      # 最初から再生し直すときは、状態をリセットする
            live.srv = Server(live.cfg)
            live.hist.clear()
            live.trails.clear()
            live.out_count.clear()


def make_handler(live: Live):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                with open(os.path.join(WEB, "index.html"), "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if self.path.startswith("/fonts/"):
                p = os.path.join(WEB, self.path.lstrip("/"))
                if os.path.isfile(p) and os.path.realpath(p).startswith(os.path.realpath(WEB)):
                    with open(p, "rb") as f:
                        return self._send(200, f.read(), "font/ttf")
            if self.path == "/api/state":
                return self._send(200, json.dumps(live.snapshot()).encode(), "application/json")
            if self.path == "/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    while True:
                        self.wfile.write(b"data: " + json.dumps(live.snapshot()).encode() + b"\n\n")
                        self.wfile.flush()
                        time.sleep(0.2)
                except (BrokenPipeError, ConnectionResetError):
                    return
            self._send(404, b"not found", "text/plain")

        def do_POST(self):
            if self.path == "/api/reset_baseline":
                live.reset_baseline()
                return self._send(200, b'{"ok":true}', "application/json")
            if self.path == "/api/marker":
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    body = json.loads(self.rfile.read(n) or b"{}")
                except ValueError:
                    body = {}
                t, label = live.add_marker(body.get("label", "MARK"))
                return self._send(200, json.dumps({"ok": True, "t": t, "label": label}).encode(), "application/json")
            self._send(404, b"not found", "text/plain")

    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(HERE, "..", "simulator", "config", "server.yaml"))
    ap.add_argument("--udp-host", default="0.0.0.0")
    ap.add_argument("--udp-port", type=int, default=47100)
    ap.add_argument("--http-host", default="0.0.0.0")
    ap.add_argument("--http-port", type=int, default=8080)
    ap.add_argument("--log-dir", default=os.path.join(HERE, "logs"), help="生データの保存先（空文字で保存しない）")
    ap.add_argument("--replay", help="UDP の代わりに、保存したログを実時間で再生する")
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--loop", action="store_true")
    args = ap.parse_args()

    with open(args.config, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    mode = f"REPLAY x{args.speed:g}" if args.replay else "LIVE"
    live = Live(cfg, None if args.replay or not args.log_dir else args.log_dir, mode)
    if args.replay:
        threading.Thread(target=replay_loop, args=(live, args.replay, args.speed, args.loop), daemon=True).start()
    else:
        threading.Thread(target=udp_loop, args=(live, args.udp_host, args.udp_port), daemon=True).start()
    def sampler():
        while True:
            live.sample()
            time.sleep(0.2)

    threading.Thread(target=sampler, daemon=True).start()
    httpd = ThreadingHTTPServer((args.http_host, args.http_port), make_handler(live))
    httpd.daemon_threads = True
    print(f"ダッシュボード: http://localhost:{args.http_port}/", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if live.log:
            live.log.close()
        if live.marker_file:
            live.marker_file.close()


if __name__ == "__main__":
    main()
