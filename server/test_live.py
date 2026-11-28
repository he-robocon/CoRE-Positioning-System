#!/usr/bin/env python3
"""live_server のテスト（HTTP を使わずに、ログを流し込んで状態を確かめる）
  python3 test_live.py ../simulator/out/raw.log
"""
import os
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import live_server as L  # noqa: E402

fails = 0


def check(c, msg):
    global fails
    print(("  ok   " if c else "  FAIL ") + msg)
    fails += 0 if c else 1


cfg = yaml.safe_load(open(os.path.join(HERE, "..", "simulator", "config", "server.yaml"), encoding="utf-8"))
log = L.P.read_log(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "simulator", "out", "raw.log"))

print("[ログを流し込んで状態を作る]")
live = L.Live(cfg, None, "TEST")
t0 = log[0][0]
last_k = -1
for t, b in log[: len(log) // 2]:
    live.now = (lambda tt=t - t0: tt)          # 時刻はログに合わせる
    live.feed(b)
    k = int((t - t0) * 5)                      # 0.2秒ごとに1回だけ記録する（実際のサーバと同じ）
    if k != last_k:
        live.sample()
        last_k = k
st = live.snapshot()
check(sum(a["rate"] > 18 for a in st["anchors"]) == 6, f"Anchor 6台とも約20Hz: {[a['rate'] for a in st['anchors']]}")
check(sum(a["master"] for a in st["anchors"]) == 1 and st["anchors"][0]["master"], "マスターは A0 だけ")
trk = [t for t in st["tags"] if t["status"] == "TRACKING"]
check(len(trk) == 10, f"Tag 10台を追跡中（{len(trk)}）")
hz = float(cfg["solver"]["output_hz"])
check(all(0.8 * hz <= t["rate"] <= 1.2 * hz for t in trk), f"Tag の出力は設定（{hz:g}Hz）どおり: {[t['rate'] for t in trk]}")
check(all(a["z"] > 0 for a in st["anchors"]) and all(t["z"] > 0 for t in st["tags"]), "3D 表示用に Anchor・Tag の高さ z が出る")
check(all(t["speed"] is not None for t in trk) and any(t["heading"] is not None for t in trk), "動いている Tag には速さ・向き（進行方向）が出る")
check(all(t["team"] in ("red", "blue") for t in st["tags"]), "チームの色分け（RED / BLUE）")
check(st["reference"]["online"] and st["reference"]["bias_pairs"] > 0, "基準点がオンラインで、補正値ができている")
check(len(st["nodes"]) == 11 and all(n["report_hz"] > 15 for n in st["nodes"]), "受信ノード 11台が約20Hzで報告")
check(len(st["pairs"]) == 15 and not any(p["moved"] for p in st["pairs"]), "Anchor 15ペアの距離、移動なし")

print("[Anchor の移動検知]")
twr = live.srv.twr
k = (0, 1)
for _ in range(twr.recent_n):
    twr.recent[k].append(twr.baseline[k] + 0.08)     # 8cm ずれた
for k2 in [(0, 2), (0, 3)]:
    for _ in range(twr.recent_n):
        twr.recent[k2].append(twr.baseline[k2] - 0.07)
st = live.snapshot()
a0 = st["anchors"][0]
check([p for p in st["pairs"] if (p["i"], p["j"]) == (0, 1)][0]["moved"], "A0-A1 の距離が 8cm 変わった → moved")
check(a0["moved"] and not st["anchors"][4]["moved"], "A0 を含む 3ペアが変化 → A0 が MOVED（A4 は正常）")
live.reset_baseline()
st = live.snapshot()
check(not any(a["moved"] for a in st["anchors"]), "基準を取り直すと警告が消える")

print("[フィールドの大きさ（画面から変える）]")
check(live.snapshot()["field"] == [12.0, 8.0], "最初は設定の field（なければ 12 x 8）")
check(live.set_field(2.0, 1.3) == [2.0, 1.3] and live.snapshot()["field"] == [2.0, 1.3], "2.0 x 1.3 に変えると状態に出る")
for bad in [(0, 1), (-1, 2), (1, 200), ("x", 1), (float("nan"), 1)]:
    try:
        live.set_field(*bad)
        ok = False
    except ValueError:
        ok = True
    check(ok and live.snapshot()["field"] == [2.0, 1.3], f"おかしな値 {bad} は受け付けず、元のまま")

print(f"\n{'OK' if not fails else 'NG'}: {fails} 件失敗")
sys.exit(1 if fails else 0)
