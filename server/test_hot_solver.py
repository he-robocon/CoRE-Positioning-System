#!/usr/bin/env python3
"""ロボットの加速度などの設定を変えても、位置測位のデータ（追跡・推定・向き・軌跡）を保つテスト（実機なし）
  python3 server/test_hot_solver.py [simulator/out/raw.log]

加速度の想定（accel_sigma）・TDoA の雑音・NLOS・外れ値のゲートは、動いている推定器にそのまま渡す（測位の状態を作り直さない）。
出力の周期・なめらかさ・Anchor の外に許す幅・補正のスイッチは、推定器が起動時に持つ値なので、今までどおり作り直す。
"""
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


cfg = yaml.safe_load(open(os.path.join(HERE, "..", "simulator", "config", "server.yaml"), encoding="utf-8"))
log = L.P.read_log(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "simulator", "out", "raw.log"))
tmp = tempfile.mkdtemp()
live = L.Live(cfg, None, "TEST", bias_file=os.path.join(tmp, "b.json"), calib_file=os.path.join(tmp, "c.json"))
t0 = log[0][0]
state = dict(k=-1, i=0)


def feed_until(sec):
    while state["i"] < len(log) and log[state["i"]][0] - t0 <= sec:
        t, b = log[state["i"]]
        state["i"] += 1
        live.now = (lambda tt=t - t0: tt)
        live.feed(b)
        k = int((t - t0) * 5)
        if k != state["k"]:
            live.sample()
            state["k"] = k


feed_until(20)
srv0 = live.srv
ekfs0 = {k: ns.ekf for k, ns in srv0.nodes.items() if getattr(ns, "ekf", None) is not None}
tg0 = {t["id"]: t for t in live.snapshot()["tags"]}
check(len(ekfs0) >= 5 and sum(t["status"] == "TRACKING" for t in tg0.values()) >= 5, f"まず追跡している（推定器 {len(ekfs0)} 台）")
hist0 = len(live.heading_est)
trail0 = {i: len(t["trail"]) for i, t in tg0.items()}

print("[加速度を変える]")
rows = live.calib_set_solver({"accel_sigma": 10.0})
check(live.srv is srv0, "測位（Server）を作り直さない")
check(all(live.srv.nodes[k].ekf is e for k, e in ekfs0.items()), "各 Tag の推定器もそのまま（作り直さない）")
check(next(e for e in ekfs0.values()).cfg["accel_sigma"] == 10.0, "動いている推定器が、新しい加速度（10 m/s²）を使う")
check(any(r["key"] == "accel_sigma" and r["value"] == 10.0 and r["changed"] for r in rows), "設定ページの値も 10.0 になる")
live.sample()
tg1 = {t["id"]: t for t in live.snapshot()["tags"]}
check(all(tg1[i]["status"] == "TRACKING" and tg1[i]["x"] is not None for i in tg1 if tg0[i]["status"] == "TRACKING"), "追跡は途切れない（位置が出たまま）")
check(all(len(tg1[i]["trail"]) >= trail0[i] for i in tg1) and len(live.heading_est) >= hist0, "軌跡・向きの推定も残る")
feed_until(26)
tg2 = {t["id"]: t for t in live.snapshot()["tags"]}
check(all(tg2[i]["status"] == "TRACKING" for i in tg2 if tg0[i]["status"] == "TRACKING"), "変えたあとも受信が続けば追跡を続ける")
check(live.store.solver.get("accel_sigma") == 10.0, "それでも設定は保存される（次の起動でも使う）")

print("[移動速度の上限]")
srv_v = live.srv
live.calib_set_solver({"max_speed_mps": 4.0})
check(live.srv is srv_v and all(live.srv.nodes[k].ekf is e for k, e in ekfs0.items()), "移動速度の上限を変えても、測位・推定器を作り直さない")
check(next(e for e in ekfs0.values()).cfg["max_speed_mps"] == 4.0, "動いている推定器が新しい上限（4 m/s）を使う")
feed_until(24)
live.calib_set_solver({"max_speed_mps": 0.0})
check(live.srv is srv_v, "0（上限なし）に戻しても作り直さない")

print("[ほかの「そのまま使える」設定]")
srv1 = live.srv
live.calib_set_solver({"meas_sigma_m": 0.1, "nlos_sigma_scale": 3.0, "nlos_db_threshold": 7.0, "gate_chi2": 11.0, "accel_sigma": 5.0})
check(live.srv is srv1, "雑音・NLOS・ゲート・加速度をまとめて変えても作り直さない")

print("[作り直しが要る設定は今までどおり]")
live.calib_set_solver({"output_hz": 10})
check(live.srv is not srv1, "出力の周期は、測位を作り直す")
srv2 = live.srv
live.calib_set_solver({"accel_sigma": 6.0, "bound_margin_m": 2.0})
check(live.srv is not srv2, "ほかの設定が 1 つでも混ざるときは、作り直す")

print("[設定ファイルの値に戻す]")
feed_until(32)
srv3 = live.srv
live.calib_set_solver({"accel_sigma": 8.0})
check(live.srv is srv3, "（もう一度変える）作り直さない")
live.calib_revert_solver(["accel_sigma"])
check(live.srv is srv3 and live.srv.s["accel_sigma"] == cfg["solver"]["accel_sigma"], "加速度だけ設定ファイルの値に戻すときも、作り直さない")
live.calib_revert_solver()
check(live.srv is not srv3, "全部を戻すときは、今までどおり作り直す")

print("\nOK" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
