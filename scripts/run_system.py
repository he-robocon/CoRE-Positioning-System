#!/usr/bin/env python3
"""システム全体を、1 本の起動口で動かす（実機なしのデモ。同じ部品を試験にも使う）

実機の構成:   Anchor（Tab5）──UWB──▶ Tag / 基準点（RPi の uwb-tagd）──UDP──▶ 測位サーバ ──▶ ダッシュボード・配信 API
このデモ:     シミュレータの電波 ──────▶ uwb-tagd（本物のプログラム）× ノード数 ──UDP──▶ 本物の測位サーバ ──▶ 同じ画面・API

違うのは「電波」だけ。uwb-tagd（疑似無線 radio = fake）とサーバは、実機で動かすものと同じプログラム。
シミュレータのログ（simulator/out/raw.log）を、受信ノードごとの「チップが受信したフレーム」に分解して、
ログの時刻どおりに各 uwb-tagd へ流す。uwb-tagd が UDP の報告を組み立ててサーバへ送る。

使い方:
  ./scripts/run_system.py demo                  # サーバと uwb-tagd を起動して、ダッシュボードを開ける状態にする
  ./scripts/run_system.py demo --speed 2        # 2 倍速
  ./scripts/run_system.py demo --open           # ブラウザでダッシュボードを開く
  ./scripts/run_system.py demo --log my.log     # 使うログを指定（実機で取ったログも可。ノードはログから読み取る）
  ./scripts/run_system.py demo --exit           # 流し終わったら止まる（試験・確認用）
  ./scripts/run_system.py real                  # 実機で動かすときの手順（コマンド）を表示する

止めるのは Ctrl+C。起動したサーバと uwb-tagd は全部止まる。
デモのサーバは、校正や基準点補正の保存先を一時フォルダにする（server/logs の本番の値を汚さない。--log-dir で指定もできる）。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(ROOT, "simulator"))
from uwbsim import protocol as P  # noqa: E402

TAGD = os.path.join(ROOT, "rpi-tagd", "uwb-tagd")
SERVER = os.path.join(ROOT, "server", "live_server.py")
BRIDGE = os.path.join(ROOT, "server", "aref_bridge.py")
DEFAULT_LOG = os.path.join(ROOT, "simulator", "out", "raw.log")
DEFAULT_CONFIG = os.path.join(ROOT, "simulator", "config", "server.yaml")


def load_feeder():
    """rpi-tagd/tools/fake_feed.py（疑似フレームの送信）を読み込む"""
    spec = importlib.util.spec_from_file_location("fake_feed", os.path.join(ROOT, "rpi-tagd", "tools", "fake_feed.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def udp_free(port: int, host: str = "127.0.0.1") -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def tcp_free(port: int) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    # 止めた直後のポートは TIME_WAIT で約 60 秒 bind できない。SO_REUSEADDR なら、待ち受け中のものがあるときだけ失敗する
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("0.0.0.0", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def find_free_block(n: int, start: int = 20000) -> int:
    """UDP のポートが n 個連続で空いている先頭を返す（試験用）"""
    for base in range(start, 60000, n + 1):
        if all(udp_free(base + i) for i in range(n)):
            return base
    raise RuntimeError("no free UDP port block")


def log_nodes(log):
    """ログに出てくる送信ノード (node_type, node_id) の一覧"""
    seen = set()
    for _, b in log:
        k = P.peek_node(b)
        if k is not None:
            seen.add(k)
    return sorted(seen)


class System:
    """測位サーバ 1 つ ＋ uwb-tagd（疑似無線）× ノード数 ＋ 疑似の電波の送り手"""

    def __init__(self, log_path=DEFAULT_LOG, config=DEFAULT_CONFIG, http_port=8080, udp_port=47100,
                 base_port=47200, log_dir=None, speed=1.0, seconds=None, quiet=False,
                 aref_mqtt=None, aref_udp_port=47101, aref_all=False):
        self.aref_all = aref_all
        self.aref_mqtt, self.aref_udp_port = aref_mqtt, aref_udp_port      # 審判システムの MQTT ブローカー（HOST[:PORT]）。None なら橋渡しは起動しない
        self.log_path, self.config = log_path, config
        self.http_port, self.udp_port, self.base_port = http_port, udp_port, base_port
        self.speed, self.seconds, self.quiet = speed, seconds, quiet
        self._own_tmp = tempfile.mkdtemp(prefix="uwb_system_")
        self.log_dir = log_dir or os.path.join(self._own_tmp, "server_logs")
        self.procs: list[tuple[str, subprocess.Popen]] = []
        self.sent = 0
        self._thread = None
        self.log = P.read_log(log_path)
        self.nodes = log_nodes(self.log)

    def say(self, msg):
        if not self.quiet:
            print(msg, flush=True)

    # ---- 起動 ----
    def ensure_built(self):
        if not os.access(TAGD, os.X_OK):
            self.say("building uwb-tagd ...")
            r = subprocess.run(["make", "-s", "-C", os.path.join(ROOT, "rpi-tagd"), "uwb-tagd"],
                               capture_output=True, text=True)
            if r.returncode != 0:
                raise RuntimeError("ERROR: could not build uwb-tagd:\n" + r.stdout + r.stderr)

    def _spawn(self, name, args, logfile):
        f = open(os.path.join(self._own_tmp, logfile), "wb")
        p = subprocess.Popen(args, stdout=f, stderr=subprocess.STDOUT, cwd=ROOT)
        self.procs.append((name, p))
        return p

    def start(self):
        for p in (self.udp_port,):
            if not udp_free(p, "0.0.0.0"):
                raise RuntimeError(f"ERROR: UDP port {p} is in use -> stop the other server, or use --udp-port")
        if not tcp_free(self.http_port):
            raise RuntimeError(f"ERROR: HTTP port {self.http_port} is in use -> stop the other server, or use --http-port")
        self.ensure_built()
        self.say(f"starting the positioning server (http {self.http_port}, udp {self.udp_port}) ...")
        server_args = [sys.executable, SERVER, "--config", self.config, "--http-port", str(self.http_port),
                       "--udp-port", str(self.udp_port), "--log-dir", self.log_dir]
        if self.aref_mqtt:
            server_args += ["--pub-udp", f"127.0.0.1:{self.aref_udp_port}"]
        self._spawn("server", server_args, "server.out")
        self.wait_http()
        if self.aref_mqtt:
            self._spawn("aref-bridge", [sys.executable, BRIDGE, "--udp", str(self.aref_udp_port), "--mqtt", self.aref_mqtt,
                                        "--live-only", "--stats-every", "5",
                                        # 疑似の Tag の名前は RED 1 などなので、枠の名前で対応づける（実機では Tag のロボット名をチームコードにする）
                                        "--select", "all" if self.aref_all else "sortie", "--match", "slot"], "aref_bridge.out")
            self.say(f"started the bridge to the referee system (position/raw -> MQTT {self.aref_mqtt})")
        for typ, nid in self.nodes:
            port = self.base_port + (0 if typ == P.NODE_REF else nid)
            conf = os.path.join(self._own_tmp, f"tagd_{'ref' if typ == P.NODE_REF else 'tag'}{nid}.conf")
            with open(conf, "w", encoding="utf-8") as f:
                f.write(f"node_type = {'ref' if typ == P.NODE_REF else 'tag'}\nnode_id = {nid}\n"
                        f"server_host = 127.0.0.1\nserver_port = {self.udp_port}\n"
                        f"radio = fake\nfake_listen_port = {port}\nstats_interval_s = 0\n")
            self._spawn(f"uwb-tagd {'ref' if typ == P.NODE_REF else 'tag'} {nid}", [TAGD, "-c", conf],
                        os.path.basename(conf) + ".out")
        self.say(f"started {len(self.nodes)} uwb-tagd daemons (fake radio, 127.0.0.1:{self.base_port}+node)")
        time.sleep(0.6)             # デーモンが UDP を待ち受けるまで
        for name, p in self.procs:
            if p.poll() is not None:
                raise RuntimeError(f"ERROR: {name} exited with code {p.returncode}\n" + self.output_of(name))

    def wait_http(self, timeout=15.0):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if self.procs and self.procs[0][1].poll() is not None:
                raise RuntimeError("ERROR: the server exited\n" + self.output_of("server"))
            try:
                self.state()
                return
            except Exception:
                time.sleep(0.2)
        raise RuntimeError("ERROR: the server did not answer\n" + self.output_of("server"))

    def output_of(self, name):
        fn = "server.out" if name == "server" else None
        if fn is None:
            return ""
        try:
            with open(os.path.join(self._own_tmp, fn), encoding="utf-8", errors="replace") as f:
                return f.read()[-2000:]
        except OSError:
            return ""

    # ---- 流す ----
    def feed(self):
        """ログを、ログの時刻どおり（speed 倍速）に全ノードの uwb-tagd へ流す。終わるまで戻らない"""
        self.sent = load_feeder().run_paced(self.log, self.base_port, self.speed, self.seconds)
        return self.sent

    def feed_async(self):
        self._thread = threading.Thread(target=self.feed, daemon=True)
        self._thread.start()

    def feed_join(self):
        if self._thread:
            self._thread.join()

    def duration(self):
        t0 = self.log[0][0]
        last = max(t for t, _ in self.log) - t0
        return min(last, self.seconds) if self.seconds else last

    # ---- 状態 ----
    def get(self, path, timeout=3.0):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.http_port}{path}", timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def state(self):
        return self.get("/api/state")

    # ---- 停止 ----
    def stop(self):
        for name, p in reversed(self.procs):
            if p.poll() is None:
                p.send_signal(signal.SIGINT if name == "server" else signal.SIGTERM)   # サーバは SIGINT でログを閉じる
        for name, p in reversed(self.procs):
            try:
                p.wait(timeout=8)
            except subprocess.TimeoutExpired:
                p.kill()
        self.procs = []

    def server_logs(self):
        """サーバが保存した生データのログ（受信した UDP 報告そのもの）"""
        try:
            names = sorted(n for n in os.listdir(self.log_dir) if n.startswith("raw_") and n.endswith(".log"))
        except OSError:
            names = []
        return [os.path.join(self.log_dir, n) for n in names]

    def cleanup(self):
        self.stop()
        shutil.rmtree(self._own_tmp, ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.cleanup()


def cmd_demo(a):
    if not os.path.exists(a.log):
        print(f"ERROR: {a.log} not found -> run: (cd simulator && python3 run_sim.py)")
        return 2
    if a.speed > 2.0:
        # Anchor パケットの通し番号（seq）は 8bit で、ログの時間で 12.8 秒ごとに一周する。サーバは「5 秒以内に同じ番号」を重複とみなす
        print(f"WARNING: speed x{a.speed:g} is too fast: the server will treat new anchor packets as duplicates "
              "(the 8-bit sequence number wraps within 5 s) -> use --speed 2 or less")
    sysm = System(a.log, a.config, a.http_port, a.udp_port, a.base_port, a.log_dir, a.speed, a.seconds,
                  aref_mqtt=a.aref_mqtt, aref_udp_port=a.aref_udp_port, aref_all=a.aref_all)
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        sysm.start()
        url = f"http://localhost:{a.http_port}/"
        print(f"\nDashboard:   {url}\nCalibration: {url}calibration\n"
              f"Feeding {sysm.duration():.0f} s of simulated radio at x{a.speed:g} -> {len(sysm.nodes)} uwb-tagd -> server\n", flush=True)
        if a.open:
            import webbrowser
            webbrowser.open(url)
        n = sysm.feed()
        print(f"\nfinished: {n} frames sent", flush=True)
        if a.exit:
            time.sleep(1.0)
            return 0
        print("The tags go STALE now (no more radio). Press Ctrl+C to stop.", flush=True)
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nstopping ...", flush=True)
        return 0
    except RuntimeError as e:
        print(e)
        return 1
    finally:
        sysm.cleanup()


def cmd_real(_a):
    print("""Running with the real hardware (no simulated radio):

  1. PC (positioning server):
       server/desktop_app.py            # or: server/start-server.sh   (prints the address to give to the RPi)
  2. Each Raspberry Pi (Tag / reference node), from rpi-tagd/setup/:
       sudo ./setup.sh --node-type tag --node-id 1 --server <PC address>
       sudo ./set-role.sh ref 100       # to turn it into the reference node
  3. Each Anchor (Tab5): flash tab5-anchor (idf.py flash), then in the console: set id N / save
  4. Check:   uwb-probe -c /etc/uwb-tagd.conf check 30 4      (on the RPi, FAIL 0)
              dashboard: ANCHORS 4/4, TAGS n/n; calibration page: antenna delay, anchor positions
  Full procedure: docs/OPERATION.md, fieldtest/BRINGUP_CHECKLIST.md""")
    return 0


def main():
    ap = argparse.ArgumentParser(description="Run the whole system from one entry point")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("demo", help="server + uwb-tagd daemons + simulated radio (no hardware)")
    d.add_argument("--log", default=DEFAULT_LOG, help="simulator log to play (default: simulator/out/raw.log)")
    d.add_argument("--config", default=DEFAULT_CONFIG, help="server config")
    d.add_argument("--speed", type=float, default=1.0, help="x real time (default 1; above 2 the server mistakes new anchor packets for duplicates)")
    d.add_argument("--seconds", type=float, help="only the first N seconds of the log")
    d.add_argument("--http-port", type=int, default=8080)
    d.add_argument("--udp-port", type=int, default=47100)
    d.add_argument("--base-port", type=int, default=47200, help="first fake-radio port of the daemons (127.0.0.1)")
    d.add_argument("--log-dir", help="where the server keeps logs and calibration (default: a temporary folder)")
    d.add_argument("--aref-mqtt", metavar="HOST[:PORT]",
                   help="also send the positions to the referee system's MQTT broker (position/raw), so they show on the pilot screens")
    d.add_argument("--aref-all", action="store_true",
                   help="with --aref-mqtt: send every robot, not only the ones the referee system has sent out (default: sortie only)")
    d.add_argument("--aref-udp-port", type=int, default=47101, help="localhost UDP port between the server and the bridge (default 47101)")
    d.add_argument("--open", action="store_true", help="open the dashboard in the browser")
    d.add_argument("--exit", action="store_true", help="stop when the log has been played")
    d.set_defaults(fn=cmd_demo)
    r = sub.add_parser("real", help="show how to run with the real hardware")
    r.set_defaults(fn=cmd_real)
    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
