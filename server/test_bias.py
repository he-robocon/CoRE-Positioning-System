#!/usr/bin/env python3
"""基準点補正の値（ペアごとのバイアス b_ij）の保存・読み込み・消去のテスト（HTTP なし、実機なし）
  python3 test_bias.py ../simulator/out/raw.log

基準点の RPi が止まっても、サーバを起動し直しても、学習した補正を使い続けられること。
RPi 1台を「基準点 → Tag」と順番に使う試験（fieldtest/PROCEDURE.md）でもこれを使う。
"""
import copy
import os
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import live_server as L  # noqa: E402

fails = 0


def check(c, msg):
    global fails
    print(("  ok   " if c else "  FAIL ") + msg)
    fails += 0 if c else 1


def run(live, log, keep=lambda b: True):
    t0 = log[0][0]
    last_k = -1
    for t, b in log:
        live.now = (lambda tt=t - t0: tt)          # 時刻はログに合わせる
        if keep(b):
            live.feed(b)
        k = int((t - t0) * 5)                      # 0.2 秒ごとに記録（実際のサーバと同じ）
        if k != last_k:
            live.sample()
            last_k = k


def no_ref(b):
    return b[3] != L.P.NODE_REF      # 報告のヘッダ: "UW" ver node_type ...


cfg = yaml.safe_load(open(os.path.join(HERE, "..", "simulator", "config", "server.yaml"), encoding="utf-8"))
log = L.P.read_log(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "simulator", "out", "raw.log"))
log = log[: len(log) // 3]
tmp = tempfile.mkdtemp()
path = os.path.join(tmp, "bias.json")

print("[基準点ありで学習して保存]")
live1 = L.Live(cfg, None, "TEST", bias_file=path)
run(live1, log)
st1 = live1.snapshot()["reference"]
check(st1["online"] and st1["bias_pairs"] > 0, f"基準点がオンラインで補正値ができる（{st1['bias_pairs']} ペア）")
check(st1["correction"], "補正は有効（設定の solver.reference_correction）")
check(live1.save_bias() and os.path.exists(path), "ファイルに保存できる")
b1 = {(p["i"], p["j"]): p["m"] for p in st1["bias"]}

print("[起動し直したサーバが読み込む。基準点の報告は無し]")
live2 = L.Live(cfg, None, "TEST", bias_file=path)
live2.sample()
st2 = live2.snapshot()["reference"]
check(st2["bias_pairs"] == st1["bias_pairs"] and st2["saved_at"], f"起動時にファイルから読み込む（{st2['bias_pairs']} ペア）")
run(live2, log, keep=no_ref)
snap = live2.snapshot()
st2 = snap["reference"]
b2 = {(p["i"], p["j"]): p["m"] for p in st2["bias"]}
check(not st2["online"], "基準点はオフライン")
check(b2 == b1, "基準点が無い間、補正値は変わらない（学習した値をそのまま使う）")
check(sum(t["status"] == "TRACKING" for t in snap["tags"]) == 10, "Tag 10台を補正つきで追跡")

print("[Anchor の座標が変わったら、古い補正値は読み込まない]")
cfg3 = copy.deepcopy(cfg)
cfg3["anchors"][2]["pos"][0] += 0.10
live3 = L.Live(cfg3, None, "TEST", bias_file=path)
live3.sample()
st3 = live3.snapshot()["reference"]
check(st3["bias_pairs"] == 0 and "anchors" in (live3.bias_note or ""), f"読み込まない: {live3.bias_note}")
cfg4 = copy.deepcopy(cfg)
cfg4["reference"]["pos"][1] += 0.10
live4 = L.Live(cfg4, None, "TEST", bias_file=path)
live4.sample()
check(live4.snapshot()["reference"]["bias_pairs"] == 0, f"基準点の位置が変わっても読み込まない: {live4.bias_note}")

print("[消す]")
live2.reset_bias()
st2 = live2.snapshot()["reference"]
check(st2["bias_pairs"] == 0 and not os.path.exists(path), "補正値を消すと、ファイルも消える")

print("[補正を切った設定]")
cfg5 = copy.deepcopy(cfg)
cfg5["solver"]["reference_correction"] = False
live5 = L.Live(cfg5, None, "TEST")
live5.sample()
check(live5.snapshot()["reference"]["correction"] is False, "correction: false が状態に出る")

print(f"\n{'NG' if fails else 'OK'}: {fails} 件失敗")
sys.exit(1 if fails else 0)
