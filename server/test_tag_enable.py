#!/usr/bin/env python3
"""Tag の「使う／使わない」と、IP フィルタ（予定の IP から来た Tag の報告だけを使う）のテスト（実機なし）
  python3 server/test_tag_enable.py simulator/out/raw.log
"""
import os
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import calibration as C  # noqa: E402
import live_server as L  # noqa: E402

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
t0 = log[0][0]
tmp = tempfile.mkdtemp()
calib = os.path.join(tmp, "c.json")


def new_live():
    live = L.Live(cfg, None, "LIVE", bias_file=os.path.join(tmp, "b.json"), calib_file=calib)
    live.note = lambda text: live.events.append(("", text))
    live.sample()
    return live


def feed(live, lo, hi, ip_of=lambda typ, nid: None):
    for t, b in log[lo:hi]:
        live.now = (lambda tt=t - t0: tt)
        k = L.P.peek_node(b)
        ip = ip_of(*k)
        live.feed(b, addr=(ip, 40000 + k[1]) if ip else None)
    live.sample()


def outs(live):
    return {k: len(v) for k, v in live.srv.outputs.items()}


print("[検査]")
check(C.clean_tags([dict(id=1, antenna_z=0.5, enabled=False)])[1]["enabled"] is False and "enabled" not in C.clean_tags([dict(id=1, antenna_z=0.5)])[1],
      "enabled は書いたときだけ入る")
check(all(raises(ValueError, C.clean_tags, [dict(id=1, antenna_z=0.5, enabled=v)]) for v in ("no", 0, None)), "true / false 以外は断る")

print("[使わない Tag]")
live = new_live()
check(len(live.snapshot()["tags"]) == 10 and all(t["enabled"] for t in live.tags_state()["tags"]), "最初は 10 台とも使う")
live.set_tags([dict(id=3, antenna_z=0.8, enabled=False), dict(id=4, antenna_z=0.35, enabled=False)])
st = live.snapshot()
check([t["id"] for t in st["tags"]] == [1, 2, 5, 6, 7, 8, 9, 10], "画面（snapshot）に出る Tag から外れる")
check([r["id"] for r in live.robots_state()["robots"]] == [1, 2, 5, 6, 7, 8, 9, 10], "配信（robots_state）からも外れる")
ts = {t["id"]: t for t in live.tags_state()["tags"]}
check(ts[3]["status"] == "DISABLED" and ts[3]["enabled"] is False and ts[3]["registered"] and ts[3]["z"] == 0.8, "設定ページには、登録したまま「使わない」で残る（高さも）")
check(3 not in live.srv.tag_z and 4 not in live.srv.tag_z, "測位（Server）は、その Tag を追跡しない")
feed(live, 0, 400)
check(3 not in outs(live) and 4 not in outs(live) and all(i in outs(live) for i in (1, 2, 5)), f"報告が来ても位置を出さない（ほかの Tag は追跡する）: {sorted(outs(live))}")
check(live.store.tags[3] == dict(robot="RED 3", antenna_z=0.8, enabled=False), "calibration.json に保存される")
live2 = new_live()
check(not {t["id"]: t for t in live2.tags_state()["tags"]}[3]["enabled"] and 3 not in live2.srv.tag_z, "起動し直しても「使わない」のまま")
live.set_tags([dict(id=3, antenna_z=0.9)])
check({t["id"]: t for t in live.tags_state()["tags"]}[3]["enabled"] is False and live.cfg["tags"][2]["antenna_z"] == 0.9, "enabled を書かなければ、使う／使わないはそのまま")
live.set_tags([dict(id=3, antenna_z=0.9, enabled=True)])
check(3 in live.srv.tag_z and "enabled" not in live.store.tags[3] and 3 in [t["id"] for t in live.snapshot()["tags"]], "使うに戻すと、また追跡・表示される（保存からも enabled が消える）")
feed(live, 400, 700)
check(3 in outs(live), "使うに戻したあと、報告が来れば位置を出す")
live.tags_revert()
check(all(t["enabled"] for t in live.tags_state()["tags"]) and len(live.snapshot()["tags"]) == 10, "tags_revert で全部「使う」に戻る")
calib = os.path.join(tmp, "c_dummy.json")
live = new_live()          # ダミーは何も接続されていないときだけ入る
live.set_tags([dict(id=2, antenna_z=0.45, enabled=False)])
live.set_dummy(True)
check(2 not in [t["id"] for t in live.snapshot()["tags"]] and live.tags_state()["tags"][1]["status"] == "DISABLED", "ダミーにも、使わない Tag は出ない")

print("[IP フィルタ（予定の IP から来た Tag の報告だけを使う）]")
calib = os.path.join(tmp, "c2.json")
live = new_live()
live.set_tags([dict(id=1, antenna_z=0.6, ip="10.0.1.1"), dict(id=2, antenna_z=0.45, ip="10.0.1.2"), dict(id=4, antenna_z=0.35, ip="10.9.9.9")])
check(raises(ValueError, live.set_ip_filter, "yes") and live.ip_filter is False, "true / false 以外は断る（最初は OFF）")
check(L.calib_action(live, "ip_filter", {"on": True}) == dict(ip_filter=True) and live.ip_filter, "calib_action ip_filter で ON")
feed(live, 0, 500, lambda typ, nid: f"10.0.1.{nid}")
o = outs(live)
check(1 in o and 2 in o, "予定の IP から来た Tag（1・2）は追跡する")
check(3 not in o and 4 not in o and 5 not in o, f"IP の予定がない Tag（3・5…）と、予定と違う IP から来た Tag（4）は追跡しない: {sorted(o)}")
check(live.ip_rejected > 0 and live.snapshot()["ip_filter"] is True and live.snapshot()["ip_rejected"] == live.ip_rejected, f"使わなかった報告を数える（{live.ip_rejected} 件）")
ts = {t["id"]: t for t in live.tags_state()["tags"]}
check(ts[3]["status"] == "IP BLOCKED" and ts[4]["status"] == "IP BLOCKED" and ts[1]["status"] in ("TRACKING", "STALE"), "設定ページでは IP BLOCKED と出る")
check(ts[3]["ip"] == "10.0.1.3" and live.tags_state()["ip_filter"] is True, "取得元は台帳に残る（どこから来ているか分かる）")
refs_ok = any(n["type"] == "ref" for n in live.snapshot()["nodes"])
check(refs_ok, "基準点ノードは対象外（IP の予定がなくても使う）")
live2 = new_live()
check(live2.ip_filter is True, "起動し直しても ON のまま")
n_before = live2.ip_rejected
feed(live2, 0, 100)           # 取得元なし（再生）はフィルタしない
check(live2.ip_rejected == n_before and live2.packets >= 100, "取得元がない（ログの再生）ときは、フィルタしない")
live.set_ip_filter(False)
feed(live, 500, 900, lambda typ, nid: f"10.0.1.{nid}")
check(3 in outs(live) and 4 in outs(live), "OFF にすると、どの IP の報告も使う")

print(f"\n{'OK: 0 件失敗' if not fails else f'NG: {fails} 件失敗'}")
sys.exit(1 if fails else 0)
