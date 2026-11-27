#!/usr/bin/env python3
"""sim_anchors の結果を評価する

1. スロットのタイミング: 各Anchorの送信が、マスターの送信から (ID差)×4ms ずれているか
2. 測位サーバ（simulator/uwbsim/server.py）で再生して、Tag の位置誤差（雑音なしなので数mm程度のはず）
3. Anchor間DS-TWRの距離が真の距離と一致するか
"""
import os
import sys

import numpy as np
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "simulator"))
from uwbsim import protocol as P  # noqa: E402
from uwbsim.server import Server  # noqa: E402

out = sys.argv[1] if len(sys.argv) > 1 else "out"
fails = 0


def check(cond, msg):
    global fails
    print(("  ok   " if cond else "  FAIL ") + msg)
    fails += 0 if cond else 1


# ---- 真値 ----
truth = {"seg": [], "anchor": {}}
for line in open(os.path.join(out, "anchors_truth.txt")):
    k, *v = line.split()
    if k == "tag_offset_s":
        truth["off"] = float(v[0])
    elif k == "tag_ppm":
        truth["ppm"] = float(v[0])
    elif k == "seg":
        truth["seg"].append(tuple(map(float, v[1:])))
    elif k == "anchor":
        truth["anchor"][int(v[0])] = np.array(list(map(float, v[1:])))

# ---- 1. スロットのタイミング ----
print("[スロットのタイミング]")
tx = np.genfromtxt(os.path.join(out, "anchors_tx.csv"), delimiter=",", names=True)
errs = []
for t_e, aid in zip(tx["t_emit"], tx["anchor"].astype(int)):
    # 同じスーパーフレーム内で、最も近いほかのAnchorとの差が 4ms の倍数になっているか
    others = tx["t_emit"][(tx["anchor"] != aid) & (np.abs(tx["t_emit"] - t_e) < 0.02)]
    if len(others):
        d = (others - t_e) / 0.004
        errs.append(np.min(np.abs(d - np.round(d))) * 4000)   # us
errs = np.array(errs)
check(np.percentile(errs, 99) < 20, f"送信時刻は 4ms 間隔のスロットに乗っている（ずれ 99%: {np.percentile(errs, 99):.2f} us）")
per = {a: np.sum(tx["anchor"] == a) for a in range(4)}
print("     送信数:", per)

# ---- 2. 測位 ----
print("[測位（サーバで再生）]")
cfg = yaml.safe_load(open(os.path.join(HERE, "..", "..", "simulator", "config", "server.yaml"), encoding="utf-8"))
log = P.read_log(os.path.join(out, "anchors_raw.log"))
srv = Server(cfg, reference_correction=True)
for t, b in log:
    srv.feed(t, b)
outp = np.array(srv.outputs.get(1, []))
check(len(outp) > 100, f"Tag 1 の位置が出力された（{len(outp)} 件）")
t_true = (outp[:, 0] - truth["off"]) / (1 + truth["ppm"] * 1e-6)
for (t0, t1, x, y, _z) in truth["seg"]:
    m = (t_true > t0 + 1.5) & (t_true < t1 - 0.2)
    e = np.hypot(outp[m, 1] - x, outp[m, 2] - y)
    check(len(e) > 10 and np.max(e) < 0.03,
          f"区間 {t0:.0f}〜{t1:.0f}s（{x}, {y}）: 誤差 中央値 {np.median(e)*1000:.1f} mm、最大 {np.max(e)*1000:.1f} mm（{len(e)} 件）")
st = srv.anchor_status
print("     Anchorの監視:", {k: v for k, v in sorted(st.items())})

# ---- 3. Anchor間 DS-TWR ----
print("[同期の表示（画面・ログの SYNC OK）]")
for line in open(os.path.join(out, "sync_display.txt")):
    aid, ratio = line.split()
    ratio = float(ratio)
    check(ratio > 0.95, f"A{aid}: マスターが見えている間、同期と表示される時間 {ratio*100:.1f}%")

print("[タイムスタンプ（画面に出す値）]")
for line in open(os.path.join(out, "diag.txt")):
    v = line.split()
    aid, terr, ages = int(v[0]), int(v[1]), [float(x) for x in v[2:]]
    seen = [a for a in ages if a >= 0]
    check(terr == 0, f"A{aid}: 送信タイムスタンプが予定どおり（誤差 {terr} tick）")
    check(len(seen) == 3 and all(0 <= a <= 55 for a in seen),
          f"A{aid}: ほかの 3 台を最後に受信してからの経過 {', '.join('%.1f' % a for a in seen)} ms（0〜55 ms）")

print("[別のシステムのフレーム]")
n5, nother, mid = [int(x) for x in open(os.path.join(out, "foreign.txt")).read().split()]
check(n5 == 0 and nother >= 1, f"PAN ID が違うフレームを Anchor として扱わない（ID 5 として受信 {n5} 回、その他として数えた {nother} 回）")

print("[マスターの再起動]")
t_first = float(open(os.path.join(out, "restart_rx.txt")).read())
check(0 <= t_first < 1.0, f"Anchor 0 の再起動から Anchor 1 を受信するまで {t_first:.3f} 秒（1秒未満）")

print("[Anchor間 DS-TWR]")
d = srv.twr.pair_distances(min_samples=20)
check(len(d) == 6, f"6ペアの距離が得られた（{len(d)} ペア）")
for (i, j), (med, sd, n) in sorted(d.items()):
    td = np.linalg.norm(truth["anchor"][i] - truth["anchor"][j])
    check(abs(med - td) < 0.01, f"A{i}-A{j}: {med:.4f} m（真値 {td:.4f}、差 {abs(med-td)*1000:.1f} mm、n={n}）")

print(f"\n{'OK' if not fails else 'NG'}: {fails} 件失敗")
sys.exit(1 if fails else 0)
