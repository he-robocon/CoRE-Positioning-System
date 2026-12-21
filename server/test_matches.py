"""試合の区間の記録・切り出し・レポート・再生の試験（実機・ブローカーなし）。
生ログは常に取り続け、試合の区間だけを切り出して再生できること"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "simulator"))
import matches as MT  # noqa: E402
from uwbsim import protocol as P  # noqa: E402

fails = []


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


# ---- 1. 自動の始まり・終わり（偽の時計）----
class Clk:
    t = 100.0


tmp = tempfile.mkdtemp()
logp = os.path.join(tmp, "raw_x.log")
open(logp, "wb").close()
rec = MT.MatchRecorder(os.path.join(tmp, "matches"), logp, lambda: Clk.t, lambda: 0, lambda: None, lambda: "core-2", lambda i: f"R{i}")


def aref(phase, bridge="running"):
    return dict(enabled=True, bridge=bridge, phase=phase)


rec.auto(aref("Standby"))
check("Standby: no match", rec.active is None)
rec.auto(aref("Setting"))
check("Setting starts a match (auto)", rec.active is not None and rec.active["source"] == "auto")
Clk.t = 110.0
rec.auto(aref("Running"))
rec.on_output(1, 110.0, 1.0, 1.0)
rec.on_output(1, 110.05, 1.1, 1.0)
rec.on_output(1, 110.10, 1.2, 1.0)
rec.on_output(1, 111.10, 1.3, 1.0)        # 1 s 途切れた
rec.on_rx(2, -70.0)
rec.on_rx(2, -80.0)
check("still one match through Ready/Running/Paused", rec.active is not None and len(rec.list()) == 1)
rec.auto(aref("Finished"))
check("Finished ends the match", rec.active is None)
r = rec.report(rec.list()[0]["id"])
t1 = r["tags"][0]
check("report: distance 0.2 m (the jump after the gap is not counted)", t1["distance_m"] == 0.2 and t1["gaps"] == 1 and t1["gap_s"] == 1.0)
check("report: max speed 2 m/s", abs(t1["max_speed_mps"] - 2.0) < 0.01)
check("report: anchor power mean -75", r["anchors"][0]["rx_mean_dbm"] == -75.0 and r["anchors"][0]["rx_min_dbm"] == -80.0)
check("report csv has a row per tag", MT.report_csv(r).count("\n") == 2)
check("html report", "Match m_" in MT.report_html(r))
Clk.t = 200.0
rec.auto(aref("Setting"))
Clk.t = 205.0
rec.auto(aref(None))
check("phase unknown for a short time keeps the match", rec.active is not None)
Clk.t = 230.0
rec.auto(aref(None))
check("phase unknown for 15 s closes it", rec.active is None)
rec.start("manual")
rec.auto(aref("Finished"))
check("a manual match is not closed by the referee system", rec.active is not None)
rec.stop("test")
rec2 = MT.MatchRecorder(os.path.join(tmp, "matches"), logp, lambda: 0, lambda: 0, lambda: None, lambda: "core-2", lambda i: "")
rec2.start("manual")
rec3 = MT.MatchRecorder(os.path.join(tmp, "matches"), logp, lambda: 0, lambda: 0, lambda: None, lambda: "core-2", lambda i: "")
check("a match left open by a crashed server becomes 'interrupted'", any(m["status"] == "interrupted" for m in rec3.list()))
shutil.rmtree(tmp)

# ---- 2. 実際のサーバ: UDP で流し込み、手で区切る ----
raw = os.path.join(ROOT, "simulator", "out", "raw.log")
if not os.path.isfile(raw):
    print("SKIP server run (simulator/out/raw.log not found)")
    sys.exit(1 if fails else 0)


def free_port(kind):
    s = socket.socket(socket.AF_INET, kind)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


logdir = tempfile.mkdtemp()
http, udp = free_port(socket.SOCK_STREAM), free_port(socket.SOCK_DGRAM)
proc = subprocess.Popen([sys.executable, os.path.join(HERE, "live_server.py"), "--http-port", str(http), "--udp-port", str(udp),
                         "--log-dir", logdir, "--no-pub"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def api(path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{http}{path}", data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="GET" if body is None else "POST")
    try:
        return json.load(urllib.request.urlopen(req, timeout=15))
    except urllib.error.HTTPError as e:
        return json.loads(e.read() or b"{}")


try:
    for _ in range(50):
        try:
            api("/api/matches")
            break
        except OSError:
            time.sleep(0.2)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    packets = P.read_log(raw)
    t0 = packets[0][0]
    pos = [0]

    def feed(seconds):
        """ログの先頭から seconds 秒ぶんを、実時間の 10 倍で流す"""
        end = packets[pos[0]][0] + seconds
        wall0, log0 = time.monotonic(), packets[pos[0]][0]
        while pos[0] < len(packets) and packets[pos[0]][0] < end:
            t, b = packets[pos[0]]
            d = wall0 + (t - log0) / 10 - time.monotonic()
            if d > 0:
                time.sleep(d)
            sock.sendto(b, ("127.0.0.1", udp))
            pos[0] += 1

    feed(8)
    st = api("/api/state")
    check("state has match info and disk", st["match"]["enabled"] and st["match"]["active"] is None and st["disk"]["free_gb"] > 0)
    check("raw log is recorded from start-up (no match needed)", st["log"] and os.path.getsize(os.path.join(logdir, st["log"])) > 10000)
    r = api("/api/match/start", {"label": "test"})
    check("start a match by hand", r.get("ok") is True)
    check("a second start is refused", api("/api/match/start", {}).get("ok") is False)
    feed(12)
    st_m = api("/api/state")
    check("tags carry idle_s during a match (>= 0)", all("idle_s" in t and t["idle_s"] >= 0 for t in st_m["tags"]))
    r = api("/api/match/stop", {})
    check("idle_s is 0 outside a match", all(t["idle_s"] == 0 for t in api("/api/state")["tags"]))
    mid = r.get("id")
    check("stop the match", r.get("ok") is True)
    feed(5)
    lst = api("/api/matches")["matches"]
    check("listed as done with a duration", lst[0]["id"] == mid and lst[0]["status"] == "done" and 0.5 < lst[0]["duration_s"] < 5)       # 流し込みは実時間の 10 倍なので、12 秒ぶんが約 1.2 秒
    cut = os.path.join(logdir, "matches", mid, "raw.log")
    full = P.read_log(os.path.join(logdir, st["log"]))
    part = P.read_log(cut)
    check("cut log is a part of the raw log", 0 < len(part) < len(full))
    span = part[-1][0] - part[0][0]
    check("cut log covers the match (and the seconds before it)", lst[0]["duration_s"] <= span + 0.5 and span < full[-1][0] - full[0][0])
    rep = api(f"/api/matches/{mid}/report.json")
    check("report has tags that moved", len(rep["tags"]) >= 5 and any(t["distance_m"] > 0.5 for t in rep["tags"]) and len(rep["anchors"]) >= 3)
    csvb = urllib.request.urlopen(f"http://127.0.0.1:{http}/api/matches/{mid}/report.csv", timeout=5).read().decode()
    check("report csv", csvb.startswith("match,league,start") and csvb.count("\n") > 5)
    check("raw.log download", len(urllib.request.urlopen(f"http://127.0.0.1:{http}/api/matches/{mid}/raw.log", timeout=5).read()) == os.path.getsize(cut))
    check("unknown match -> 404", api("/api/matches/replay", {"id": "nope"}).get("ok") is not True)
    check("path tricks are refused", api("/api/matches/../../etc/passwd/report.json").get("ok") is not True)
    rp = api("/api/matches/replay", {"id": mid})
    check("replay server starts", rp.get("ok") is True)
    if rp.get("ok"):
        time.sleep(3)
        s2 = json.load(urllib.request.urlopen(f"http://127.0.0.1:{rp['port']}/api/state", timeout=5))
        check("replay server shows REPLAY with tracked tags", s2["mode"].startswith("REPLAY") and any(t["status"] == "TRACKING" for t in s2["tags"]))
    # 電波マップの保存
    sg = api("/api/signal/save", {"name": "before"})
    check("signal map saved", sg.get("ok") is True and "before" in api("/api/signal/saved")["saved"])
    sv = api("/api/signal?saved=before")
    check("saved signal map has cells and a weak count", sv["samples"] > 0 and "weak" in sv)
    check("signal csv", urllib.request.urlopen(f"http://127.0.0.1:{http}/api/signal.csv", timeout=5).read().decode().startswith("x_m,y_m,dbm"))
finally:
    proc.terminate()
    proc.wait()
    for q in subprocess.run(["pgrep", "-f", f"--replay {logdir}"], capture_output=True, text=True).stdout.split():
        os.kill(int(q), 15)
    shutil.rmtree(logdir, ignore_errors=True)

sys.exit(1 if fails else 0)
