#!/usr/bin/env python3
"""ダミー（何も接続されていないときに、動くロボットを出す）のテスト。実機なし
  python3 test_dummy.py ../simulator/out/raw.log

測位サーバ（live_server.Live）のダミーの切り替え、ダッシュボードの API（POST /api/dummy）、配信（/api/robots）、
本物のデータが来たときの扱い（ダミーは本物と混ぜない）を確かめる。
"""
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dummy as DM  # noqa: E402
import live_server as L  # noqa: E402
import publish as PUB  # noqa: E402

fails = 0


def check(c, msg):
    global fails
    print(("  ok   " if c else "  FAIL ") + msg)
    fails += 0 if c else 1


def raises(exc, f, *a, **k):
    try:
        f(*a, **k)
    except exc:
        return True
    except Exception:
        return False
    return False


cfg = yaml.safe_load(open(os.path.join(HERE, "..", "simulator", "config", "server.yaml"), encoding="utf-8"))
log = L.P.read_log(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "simulator", "out", "raw.log"))
tmp = tempfile.mkdtemp()


def new_live(**kw):
    live = L.Live(cfg, None, "LIVE", bias_file=os.path.join(tmp, "b.json"), calib_file=os.path.join(tmp, "c.json"), **kw)
    live.sample()
    return live


print("[ダミーの部品（server/dummy.py）]")
rs = DM.DummyFrames(5, (12.0, 8.0)).robots(10.0)
check(len(rs) == 10 and [r["name"] for r in rs][:2] == ["RED 1", "RED 2"], "robots(t): 赤 5・青 5 台のロボットの行（フレームは作らない）")

print("[何も接続されていないとき]")
live = new_live()
st = live.snapshot()
check(st["dummy"] == dict(on=False, available=True, reason=""), f"ダミーは使える・まだ切れている: {st['dummy']}")
check(st["mode"] == "LIVE" and all(t["status"] == "NO DATA" for t in st["tags"]), "切れている間は、何も出ない（今までどおり）")
check(live.set_dummy(True)["on"] is True, "set_dummy(True) で入る")
st = live.snapshot()
check(st["mode"] == "DUMMY" and st["dummy"]["on"], f"モードが DUMMY になる（画面の右上に出る）: {st['mode']}")
check(all(t["status"] == "TRACKING" and t["x"] is not None and 0 < t["x"] < 12 and 0 < t["y"] < 8 for t in st["tags"]) and len(st["tags"]) == 10,
      "設定の Tag 10 台が、フィールドの中を動いている")
check([t["robot"] for t in st["tags"]] == [f"{c} {i}" for c in ("RED", "BLUE") for i in range(1, 6)], "ロボット名は設定のとおり（RED 1〜5・BLUE 1〜5）")
check(all(t["rate"] > 0 and t["heading"] is not None for t in st["tags"]), "レート・向きも出る")
check(all(len(t["trail"]) >= 1 for t in st["tags"]), "軌跡も描ける")
st2 = live.snapshot()
import time  # noqa: E402
time.sleep(0.3)
st3 = live.snapshot()
check(any(a["x"] != b["x"] for a, b in zip(st2["tags"], st3["tags"])), "時間がたつと位置が動く")

print("[配信（全ロボットの位置）にも出る]")
rb = live.robots_state()
check(rb["mode"] == "DUMMY" and all(r["status"] == "TRACKING" for r in rb["robots"]), "robots_state のモードは DUMMY")
fr = PUB.build_frame(rb, 1, 1700000000.0)
check(fr["mode"] == "DUMMY" and all(r["quality"] == "ok" for r in fr["robots"]) and len(fr["robots"]) == 10,
      f"配信フレームの mode は DUMMY（--live-only の橋渡しは送らない）。10 台とも ok: {[r['quality'] for r in fr['robots']][:3]}…")
check(all(r["x"] is not None and r["heading_deg"] is not None and r["speed_mps"] is not None for r in fr["robots"]), "位置・速度・進行方向が入る")

print("[Tag の名前がチームコードのとき（審判システムの出撃登録に合わせた運用）も、ダミーが出る]")
import copy  # noqa: E402
cfg_save = cfg
cfg = copy.deepcopy(cfg_save)
codes = ["RKGR", "FRCI", "RKMS", "FLBR"]
cfg["tags"] = [dict(t, robot=codes[i]) for i, t in enumerate(cfg["tags"][:4])]
live = new_live()
live.set_dummy(True)
st = live.snapshot()
check([t["robot"] for t in st["tags"]] == codes and all(t["status"] == "TRACKING" and 0 < t["x"] < 12 for t in st["tags"]),
      f"RED 1 などの名前でない Tag（{codes}）にも、動くダミーが 1 つずつ出る")
check(len({(t["x"], t["y"]) for t in st["tags"]}) == 4, "Tag ごとに別の動き（同じ位置に重ならない）")
fr = PUB.build_frame(live.robots_state(), 1, 1700000000.0)
check(fr["mode"] == "DUMMY" and [r["name"] for r in fr["robots"]] == codes and all(r["quality"] == "ok" for r in fr["robots"]),
      "配信フレームの mode は DUMMY、ロボット名はチームコードのまま（橋渡しがチームコードで出撃枠に対応づけられる）")
cfg = cfg_save

