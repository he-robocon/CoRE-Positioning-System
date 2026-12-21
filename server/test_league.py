#!/usr/bin/env python3
"""リーグ（CoRE-1 / CoRE-2）の切り替えのテスト（実機なし）
  python3 server/test_league.py [simulator/out/raw.log]

測位サーバ（live_server.Live）がリーグを切り替えられること、校正・基準点バイアスがリーグごとに別のファイルになること、
ダッシュボードの API（POST /api/league）・ロゴ・3D の部品がリーグに合って返ることを確かめる。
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
tmp = tempfile.mkdtemp()
calib = os.path.join(tmp, "calibration.json")
bias = os.path.join(tmp, "bias.json")

print("[起動時のリーグ]")
live = L.Live(cfg, None, "TEST", bias_file=bias, calib_file=calib)
live.sample()                      # 実際のサーバは 0.2 秒ごとに呼ぶ。snapshot は 1 回は sample してから
st = live.snapshot()
check(st["league"] == dict(id="core-2", label="CoRE-2"), f"既定は CoRE-2: {st['league']}")
check([x["id"] for x in st["leagues"]] == ["core-2", "core-1"] and [x["label"] for x in st["leagues"]] == ["CoRE-2", "CoRE-1"],
      "切り替えの候補が出る")
check(st["field"] == [12.0, 8.0] and st["field_map"]["size"] == [12.0, 8.0], "フィールドは 12 × 8 m")
check(len(st["anchors"]) == 6 and len(st["tags"]) == 10, "Anchor 6・Tag 10（今までどおり）")
check(live.store.path == calib and live.bias_file == bias, "校正・バイアスの保存先は今までと同じ名前")
live1 = L.Live(cfg, None, "TEST", league="core-1")
live1.sample()
check(live1.snapshot()["league"]["id"] == "core-1" and live1.snapshot()["field"] == [27.6, 18.4], "league= で CoRE-1 から始められる")
check(raises(ValueError, L.Live, cfg, None, "TEST", league="core-9"), "知らないリーグで始めると ValueError")

print("[CoRE-2 → CoRE-1 に切り替える]")
live.note("(test)")
before_pos = [a["pos"][:] for a in live.cfg["anchors"]]
old_srv = live.srv
check(raises(ValueError, live.switch_league, "core-9") and live.snapshot()["league"]["id"] == "core-2", "知らないリーグは断る（状態は変わらない）")
check(live.switch_league("core-1") == "core-1", "switch_league は新しいリーグの名前を返す")
st = live.snapshot()
check(st["league"] == dict(id="core-1", label="CoRE-1"), "リーグが CoRE-1 になる")
check(st["field"] == [27.6, 18.4] and st["field_map"]["size"] == [27.6, 18.4], "図の大きさとフィールドの形が CoRE-1 になる")
check(any(z["name"] == "battle area" for z in st["field_map"]["zones"]), "フィールドの形に戦闘エリアが出る")
check(len(st["anchors"]) == 6 and st["anchors"][1]["pos"] == [27.9, -0.3] and st["anchors"][2]["pos"] == [27.9, 18.7], "Anchor は CoRE-1 の四隅")
check(len(st["tags"]) == 14 and st["tags"][13]["robot"] == "BLUE 7", "Tag は 14 台（7 vs 7）")
check(st["reference"]["refs"][0]["pos"][:2] == [-0.3, 9.2], "基準点は赤サイドの端の中央")
check(live.srv is not old_srv and live.srv.anc[1][0] == 27.9 and len(live.srv.tag_z) == 14, "測位（Server）は新しい設定で作り直す")
check(live.store.path == os.path.join(tmp, "calibration.core-1.json") and live.bias_file == os.path.join(tmp, "bias.core-1.json"),
      "校正・バイアスの保存先が CoRE-1 用の別ファイルになる")
check(any("CoRE-1" in t for _, t in live.events), "デバッグ画面のイベントに切り替えが残る")
check(live.calib_state()["field"] == [27.6, 18.4] and len(live.calib_state()["anchors"]) == 6, "校正ページの状態も CoRE-1")

print("[リーグごとに校正が別になる]")
live.calib_set_positions({0: [-0.5, -0.5, 2.5]})
check(os.path.exists(os.path.join(tmp, "calibration.core-1.json")) and not os.path.exists(calib), "CoRE-1 の校正は calibration.core-1.json にだけ保存される")
check(live.snapshot()["anchors"][0]["pos"] == [-0.5, -0.5], "CoRE-1 の Anchor 座標が変わった")
live.switch_league("core-2")
check([a["pos"][:] for a in live.cfg["anchors"]] == before_pos, "CoRE-2 に戻すと Anchor 座標は元のまま（CoRE-1 の校正が混ざらない）")
live.switch_league("core-1")
check(live.snapshot()["anchors"][0]["pos"] == [-0.5, -0.5], "CoRE-1 に戻すと、保存した CoRE-1 の校正を使う")
check(live.cfg_anchors0[0]["pos"] == [-0.3, -0.3, 2.5], "「設定ファイルの座標に戻す」の戻し先も CoRE-1 の設定の値")
live.calib_revert_positions()
check(live.snapshot()["anchors"][0]["pos"] == [-0.3, -0.3], "校正を戻すと CoRE-1 の設定の座標になる（CoRE-2 の座標ではない）")

print("[切り替えで測位の状態を作り直す。戻したあと、ログを流して追跡できる]")
live.switch_league("core-2")
t0 = log[0][0]
last_k = -1
for t, b in log[: len(log) // 2]:
    live.now = (lambda tt=t - t0: tt)
    live.feed(b)
    k = int((t - t0) * 5)
    if k != last_k:
        live.sample()
        last_k = k
trk = [t for t in live.snapshot()["tags"] if t["status"] == "TRACKING"]
check(len(trk) == 10, f"CoRE-2 に切り替えたあと、Tag 10台を追跡（{len(trk)}）")
live.switch_league("core-1")
st = live.snapshot()
check(all(t["status"] == "NO DATA" and t["trail"] == [] and t["x"] is None for t in st["tags"]), "切り替えると Tag の位置・軌跡は空から始まる")
check(not live.out_count and not live.trails and not live.heading_now, "出力数・軌跡・向きの記録を捨てている")
live.switch_league("core-2")
check(live.switch_league("core-2") == "core-2", "同じリーグへの切り替えは何もしない（エラーにならない）")

print("[HTTP]")
httpd = ThreadingHTTPServer(("127.0.0.1", 0), L.make_handler(live))
httpd.daemon_threads = True
threading.Thread(target=httpd.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{httpd.server_address[1]}"


def req(path, body=None, ctype="application/json"):
    data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
    rq = urllib.request.Request(base + path, data=data, headers={"Content-Type": ctype} if data is not None else {})
    try:
        with urllib.request.urlopen(rq, timeout=10) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


code, body, ctype = req("/core-logo.png")
check(code == 200 and ctype == "image/png" and body[:8] == b"\x89PNG\r\n\x1a\n", "GET /core-logo.png で CoRE のロゴ（PNG）が返る")
code, body, _ = req("/")
code, body, ctype = req("/team-logo/NOSUCH.png")
check(code == 404, "ロゴのないチームは /team-logo/<コード>.png が 404（画面はロゴなしで描く）")
code, body, ctype = req("/team-logo/..%2Flive_server.py")
check(code == 404, "/team-logo/ はフォルダの外のファイルを返さない")
_tp = os.path.join(HERE, "web", "teams", "ZZTEST.png")
open(_tp, "wb").write(b"\x89PNG\r\n\x1a\n")
try:
    code, body, ctype = req("/team-logo/zztest.png")
    check(code == 200 and ctype == "image/png", "web/teams/<コード>.png があれば /team-logo/<コード>.png で返る（大文字小文字は問わない）")
finally:
    os.remove(_tp)
code, body, ctype = req("/api/team-alliances")
_al = json.loads(body) if code == 200 else {}
check(code == 200 and _al.get("RKGR", {}).get("side") == "blue" and _al.get("FLBR", {}).get("side") == "red", "/api/team-alliances が、チームコードごとの同盟とサイド（赤/青）を返す")
code, body, ctype = req("/")
check(b"/team-logo/" in body and b"teamLogo" in body, "ダッシュボードが地図・一覧にチームのロゴを出す")
check(code == 200 and b"core-logo.png" in body and b"leagueBtns" in body, "ダッシュボードにロゴと CoRE-1 / CoRE-2 の切り替えがある")
code, body, _ = req("/calibration")
check(code == 200 and b"core-logo.png" in body, "校正ページにもロゴがある")
code, body, _ = req("/field3d.json")
check(code == 200 and "parts" in json.loads(body), "CoRE-2 では 3D の部品（CAD）が返る")
code, body, _ = req("/api/league", {"league": "core-1"})
check(code == 200 and json.loads(body) == {"ok": True, "league": "core-1"} and live.league == "core-1", "POST /api/league で CoRE-1 に切り替わる")
code, body, _ = req("/api/state")
check(code == 200 and json.loads(body)["league"]["id"] == "core-1" and json.loads(body)["field"] == [27.6, 18.4], "GET /api/state も CoRE-1")
code, body, _ = req("/field3d.json")
J1 = json.loads(body) if code == 200 else {}
check(code == 200 and len(J1.get("parts", [])) > 300, "CoRE-1 では CoRE-1 の CAD の部品が返る（CoRE-2 のものではない）")
check(code == 200 and max(p["center"][0] for p in J1["parts"]) > 20 and min(p["center"][0] for p in J1["parts"]) > -0.5,
      "CoRE-1 の部品は 27.6 × 18.4 m の座標に入っている（x が 20 m を超える部品がある）")
code, _, _ = req("/api/league", {"league": "core-2"}, ctype="text/plain")
check(code == 400 and live.league == "core-1", "Content-Type が application/json でない POST は断る（別のサイトのフォームから切り替えられない）")
code, body, _ = req("/api/league", {"league": "core-9"})
check(code == 400 and not json.loads(body)["ok"] and live.league == "core-1", "知らないリーグは 400")
code, _, _ = req("/api/league", {})
check(code == 400, "league がなければ 400")
code, body, _ = req("/api/league", {"league": "core-2"})
check(code == 200 and live.league == "core-2", "POST で CoRE-2 に戻せる")
httpd.shutdown()

print(f"\n{'NG' if fails else 'OK'}: {fails} 件失敗")
sys.exit(1 if fails else 0)
