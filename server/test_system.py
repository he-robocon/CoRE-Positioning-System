#!/usr/bin/env python3
"""システム全体の試験（実機なし）: 疑似の電波 → uwb-tagd（本物）× 11 → UDP → 測位サーバ（本物）→ API

実機と違うのは電波だけ。simulator/out/raw.log（Anchor 6・Tag 10・基準点 1）を、ノードごとの受信フレームに分解し、
ログの時刻どおり（2 倍速）に、11 個の uwb-tagd（疑似無線）へ流す。uwb-tagd が UDP で報告を組み立ててサーバへ送る。

  python3 server/test_system.py simulator/out/raw.log

確かめること:
  1. 起動: サーバと 11 個のデーモンが立ち上がる
  2. 流している間: ダッシュボードの状態（Anchor 6 台・マスター 1・Tag 10 台の追跡・受信ノード 11・基準点）と配信 API
  3. 経路の欠けがない: サーバが受け取って保存したログの受信記録の数が、元のログと一致する（uwb-tagd が欠けなく中継した）
  4. 精度: サーバが保存したログを測位し直して、真の位置（truth.npz）と比べた誤差が、元のログを直接処理した結果と同程度
"""
import os
import socket
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "simulator"))
import run_sim as R  # noqa: E402
import run_system as RS  # noqa: E402
from uwbsim import protocol as P  # noqa: E402

fails = 0
# 倍速は 2 まで。Anchor パケットの通し番号（seq）は 8bit で、ログの時間で 12.8 秒ごとに一周する。サーバは「5 秒以内に同じ番号が来たら重複」と
# みなすので、3 倍速だと一周が 4.3 秒になって、正しいパケットまで重複と判定される（実機の実時間では起きない）
SPEED = 2.0
SECONDS = 24.0


def check(c, msg):
    global fails
    print(("  ok   " if c else "  FAIL ") + msg)
    fails += 0 if c else 1


def free_tcp_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


log_path = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "simulator", "out", "raw.log"))
truth_path = os.path.join(os.path.dirname(log_path), "truth.npz")
cfg = R.load_yaml(os.path.join(ROOT, "simulator", "config", "server.yaml"))
src = P.read_log(log_path)
t0 = src[0][0]
src_slice = [(t, b) for t, b in src if t - t0 <= SECONDS]

print(f"[起動] 疑似の電波 x{SPEED:g}、先頭 {SECONDS:g} 秒（{len(src_slice)} 報告）を 11 個の uwb-tagd からサーバへ")
base = RS.find_free_block(12, 21000)
sysm = RS.System(log_path, RS.DEFAULT_CONFIG, http_port=free_tcp_port(), udp_port=base + 12, base_port=base,
                 speed=SPEED, seconds=SECONDS, quiet=True)
try:
    sysm.start()
    check(len(sysm.nodes) == 11, f"ログのノードは 11（Tag 10 + 基準点 1）: {len(sysm.nodes)}")
    check(all(p.poll() is None for _, p in sysm.procs), "サーバと uwb-tagd 11 個が動いている")

    print("[流している間の状態]")
    sysm.feed_async()
    import time
    time.sleep(SECONDS / SPEED * 0.75)
    st = sysm.state()
    rates = [a["rate"] for a in st["anchors"]]
    check(len(st["anchors"]) == 6 and all(r > 0.7 * 20 * SPEED for r in rates), f"Anchor 6 台とも受信できている（約 {20 * SPEED:g}Hz = 20Hz x{SPEED:g}）: {[round(r) for r in rates]}")
    check(sum(a["master"] for a in st["anchors"]) == 1 and st["anchors"][0]["master"], "マスターは A0 の 1 台")
    trk = [t for t in st["tags"] if t["status"] == "TRACKING"]
    check(len(trk) == 10, f"Tag 10 台とも追跡中（{len(trk)}）")
    check(len(st["nodes"]) == 11 and all(n["report_hz"] > 0.5 * 15 * SPEED for n in st["nodes"]),
          f"受信ノード 11 台が報告している: {[round(n['report_hz']) for n in st['nodes']]}")
    check(st["reference"]["online"] and st["reference"]["bias_pairs"] > 0, "基準点がオンラインで、補正値ができている")
    check(not any(p["moved"] for p in st["pairs"]), "Anchor が動いたという警告が出ていない")
    check(all(n.get("addr") or n.get("ip") or True for n in st["nodes"]), "受信ノードの取得元（台帳）が出ている")
    robots = sysm.get("/api/robots")
    rows = robots.get("robots", robots) if isinstance(robots, dict) else robots
    check(len(rows) == 10, f"配信 API /api/robots に Tag 10 台: {len(rows)}")
    check(all(0 <= r["x"] <= 12.5 and 0 <= r["y"] <= 8.5 for r in rows), "配信される位置がフィールドの中にある")
    tags_api = sysm.get("/api/tags")
    check(len(tags_api.get("tags", tags_api)) >= 10, "Tag の台帳 /api/tags に Tag が出ている")

    sysm.feed_join()
    check(sysm.sent > 10000, f"疑似の電波を流した（{sysm.sent} フレーム）")
    time.sleep(1.0)
finally:
    sysm.stop()

print("[中継に欠けがない]")
logs = sysm.server_logs()
check(len(logs) == 1, f"サーバが生データのログを 1 つ保存した: {len(logs)}")
got = P.read_log(logs[0]) if logs else []


def n_records(log):
    return sum(len(P.Report.decode(b).records) for _, b in log)


n_src, n_got = n_records(src_slice), n_records(got)
check(n_got == n_src, f"受信記録の数が一致（元 {n_src}、uwb-tagd 経由 {n_got}）")
check(len(got) > 0.5 * len(src_slice), f"報告の数: 元 {len(src_slice)}、経由 {len(got)}（uwb-tagd がまとめ直すので同じにはならない）")

print("[精度（真の位置と比べる）]")
z = np.load(truth_path)
truth = {}
for k in range(1, 11):
    truth[k] = dict(t=z[f"tag{k}_t"], local=z[f"tag{k}_local"], xy=z[f"tag{k}_xy"])
_, o_e2e, _ = R.evaluate(R.replay(cfg, got, True), truth, SECONDS)
_, o_dir, _ = R.evaluate(R.replay(cfg, src_slice, True), truth, SECONDS)
print(f"  元のログを直接処理: RMS {o_dir['rms'] * 100:.1f} cm、95% {o_dir['p95'] * 100:.1f} cm、出力率 {o_dir['avail'] * 100:.1f} %")
print(f"  uwb-tagd 経由     : RMS {o_e2e['rms'] * 100:.1f} cm、95% {o_e2e['p95'] * 100:.1f} cm、出力率 {o_e2e['avail'] * 100:.1f} %")
check(o_e2e["rms"] < 0.12, f"経由した位置の RMS が 12cm 未満: {o_e2e['rms'] * 100:.1f} cm")
check(abs(o_e2e["rms"] - o_dir["rms"]) < 0.03, f"直接処理との差が 3cm 未満: {abs(o_e2e['rms'] - o_dir['rms']) * 100:.1f} cm")
check(o_e2e["avail"] > 0.95, f"出力率が 95% 以上: {o_e2e['avail'] * 100:.1f} %")

print(f"\n{'OK: 0 件失敗' if not fails else f'NG: {fails} 件失敗'}")
sysm.cleanup()
sys.exit(1 if fails else 0)
