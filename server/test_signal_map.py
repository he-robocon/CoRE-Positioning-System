"""受信電波強度のマップの試験（マスへの積み上げ・Anchor ごと・平均・フィールド変更・ログ再生のサーバで /api/signal）"""
import json
import os
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from signal_map import SignalMap  # noqa: E402

fails = []


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


m = SignalMap((4.0, 2.0), cell=0.5)
e = m.export()
check("empty map has no values", e["nx"] == 8 and e["ny"] == 4 and all(v is None for r in e["cells"] for v in r))
m.add(1, 0.6, 1.1, -60.0)
m.add(2, 0.6, 1.1, -80.0)
check("cell index (x=0.6 -> 1, y=1.1 -> 2)", m.export(1)["cells"][2][1] == -60)
check("ALL = mean of the Anchors heard there", m.export()["cells"][2][1] == -70)
check("other cells stay empty", m.export()["cells"][0][0] is None)
m.add(1, 0.6, 1.1, -70.0)
check("moving average moves toward the new value (-60 -> -63)", m.export(1)["cells"][2][1] == -63)
m.add(1, 99.0, 1.0, -50.0)
m.add(1, 1.0, 1.0, float("nan"))
check("outside the field / NaN ignored", m.samples == 3)
m.set_field((4.0, 2.0))
check("same field keeps data", m.samples == 3)
m.set_field((6.0, 2.0))
check("new field size clears", m.samples == 0 and m.export()["nx"] == 12)
m.add(3, 1.0, 1.0, -60.0)
m.reset()
check("reset clears", m.export()["cells"][2][2] is None)

# ログ再生のサーバ（実機・ブローカーなし）
raw = os.path.join(HERE, "..", "simulator", "out", "raw.log")
if os.path.isfile(raw):
    port = 18090
    proc = subprocess.Popen([sys.executable, os.path.join(HERE, "live_server.py"), "--replay", raw, "--speed", "20", "--http-port", str(port),
                             "--udp-port", "47195", "--log-dir", "", "--no-pub"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        def get(path):
            return json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=3))
        d = None
        for _ in range(100):
            time.sleep(0.2)
            try:
                d = get("/api/signal")
                if d["samples"] > 200:
                    break
            except OSError:
                pass
        vals = [v for r in d["cells"] for v in r if v is not None] if d else []
        check("replay fills cells with plausible dBm", len(vals) > 20 and all(-110 < v < -30 for v in vals))
        check("anchors listed", len(d["anchors"]) >= 3)
        one = get(f"/api/signal?anchor={d['anchors'][0]}")
        check("per-Anchor request", one["anchor"] == d["anchors"][0])
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/signal/reset", method="POST", data=b"{}", headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=3).read()
        check("reset via API", get("/api/signal")["samples"] < d["samples"])
        try:
            get("/api/signal?anchor=x")
            check("bad anchor -> 400", False)
        except urllib.error.HTTPError as ex:
            check("bad anchor -> 400", ex.code == 400)
    finally:
        proc.terminate()
        proc.wait()
else:
    print("SKIP replay (simulator/out/raw.log not found)")

sys.exit(1 if fails else 0)
