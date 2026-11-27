#!/usr/bin/env python3
"""リアルタイム測位サーバ ＋ Web ダッシュボード

Tag・基準点（uwb-tagd）からの UDP 報告を受け取り、その場で位置を計算して、
ブラウザのダッシュボードに表示する。受け取った生データはそのままログに保存する
（simulator/run_sim.py --replay / --calibrate でそのまま使える形式）。

  python3 live_server.py                                   # UDP 47100 で受信、http://localhost:8080
  python3 live_server.py --replay ../simulator/out/raw.log # 保存したログを実時間で再生（実機なしの確認用）
  python3 live_server.py --replay raw.log --speed 2 --loop
  python3 live_server.py --replay raw.log --start 325 --http-port 8081 --bias-file logs/bias.json
      # 325 秒目から再生（ライブのサーバとは別のポート）。補正値は読み込むだけ（再生では保存しない）

基準点補正の値（基準点の RPi から学習するペアごとのバイアス）は、--bias-file（既定 logs/bias.json）に
5 秒ごとに保存し、起動時に読み込む。基準点の RPi が止まっても、サーバを起動し直しても、学習した値で
補正を続ける。保存したときの Anchor 座標・基準点の位置が設定と違えば読み込まない。

API:
  GET  /             ダッシュボード
  GET  /api/state    いまの状態（JSON）。ほかのツール（自動審判など）からも使える
  GET  /events       状態を 5Hz で流す（Server-Sent Events）
  POST /api/reset_baseline   Anchor 移動検知の基準を取り直す
  POST /api/reset_bias       基準点補正の値（ペアごとのバイアス）を消す。Anchor か基準点を置き直したあとに使う
  POST /api/field    {"w": 2.0, "h": 1.3}  ダッシュボードの図の大きさ [m] を変える（表示だけ。起動し直すと設定の field に戻る）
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
    def __init__(self, cfg: dict, log_dir: str | None, mode: str, bias_file: str | None = None,
                 bias_readonly: bool = False):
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
        # 図の大きさ [m]。設定の field で始め、画面（POST /api/field）から変えられる。表示だけで、測位には使わない。
        # 変えた値はサーバを起動し直すと設定の値に戻る
        self.field = [float(v) for v in cfg.get("field", [12.0, 8.0])]
        self.marker_file = None
        if log_dir:
            os.makedirs(log_dir, exist_ok=True)
            self.log_name = time.strftime("raw_%Y%m%d_%H%M%S.log")
            self.log = open(os.path.join(log_dir, self.log_name), "wb")
            self.marker_file = open(os.path.join(log_dir, self.log_name + ".markers.jsonl"), "a", encoding="utf-8")
        cal = cfg.get("calibration", {})
        self.move_thr = cal.get("move_alert_m", 0.05)
        # 基準点補正の値の保存先
        self.bias_file = bias_file
        self.bias_readonly = bias_readonly   # 再生のときは読み込むだけで、保存しない
        self.bias_loaded = None              # 読み込んだ値（再生をくり返すときに入れ直す）
        self.bias_saved_at = None        # 最後に保存（または読み込み）した時刻の文字列
        self.bias_note = None            # 読み込まなかった理由など
        self._bias_saved_n = None
        if bias_file and os.path.exists(bias_file):
            try:
                with open(bias_file, encoding="utf-8") as f:
                    state = json.load(f)
                self.bias_note = self.srv.load_bias(state)
                if self.bias_note is None:
                    self.bias_loaded = state
                    self.bias_saved_at = state.get("saved_at", "?")
                    self._bias_saved_n = self._bias_counts()
            except (OSError, ValueError, TypeError, KeyError) as e:
                self.bias_note = f"cannot read {bias_file}: {e}"
            msg = (f"基準点補正の値を読み込みました: {bias_file}（{len(self.srv.bias)} ペア、{self.bias_saved_at}）"
                   if self.bias_note is None else f"基準点補正の値を読み込みません: {self.bias_note}")
            print(msg, flush=True)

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
                field=list(self.field),                                      # 図の大きさ [m]
                anchors=anchors, tags=tags, nodes=nodes, pairs=pairs,
                reference=dict(id=ref_cfg["id"], pos=ref_cfg["pos"][:2],
                               online=bool(ref_ns and now - ref_ns.last_server_t < 1.0),
                               correction=bool(s.ref_corr),
                               bias_pairs=sum(1 for b in s.bias.values() if b[1] >= self.srv.s["bias_min_samples"]),
                               bias=[dict(i=k[0], j=k[1], m=round(b[0], 4), n=b[1]) for k, b in sorted(s.bias.items())],
                               saved_at=self.bias_saved_at, note=self.bias_note),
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

    def set_field(self, w, h) -> list:
        """図の大きさ [m] を変える。0.1〜100 m の範囲でなければ ValueError（元のまま）"""
        try:
            w, h = float(w), float(h)
        except (TypeError, ValueError):
            raise ValueError("field must be numbers") from None
        if not (0.1 <= w <= 100 and 0.1 <= h <= 100):      # nan もここで弾く
            raise ValueError("field must be 0.1 to 100 m")
        with self.lock:
            self.field = [round(w, 3), round(h, 3)]
            return list(self.field)

    def reset_baseline(self):
        with self.lock:
            self.srv.twr.reset_baseline()

    # ---- 基準点補正の値 ----
    def _bias_counts(self):
        return tuple(sorted((k, b[1]) for k, b in self.srv.bias.items()))

    def save_bias(self) -> bool:
        """補正値が変わっていればファイルに保存する（書きかけのファイルを残さないよう、一時ファイル → 名前の変更）"""
        if not self.bias_file or self.bias_readonly:
            return False
        with self.lock:
            n = self._bias_counts()
            if not n or n == self._bias_saved_n:
                return False
            state = self.srv.bias_state()
            state["saved_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        d = os.path.dirname(os.path.abspath(self.bias_file))
        os.makedirs(d, exist_ok=True)
        tmp = self.bias_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=1)
        os.replace(tmp, self.bias_file)
        self._bias_saved_n = n
        self.bias_saved_at = state["saved_at"]
        return True

    def reset_bias(self):
        with self.lock:
            self.srv.reset_bias()
            self._bias_saved_n = None
            self.bias_saved_at = None
            self.bias_note = None
        if self.bias_file and os.path.exists(self.bias_file):
            os.remove(self.bias_file)


# ---------------------------------------------------------------------------
def udp_loop(live: Live, host: str, port: int):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
    s.bind((host, port))
    print(f"UDP {host}:{port} で受信します", flush=True)
    while True:
        data, _ = s.recvfrom(65535)
        live.feed(data)


def replay_loop(live: Live, path: str, speed: float, loop: bool, start: float = 0.0):
    log = P.read_log(path)
    if start > 0 and log:
        t_first = log[0][0]
        log = [(t, b) for t, b in log if t >= t_first + start]   # 途中から（それより前は使わない）
    if not log:
        print("再生するデータがありません", flush=True)
        return
    print(f"再生: {path}（{len(log)} パケット、速度 x{speed}、{start:g} 秒目から）", flush=True)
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
            if live.bias_loaded is not None:
                live.srv.load_bias(live.bias_loaded)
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
            if self.path == "/api/reset_bias":
                live.reset_bias()
                return self._send(200, b'{"ok":true}', "application/json")
            if self.path == "/api/marker":
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    body = json.loads(self.rfile.read(n) or b"{}")
                except ValueError:
                    body = {}
                t, label = live.add_marker(body.get("label", "MARK"))
                return self._send(200, json.dumps({"ok": True, "t": t, "label": label}).encode(), "application/json")
            if self.path == "/api/field":
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    body = json.loads(self.rfile.read(n) or b"{}")
                    field = live.set_field(body.get("w"), body.get("h"))
                except (ValueError, AttributeError) as e:
                    return self._send(400, json.dumps({"ok": False, "error": str(e)}).encode(), "application/json")
                return self._send(200, json.dumps({"ok": True, "field": field}).encode(), "application/json")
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
    ap.add_argument("--start", type=float, default=0.0, help="再生: ログの先頭から何秒目から再生するか")
    ap.add_argument("--bias-file", default=None,
                    help="基準点補正の値の保存先（既定: <log-dir>/bias.json、空文字で保存しない。再生のときは使わない）")
    args = ap.parse_args()

    with open(args.config, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    mode = f"REPLAY x{args.speed:g}" if args.replay else "LIVE"
    bias_file = args.bias_file
    if bias_file is None:
        bias_file = os.path.join(args.log_dir, "bias.json") if args.log_dir else ""
    if args.replay:
        # 再生: --bias-file を指定したときだけ、補正値を読み込む（保存はしない）
        live = Live(cfg, None, mode, bias_file=args.bias_file or None, bias_readonly=True)
    else:
        live = Live(cfg, args.log_dir or None, mode, bias_file=bias_file or None)
    if args.replay:
        threading.Thread(target=replay_loop, args=(live, args.replay, args.speed, args.loop, args.start),
                         daemon=True).start()
    else:
        threading.Thread(target=udp_loop, args=(live, args.udp_host, args.udp_port), daemon=True).start()
    def sampler():
        k = 0
        while True:
            live.sample()
            k += 1
            if k % 25 == 0:          # 5 秒ごとに、補正値が変わっていれば保存する
                try:
                    live.save_bias()
                except OSError as e:
                    print(f"基準点補正の値を保存できません: {e}", flush=True)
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
