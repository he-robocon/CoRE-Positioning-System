"""審判システムの生存表示（橋渡しの状態ファイル → 測位サーバの /api/state の aref）の試験。実機・ブローカー不要"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import aref_bridge as B  # noqa: E402
import aref_status as ARS  # noqa: E402

fails = []


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


class Pub:
    connected = True


class Clock:
    t = 100.0

    def __call__(self):
        return self.t


clk = Clock()
tr = B.SortieTracker(5.0, clock=clk)
check("never heard -> down", B.build_status(tr, Pub(), "h:1")["referee"] == "down")
tr.on_message("game/playerView", json.dumps(dict(robotStatus=[], gamePhase="Running")).encode())
st = B.build_status(tr, Pub(), "h:1")
check("playerView arrived -> alive + phase", st["referee"] == "alive" and st["phase"] == "Running")
clk.t += 6
check("5 s without playerView -> down", B.build_status(tr, Pub(), "h:1")["referee"] == "down")
check("not reading playerView -> unknown", B.build_status(None, Pub(), "h:1")["referee"] == "unknown")

d = tempfile.mkdtemp()
path = os.path.join(d, "aref_status.json")
check("no path -> disabled", ARS.read(None)["enabled"] is False)
check("missing file -> bridge stopped", ARS.read(path)["bridge"] == "stopped" and ARS.read(path)["referee"] is None)
B.write_status(path, B.build_status(tr, Pub(), "h:1", now=1000.0))
r = ARS.read(path, now=1001.0)
check("fresh file -> running, referee down", r["bridge"] == "running" and r["referee"] == "down" and r["broker"] == "h:1")
check("old file -> bridge stopped", ARS.read(path, now=1010.0)["bridge"] == "stopped")
open(path, "w").write("{broken")
check("broken file -> bridge stopped", ARS.read(path, now=1001.0)["bridge"] == "stopped")

sys.exit(1 if fails else 0)
