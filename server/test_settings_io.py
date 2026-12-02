#!/usr/bin/env python3
"""設定の保存・読み出し（設定ページの「保存と読み出し」）のテスト（実機なし）
  python3 server/test_settings_io.py simulator/out/raw.log

  1. ファイルの書き出し → 別の設定にしてから読み込むと、元の設定に戻る（Anchor の組・Tag・測位の設定・フィールド・IP フィルタ）
  2. 読み込みの検査: 別のリーグ・別の種類のファイル・おかしな値は断って、何も変えない。calibration.json そのものも読める
  3. 名前をつけた保存: 保存・一覧・読み出し・上書き・削除、使えない名前は断る
  4. 読み込んだあとも測位が動く（Tag を追跡し続ける）。起動し直しても読み込んだ設定のまま
  5. 校正ファイルを使わない（再生）起動では保存できないが、読み込みはできる
  6. HTTP: GET /api/settings/export（ダウンロード）、GET /api/presets、POST /api/calib/*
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


def new_live(calib_file=calib, readonly=False):
    live = L.Live(cfg, None, "LIVE", bias_file=os.path.join(tmp, "b.json"), calib_file=calib_file, calib_readonly=readonly)
    live.note = lambda text: live.events.append(("", text))
    live.sample()
    return live


def feed(live, lo, hi):
    for t, b in log[lo:hi]:
        live.now = (lambda tt=t - t0: tt)
        live.feed(b)
    live.sample()


def outs(live):
    return {k: len(v) for k, v in live.srv.outputs.items()}


def anchor_ids(live):
    return [a["id"] for a in live.cfg["anchors"]]


live = new_live()
base_anchors = anchor_ids(live)
base_tags = len(live.cfg["tags"])
check(len(base_anchors) >= 4, f"最初の Anchor: {base_anchors}")

print("[書き出し → 別の設定 → 読み込み]")
# 「設定 A」を作る: 4 台にする・測位の設定・フィールド・Tag の高さ・IP フィルタ
keep = base_anchors[:4]
live.calib_set_anchors([dict(id=a["id"], pos=a["pos"]) for a in live.cfg["anchors"] if a["id"] in keep])
live.calib_set_solver(dict(output_lag_s=0.1, meas_sigma_m=0.2))
live.calib_set_field(10.0, 6.0)
live.set_tags([dict(id=1, antenna_z=0.77)])
live.set_ip_filter(True)
A = live.settings_export()
check(A["format"] == C.SETTINGS_FORMAT and A["league"] == live.league and A["settings"]["anchor_set"] == keep, f"書き出した形: league={A['league']} anchor_set={A['settings']['anchor_set']}")
json.dumps(A)

# 「設定 B」にする: 全部戻す
live.calib_revert_positions()
live.calib_revert_solver(None)
live.calib_revert_field()
live.tags_revert()
live.set_ip_filter(False)
check(anchor_ids(live) == base_anchors and live.field == live.field0 and not live.store.solver and not live.ip_filter, "別の設定（既定）にした")
feed(live, 0, 300)
n_pk = live.packets

r = live.settings_import(A)
check(anchor_ids(live) == keep and r["anchors"] == 4, f"読み込むと Anchor の組が戻る: {anchor_ids(live)}")
check(live.cfg["solver"]["output_lag_s"] == 0.1 and live.cfg["solver"]["meas_sigma_m"] == 0.2, "測位の設定が戻る")
check(live.field == [10.0, 6.0], f"フィールドの大きさが戻る: {live.field}")
check(next(t for t in live.cfg["tags"] if t["id"] == 1)["antenna_z"] == 0.77, "Tag の高さが戻る")
check(live.ip_filter is True, "IP フィルタが戻る")
st = C.CalibStore(calib)
st.load()
check(st.anchor_set == keep and st.solver["output_lag_s"] == 0.1 and st.field == [10.0, 6.0], "ファイルを読み直しても同じ")
feed(live, 300, 900)
o = outs(live)
check(len(o) >= 3 and all(v > 0 for v in o.values()), f"読み込んだあとも、Tag を追跡して位置を出す: {len(o)} 台")
live2 = new_live()
check(anchor_ids(live2) == keep and live2.field == [10.0, 6.0] and live2.ip_filter, "起動し直しても、読み込んだ設定のまま")

print("[読み込みの検査（断って、何も変えない）]")
before = json.dumps(live.store.to_dict(), sort_keys=True)
core1 = dict(A, league="core-1" if live.league != "core-1" else "core-2")
bad_cases = {
    "別のリーグのファイル": core1,
    "UWB の設定ファイルではない": dict(hello="world"),
    "JSON のオブジェクトでない": [1, 2, 3],
    "文字列": "settings",
    "settings がない": dict(format=C.SETTINGS_FORMAT, league=live.league),
    "測位の設定が範囲外": dict(format=C.SETTINGS_FORMAT, settings=dict(solver=dict(output_lag_s=99))),
    "知らない測位の設定": dict(format=C.SETTINGS_FORMAT, settings=dict(solver=dict(no_such_key=1))),
    "フィールドが範囲外": dict(format=C.SETTINGS_FORMAT, settings=dict(field=[0, 0])),
    "座標が数でない": dict(format=C.SETTINGS_FORMAT, settings=dict(anchors=dict(a="x"))),
    "tags の形が違う": dict(format=C.SETTINGS_FORMAT, settings=dict(tags=dict(x=1))),
}
for what, obj in bad_cases.items():
    check(raises(ValueError, live.settings_import, obj), f"断る: {what}")
check(json.dumps(live.store.to_dict(), sort_keys=True) == before and anchor_ids(live) == keep, "断ったあとも、設定はそのまま")
msg = ""
try:
    live.settings_import(core1)
except ValueError as e:
    msg = str(e)
check("リーグ" in msg and core1["league"] in msg, f"別のリーグのときは、理由が分かる: {msg}")
raw = json.load(open(calib, encoding="utf-8"))
live.calib_revert_positions()
r = live.settings_import(raw)
check(anchor_ids(live) == keep, "calibration.json そのもの（書き出したファイルではない）も読める")

print("[名前をつけた保存]")
pd = live._preset_dir()
check(pd == os.path.join(tmp, "presets", live.league), f"置き場: {pd}")
check(live.presets_state()["available"] and live.presets_state()["writable"] and live.presets_state()["items"] == [], "最初は空")
check(live.preset_save("試合A") == dict(name="試合A", overwritten=False), "名前をつけて保存")
check(os.path.isfile(os.path.join(pd, "試合A.json")), "ファイルができる")
live.calib_revert_positions()
live.calib_revert_solver(None)
live.calib_set_field(8.0, 5.0)
live.preset_save("  練習   B ")
items = live.presets_state()["items"]
check([i["name"] for i in items] == ["練習 B", "試合A"], f"一覧（新しい順・空白は整える）: {[i['name'] for i in items]}")
check(next(i for i in items if i["name"] == "試合A")["summary"]["anchors"] == 4 and next(i for i in items if i["name"] == "試合A")["summary"]["solver"] == 2, "一覧に中身の要約が出る")
check(live.preset_save("試合A")["overwritten"] is True, "同じ名前は上書き（そう返す）")
live.calib_revert_positions()
live.calib_set_field(8.0, 5.0)
live.preset_save("試合A")                  # いまの設定（既定の組・8×5）で上書きした
r = live.preset_load("練習 B")
check(r["name"] == "練習 B" and anchor_ids(live) == base_anchors and live.field == [8.0, 5.0], "「練習 B」を読み出す")
live.set_tags([dict(id=1, antenna_z=0.5)])
live.preset_load("試合A")
check(live.field == [8.0, 5.0] and anchor_ids(live) == base_anchors, "上書きした「試合A」を読み出す")
for bad in ("", "   ", "a/b", "../x", ".hidden", "a\\b", "x" * 41, None, 5, 'a"b'):
    check(raises(ValueError, live.preset_save, bad), f"使えない名前は断る: {bad!r}")
check(raises(ValueError, live.preset_load, "ない名前") and raises(ValueError, live.preset_load, "../c"), "ない名前・外のファイルは読めない")
check(raises(ValueError, live.preset_delete, "ない名前"), "ない名前は消せない")
check(live.preset_delete("練習 B") == dict(name="練習 B") and [i["name"] for i in live.presets_state()["items"]] == ["試合A"], "削除")
open(os.path.join(pd, "壊れ.json"), "w").write("{not json")
open(os.path.join(pd, "別物.json"), "w").write('{"hello": 1}')
check([i["name"] for i in live.presets_state()["items"]] == ["試合A"], "壊れた・別の種類のファイルは一覧に出さない")
check(raises(ValueError, live.preset_load, "壊れ"), "壊れたファイルを読もうとしても落ちず、断る")
live.calib_revert_positions()
check(L.calib_action(live, "preset_save", dict(name="X")) == dict(name="X", overwritten=False) and L.calib_action(live, "preset_load", dict(name="X"))["name"] == "X"
      and L.calib_action(live, "preset_delete", dict(name="X")) == dict(name="X"), "calib_action 経由（preset_save / preset_load / preset_delete）")
check(L.calib_action(live, "settings_import", dict(data=live.settings_export()))["applied"]["field"] is True, "calib_action settings_import（8×5 のフィールドが入っている）")

print("[リーグごと]")
other = "core-1" if live.league != "core-1" else "core-2"
live.switch_league(other)
check(live.presets_state()["items"] == [] and live._preset_dir().endswith(os.path.join("presets", other)), "リーグを切り替えると、保存の一覧もそのリーグのもの")
check(raises(ValueError, live.settings_import, A), "別のリーグで書き出したファイルは、いまのリーグには読み込めない")
live.switch_league(A["league"])
check([i["name"] for i in live.presets_state()["items"]] == ["試合A"], "元のリーグに戻れば、また出る")

print("[校正ファイルを使わない・再生]")
nofile = new_live(calib_file=None)
check(nofile.presets_state() == dict(available=False, writable=False, dir=None, league=nofile.league, items=[]), "校正ファイルなし: 保存は使えない")
check(raises(ValueError, nofile.preset_save, "x") and raises(ValueError, nofile.preset_load, "x"), "保存・読み出しは断る")
nofile.settings_import(A)
check(anchor_ids(nofile) == keep, "ファイルの読み込みはできる（メモリの上だけ）")
ro = new_live(readonly=True)
check(ro.presets_state()["available"] and not ro.presets_state()["writable"] and raises(ValueError, ro.preset_save, "y"), "再生（読み取り専用）: 保存は断る")
before_file = open(calib, encoding="utf-8").read()
ro.settings_import(A)
check(open(calib, encoding="utf-8").read() == before_file, "再生では、読み込んでも calibration.json は書き換えない")

print("[HTTP]")
live9 = new_live(calib_file=os.path.join(tmp, "h", "http.json"))      # 保存の置き場を別にする
httpd = ThreadingHTTPServer(("127.0.0.1", 0), L.make_handler(live9))
httpd.daemon_threads = True
threading.Thread(target=httpd.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{httpd.server_address[1]}"


def req(path, body=None, ctype="application/json"):
    data = None if body is None else json.dumps(body).encode()
    rq = urllib.request.Request(base + path, data=data, method="POST" if data is not None else "GET")
    if data is not None and ctype:
        rq.add_header("Content-Type", ctype)
    try:
        with urllib.request.urlopen(rq, timeout=10) as r:
            return r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers


code, body, hd = req("/api/settings/export")
check(code == 200 and "attachment" in hd.get("Content-Disposition", "") and live9.league in hd.get("Content-Disposition", "")
      and hd.get("Content-Disposition", "").endswith('.json"'), f"書き出し: {hd.get('Content-Disposition')}")
exp = json.loads(body)
check(exp["format"] == C.SETTINGS_FORMAT and exp["league"] == live9.league and "settings" in exp, "書き出しの中身")
code, body, _ = req("/api/calib/set_solver", dict(values=dict(output_lag_s=0.25)))
check(code == 200, "POST set_solver")
code, body, _ = req("/api/calib/preset_save", dict(name="http1"))
check(code == 200 and json.loads(body) == dict(ok=True, name="http1", overwritten=False), f"POST preset_save: {body!r}")
code, body, _ = req("/api/presets")
pr = json.loads(body)
check(code == 200 and pr["available"] and [i["name"] for i in pr["items"]] == ["http1"] and pr["items"][0]["summary"]["solver"] == 1, f"GET /api/presets: {pr['items']}")
req("/api/calib/revert_solver", {})
check(live9.cfg["solver"]["output_lag_s"] != 0.25, "（戻した）")
code, body, _ = req("/api/calib/preset_load", dict(name="http1"))
check(code == 200 and live9.cfg["solver"]["output_lag_s"] == 0.25, "POST preset_load で戻る")
code, body, _ = req("/api/calib/settings_import", dict(data=exp))
check(code == 200 and json.loads(body)["ok"] is True, "POST settings_import（書き出したファイルをそのまま）")
code, body, _ = req("/api/calib/settings_import", dict(data=dict(hello=1)))
check(code == 400 and json.loads(body)["ok"] is False and "UWB" in json.loads(body)["error"], f"おかしなファイルは 400: {body!r}")
code, body, _ = req("/api/calib/settings_import", dict(data=dict(exp, league="nope")))
check(code == 400, "別のリーグは 400")
code, body, _ = req("/api/calib/preset_load", dict(name="../x"))
check(code == 400, "使えない名前は 400")
code, body, _ = req("/api/calib/preset_load", dict(name="ない"))
check(code == 400, "ない名前は 400")
code, body, _ = req("/api/calib/preset_delete", dict(name="http1"))
check(code == 200 and req("/api/presets")[1] and json.loads(req("/api/presets")[1])["items"] == [], "POST preset_delete")
code, body, _ = req("/api/calib/preset_save", dict(name="z"), ctype="text/plain")
check(code == 400, "Content-Type が application/json でなければ断る（別のサイトからの POST を防ぐ）")
httpd.shutdown()

print(f"\n{'OK: 0 件失敗' if not fails else f'NG: {fails} 件失敗'}")
sys.exit(1 if fails else 0)