print("[切る]")
check(live.set_dummy(False)["on"] is False, "set_dummy(False) で切れる")
st = live.snapshot()
check(st["mode"] == "LIVE" and all(t["status"] == "NO DATA" for t in st["tags"]), "切ったらダミーは消える")
check(live.robots_state()["mode"] == "LIVE", "配信のモードも戻る")

print("[本物のデータが来ているときは、使えない（混ぜない）]")
live = new_live()
t0 = log[0][0]
for t, b in log[:300]:
    live.now = (lambda tt=t - t0: tt)
    live.feed(b)
live.sample()
st = live.snapshot()
check(st["dummy"]["available"] is False and "real" in st["dummy"]["reason"].lower(), f"使えない・理由が出る: {st['dummy']}")
check(raises(ValueError, live.set_dummy, True) and not live.snapshot()["dummy"]["on"], "入れようとすると断る（本物の測位は変わらない）")
check(live.snapshot()["mode"] == "LIVE", "モードも LIVE のまま")

print("[ダミーの途中で本物のデータが来たら、自動で切れる]")
live = new_live()
live.set_dummy(True)
check(live.snapshot()["mode"] == "DUMMY", "ダミーが動いている")
for t, b in log[:300]:
    live.now = (lambda tt=t - t0: tt)
    live.feed(b)
live.sample()
st = live.snapshot()
check(st["mode"] == "LIVE" and st["dummy"]["on"] is False, f"本物のデータが来たら、ダミーは自動で切れる（モード {st['mode']}）")
check(live.robots_state()["mode"] == "LIVE", "配信も本物に戻る")
check(any("dummy" in t.lower() and "off" in t.lower() for _, t in live.events), "デバッグ画面のイベントに残る")

print("[ダミーのまま、リーグを切り替える]")
live = new_live()
live.set_dummy(True)
live.switch_league("core-1")
st = live.snapshot()
check(st["dummy"]["on"] and st["mode"] == "DUMMY" and len(st["tags"]) == 14, f"CoRE-1 でもダミーが続く（Tag {len(st['tags'])} 台）")
check(all(t["x"] is not None and 0 < t["x"] < 27.6 and 0 < t["y"] < 18.4 for t in st["tags"]), "新しいフィールド（27.6 × 18.4 m）の中を動く")
check(st["tags"][13]["robot"] == "BLUE 7", "7 vs 7")

print("[ダミーの Tag の取得元（IP）と高さ]")
live = new_live()
real_z = {t["id"]: t["antenna_z"] for t in live.cfg["tags"]}
d0 = live.tags_state()
check(d0["dummy"] is False and all(t["ip"] is None for t in d0["tags"]), "ダミーを入れる前は、Tag の台帳に IP は出ない（今までどおり）")
live.set_dummy(True)
time.sleep(0.3)
d1 = live.tags_state()
tg = {t["id"]: t for t in d1["tags"]}
check(d1["dummy"] is True and d1["mode"] == "DUMMY" and len(tg) == 10, "ダミーの間、台帳は dummy: true・mode DUMMY")
check(all(t["ip"] == f"10.42.1.{t['id']}" and t["port"] == 40000 + t["id"] for t in tg.values()), f"IP の予定がなければ、既定の IP・ポート（Tag 1: {tg[1]['ip']}:{tg[1]['port']}）")
check(all(t["status"] == "TRACKING" and t["report_hz"] == 20.0 and t["reports"] > 0 and t["age"] is not None and t["age"] < 2 and t["x"] is not None
          for t in tg.values()), "測位中・20 Hz・報告の数・位置も出る")
check(all(t["z"] == real_z[t["id"]] for t in tg.values()), "高さは設定の高さ")
check(d1["refs"][0]["online"] and d1["refs"][0]["ip"] is not None, "基準点もダミーで出る")
time.sleep(0.3)
check(live.tags_state()["tags"][0]["reports"] > tg[1]["reports"], "報告の数が増えていく")

print("[取得元 IP の予定を登録すると、ダミーの取得元もそれになる（本物の設定として保存される）]")
res = live.set_tags([dict(id=1, antenna_z=0.9, ip="192.168.7.21"), dict(id=2, antenna_z=0.5)])
tg = {t["id"]: t for t in live.tags_state()["tags"]}
check(tg[1]["ip"] == "192.168.7.21" and tg[1]["expected_ip"] == "192.168.7.21" and tg[1]["ip_status"] == "match", f"Tag 1 の取得元が予定の IP になる: {tg[1]['ip']}")
check(tg[2]["ip"] == "10.42.1.2" and tg[2]["expected_ip"] is None and tg[2]["ip_status"] == "none", "予定のない Tag は既定の IP のまま")
check(tg[1]["z"] == 0.9 and res["1"]["ip"] == "192.168.7.21", "高さと戻り値")
check(live.store.tags[1]["ip"] == "192.168.7.21", "calibration.json に保存される（ダミーでも本物の設定）")
live.set_dummy(False)
tg = {t["id"]: t for t in live.tags_state()["tags"]}
check(all(t["ip"] is None for t in tg.values()) and tg[1]["expected_ip"] == "192.168.7.21" and tg[1]["ip_status"] == "waiting",
      "ダミーを切ると取得元は消え、予定の IP は残る（報告が来るまで waiting）")

print(f"\n{'OK: 0 件失敗' if not fails else f'NG: {fails} 件失敗'}")
sys.exit(1 if fails else 0)
