#!/usr/bin/env python3
"""複数の基準点のテスト（実機なし）
  python3 test_refs.py ../simulator/out/raw.log

基準点ごとにバイアス b_ij を学習し、合わせて Tag の補正に使うこと。位置を変えたら、その基準点の学習済みの値だけ
捨てること。保存・読み込みが基準点ごとにできること。校正ページの設定（calibration.json）に残ること。
"""
import copy
import json
import os
import sys
import tempfile

import numpy as np
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "fieldtest"))
import calibration as C  # noqa: E402
import ftcommon as F  # noqa: E402
import live_server as L  # noqa: E402

P = F.P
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
log = P.read_log(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "simulator", "out", "raw.log"))
log = log[: len(log) // 3]
ref0 = cfg["reference"]


def is_ref(b):
    return b[3] == P.NODE_REF


def two_refs_cfg(pos1):
    c = copy.deepcopy(cfg)
    c["references"] = [dict(id=100, pos=list(ref0["pos"])), dict(id=101, pos=list(pos1))]
    return c


def run(c, extra_id=101, node_id=None):
    """基準点の報告を、100 と extra_id の 2 つの基準点が測ったことにして流す（同じ場所に置いた 2 台のつもり）"""
    s = L.Server(c)
    for t, b in log:
        s.feed(t, b)
        if extra_id is not None and is_ref(b):
            s.feed(t, F.relabel_report(b, P.NODE_REF, extra_id))
    return s


print("[2 台の基準点（同じ場所）]")
s2 = run(two_refs_cfg(ref0["pos"]))
t100, t101 = s2.bias_by_ref[100], s2.bias_by_ref[101]
check(len(t100) > 0 and set(t100) == set(t101), f"基準点ごとにバイアスができる（{len(t100)} ペア）")
d = max(abs(t100[k][0] - t101[k][0]) for k in t100)
check(d < 0.01, f"同じ場所の 2 台は同じ値（最大の差 {d * 1000:.1f} mm）")
check(all(abs(s2.bias[k][0] - t100[k][0]) < 0.01 and s2.bias[k][1] == t100[k][1] + t101[k][1] for k in t100),
      "合わせた値は 2 台の平均、標本数は合計")
n_trk = sum(1 for t in range(1, 11) if s2.outputs.get(t))
check(n_trk == 10, f"Tag 10 台を追跡（{n_trk}）")

print("[1 台の結果と比べる]")
s1 = run(cfg, extra_id=None)
check(set(s1.bias) == set(s2.bias) and max(abs(s1.bias[k][0] - s2.bias[k][0]) for k in s1.bias) < 0.01,
      "1 台のときと合わせた値がほぼ同じ")
check(s1.refs.keys() == {100} and list(s1.bias_by_ref) == [100], "references がなければ reference 1 つ（以前と同じ）")

print("[2 台目の位置が 0.5m 違うと（測り間違いの想定）]")
bad = list(ref0["pos"])
bad[1] += 0.5
s3 = run(two_refs_cfg(bad))
spread = max(abs(s3.bias_by_ref[100][k][0] - s3.bias_by_ref[101][k][0]) for k in s3.bias_by_ref[100])
check(spread > 0.1, f"2 台の値が食い違う（最大 {spread * 1000:.0f} mm）= 画面で見つけられる")
k0 = next(iter(s3.bias_by_ref[100]))
lo, hi = sorted([s3.bias_by_ref[100][k0][0], s3.bias_by_ref[101][k0][0]])
check(lo - 1e-9 <= s3.bias[k0][0] <= hi + 1e-9, "合わせた値は 2 台の間にある")

print("[位置を変える・追加・削除]")
s2.set_references([dict(id=100, pos=ref0["pos"]), dict(id=101, pos=bad)])
check(s2.bias_by_ref[100] and not s2.bias_by_ref[101], "位置を変えた基準点の学習済みの値だけ捨てる（100 は残る）")
check(all(abs(s2.bias[k][0] - s2.bias_by_ref[100][k][0]) < 1e-9 for k in s2.bias), "合わせた値は 100 の分だけになる")
s2.set_references([dict(id=100, pos=ref0["pos"]), dict(id=102, pos=[1, 2, 1]), dict(id=101, pos=bad)])
check(set(s2.refs) == {100, 101, 102} and not s2.bias_by_ref[102], "新しい基準点を足せる（学習はこれから）")
s2.set_references([dict(id=100, pos=ref0["pos"])])
check(set(s2.refs) == {100} and set(s2.bias_by_ref) == {100}, "基準点を減らせる")
nref = sum(1 for t, b in log if is_ref(b))
before = dict(s2.counters)
for t, b in log[:200]:
    if is_ref(b):
        s2.feed(t + 1e4, F.relabel_report(b, P.NODE_REF, 200))
check(s2.counters["tdoa_ref"] > before["tdoa_ref"], "基準点が 1 つだけなら、id が違う基準点の報告も（以前と同じく）その基準点として使う")
s2.set_references([dict(id=100, pos=ref0["pos"]), dict(id=101, pos=ref0["pos"])])
c0 = s2.counters.get("ref_unknown", 0)
for t, b in log[:300]:
    if is_ref(b):
        s2.feed(t + 2e4, F.relabel_report(b, P.NODE_REF, 200))
check(s2.counters.get("ref_unknown", 0) > c0, "基準点が複数のとき、設定にない id の報告は使わず数える（ref_unknown）")

print("[保存・読み込み（基準点ごと）]")
st = s3.bias_state()
check(set(st["references"]) == {"100", "101"} and st["pairs"], "基準点ごとの値と、互換の形（pairs）が入る")
st = json.loads(json.dumps(st))
c_same = two_refs_cfg(bad)
sa = L.Server(c_same)
check(sa.load_bias(st) is None and sa.bias_by_ref[100] and sa.bias_by_ref[101], "同じ設定なら 2 台とも読み込む")
c_moved = two_refs_cfg([bad[0], bad[1] + 0.2, bad[2]])
sb = L.Server(c_moved)
check(sb.load_bias(st) is None and sb.bias_by_ref[100] and not sb.bias_by_ref[101] and sb.bias_dropped == [101],
      "2 台目だけ位置が違えば、2 台目だけ捨てて 1 台目は読み込む")
c_both = two_refs_cfg(bad)
c_both["references"][0]["pos"][0] += 0.3
c_both["references"][1]["pos"][0] += 0.3
sc = L.Server(c_both)
check(sc.load_bias(st) and "reference" in sc.load_bias(st) and not sc.bias, "全部の位置が違えば読み込まず理由を返す")
legacy = {k: v for k, v in L.Server(cfg).bias_state().items() if k != "references"}
sd = run(cfg, extra_id=None)
legacy = {k: v for k, v in sd.bias_state().items() if k != "references"}
se = L.Server(cfg)
check(se.load_bias(legacy) is None and se.bias == sd.bias, "基準点が 1 つだった頃の保存形式（references なし）も読み込める")

print("[校正ページ（Live）から基準点を変える]")
tmp = tempfile.mkdtemp()
calib_path, bias_path = os.path.join(tmp, "calibration.json"), os.path.join(tmp, "bias.json")
live = L.Live(cfg, None, "TEST", bias_file=bias_path, calib_file=calib_path)
t0 = log[0][0]
last_k = -1
for t, b in log:
    live.now = (lambda tt=t - t0: tt)
    live.feed(b)
    k = int((t - t0) * 5)
    if k != last_k:
        live.sample()
        last_k = k
st = live.calib_state()["reference"]
check(len(st["refs"]) == 1 and st["refs"][0]["id"] == 100 and st["refs"][0]["online"] and st["refs"][0]["ready"] > 0, "基準点 1 台: オンラインで学習済み")
check(live.save_bias() and os.path.exists(bias_path), "バイアスを保存")
new = live.calib_set_references([dict(id=100, pos=ref0["pos"]), dict(id=101, pos=[-0.3, 2.0, 1.0])])
st = live.calib_state()["reference"]
check([r["id"] for r in st["refs"]] == [100, 101] and st["refs"][0]["ready"] > 0 and st["refs"][1]["pairs"] == 0 and st["override"],
      "基準点を足すと 2 台になり、100 の学習は残る")
check(sum(1 for t in live.snapshot()["tags"] if t["status"] == "TRACKING") == 10, "Tag の測位は止まらない（作り直さない）")
check(len(live.snapshot()["reference"]["refs"]) == 2, "ダッシュボード用の状態にも基準点の一覧が出る")
ev = live.srv.bias_by_ref[100]
new = live.calib_set_references([dict(id=100, pos=[-0.3, 4.5, 1.0]), dict(id=101, pos=[-0.3, 2.0, 1.0])])
check(live.srv.bias_by_ref[100] == {} and "100" in str(live.calib_state()["reference"]["refs"]), "100 の位置を変えると、100 の学習済みの値は消える")
saved = json.load(open(calib_path))
check([r["id"] for r in saved["references"]] == [100, 101], "calibration.json に保存される")
live2 = L.Live(cfg, None, "TEST", calib_file=calib_path)
check(sorted(live2.srv.refs) == [100, 101] and live2.srv.ref_pos.tolist() == [-0.3, 4.5, 1.0], "起動し直しても使う（設定ファイルは 1 台のまま）")
live.reset_bias(101)
check(not live.srv.bias_by_ref[101], "基準点を指定してバイアスを消せる")
check(raises(ValueError, live.reset_bias, 999), "設定にない基準点は消せない")
live.calib_revert_references()
check(sorted(live.srv.refs) == [100] and live.srv.ref_pos.tolist() == ref0["pos"] and not live.calib_state()["reference"]["override"],
      "設定ファイルの基準点に戻せる")
check(json.load(open(calib_path))["references"] is None, "戻したことも保存される")

print("[入力の検査]")
for bad_in in ([], None, [{"id": 1, "pos": [0, 0]}], [{"id": 1, "pos": [0, 0, float("nan")]}], [{"id": 0, "pos": [0, 0, 0]}],
               [{"id": 1, "pos": [0, 0, 0]}, {"id": 1, "pos": [1, 1, 1]}], [{"id": 1, "pos": [1e6, 0, 0]}],
               [{"id": i, "pos": [0, 0, 0]} for i in range(1, 10)], "x"):
    check(raises(ValueError, live.calib_set_references, bad_in), f"おかしな入力は受け付けない: {str(bad_in)[:50]}")
check(sorted(live.srv.refs) == [100], "断ったあとも元のまま")
out = L.calib_action(live, "references", dict(values=[dict(id=100, pos=[1, 2, 3])]))
check(out["references"] == [dict(id=100, pos=[1.0, 2.0, 3.0])], "API 経由でも変えられる")

print(f"\n{'NG' if fails else 'OK'}: {fails} 件失敗")
sys.exit(1 if fails else 0)
