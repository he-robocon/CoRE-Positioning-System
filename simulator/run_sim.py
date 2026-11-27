#!/usr/bin/env python3
"""シミュレーション実行・評価スクリプト

使い方:
  python run_sim.py                       # 既定の条件で1回実行（ログ・グラフを out/ に出力）
  python run_sim.py --compare             # Anchor 4台/6台 × 基準点補正あり/なし を比較
  python run_sim.py --replay out/raw.log  # 保存した生データログをサーバで再生（実機ログにも使える）
  python run_sim.py --calibrate out/raw.log   # ログのAnchor間DS-TWRからAnchor座標を校正 → out/server_calibrated.yaml

出力:
  out/raw.log        サーバが受信したUDPの生バイト列（実機と同じ形式）
  out/truth.npz      評価用の真値
  out/summary.txt    精度のまとめ
  out/*.png          グラフ
"""
from __future__ import annotations

import argparse
import copy
import os
import time

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import yaml

from uwbsim import protocol as P
from uwbsim.server import Server
from uwbsim.sim import Simulator
from uwbsim.calib import solve_anchor_positions

HERE = os.path.dirname(os.path.abspath(__file__))


def load_yaml(p):
    with open(p, encoding="utf-8") as f:
        return yaml.safe_load(f)


def replay(server_cfg, log, reference_correction=None):
    srv = Server(server_cfg, reference_correction)
    for t, b in log:
        srv.feed(t, b)
    return srv


def calibrate_cfg(server_cfg, srv, cal=None):
    """サーバに溜まったAnchor間DS-TWRから座標を校正し、新しい設定を返す。"""
    cal = cal or server_cfg.get("calibration", {})
    dists = srv.twr.pair_distances(cal.get("min_samples", 50))
    pos, delay, resid = solve_anchor_positions({a["id"]: a["pos"] for a in server_cfg["anchors"]}, dists,
                                               cal.get("prior_pos_sigma_m", 0.15), cal.get("prior_delay_sigma_m", 0.05))
    new = copy.deepcopy(server_cfg)
    for a in new["anchors"]:
        if a["id"] in pos:
            a["pos"] = [round(float(v), 4) for v in pos[a["id"]]]
    new["cfg_ver"] = server_cfg["cfg_ver"]
    return new, dists, delay, resid


def evaluate(srv, truth, duration, skip_s=3.0):
    """Tagごとに、出力（Tagローカル時刻）を真の時刻に直して誤差を計算する。"""
    per_tag, all_err = {}, []
    for tid, tr in truth.items():
        out = np.array(srv.outputs.get(tid, []))
        if len(out) == 0:
            per_tag[tid] = dict(n=0, avail=0.0, rms=np.nan, p95=np.nan, max=np.nan, err=np.array([]), t=np.array([]))
            continue
        t_true = np.interp(out[:, 0], tr["local"], tr["t"])
        m = (t_true > skip_s) & (t_true < duration - 0.1)
        t_true, est = t_true[m], out[m, 1:3]
        gt = np.c_[np.interp(t_true, tr["t"], tr["xy"][:, 0]), np.interp(t_true, tr["t"], tr["xy"][:, 1])]
        e = np.linalg.norm(est - gt, axis=1)
        all_err.append(e)
        # 出力を output_lag_s 遅らせているときは、ログの最後のその時間分はまだ出ていない
        expected = (duration - skip_s - 0.1 - float(srv.s.get("output_lag_s", 0.0))) * srv.s["output_hz"]
        per_tag[tid] = dict(n=len(e), avail=min(1.0, len(e) / expected), rms=np.sqrt(np.mean(e ** 2)),
                            p95=np.percentile(e, 95), max=e.max(), err=e, t=t_true, est=est, gt=gt)
    e = np.concatenate(all_err) if all_err else np.array([np.nan])
    overall = dict(rms=np.sqrt(np.mean(e ** 2)), median=np.median(e), p95=np.percentile(e, 95), max=np.max(e),
                   avail=np.mean([v["avail"] for v in per_tag.values()]))
    return per_tag, overall, e


def run_scenario(scenario, server_cfg):
    t0 = time.time()
    sim = Simulator(scenario, server_cfg)
    log, truth, stats = sim.run()
    stats["sim_time_s"] = time.time() - t0
    stats["udp_bytes_per_s"] = sum(len(b) for _, b in log) / scenario["duration_s"]
    return sim, log, truth, stats


def fmt_overall(name, o):
    return (f"{name:<28} RMS {o['rms']*100:6.1f}cm  中央値 {o['median']*100:5.1f}cm  "
            f"95% {o['p95']*100:6.1f}cm  最大 {o['max']*100:6.1f}cm  出力率 {o['avail']*100:5.1f}%")


# ---------------------------------------------------------------------------
def plot_field(sim, per_tag, server_cfg, path, tags_to_show=(1, 4, 7)):
    W, H = sim.sc["field"]
    fig, ax = plt.subplots(figsize=(10, 7))
    ax.add_patch(plt.Rectangle((0, 0), W, H, fill=False, lw=1.5, color="k"))
    for c, d, h in sim.obstacles:
        ax.plot([c[0], d[0]], [c[1], d[1]], color="saddlebrown", lw=5, alpha=0.6)
    for a in server_cfg["anchors"][: sim.sc["num_anchors"]]:
        ax.plot(a["pos"][0], a["pos"][1], "r^", ms=11)
        ax.annotate(f"A{a['id']}", a["pos"][:2], textcoords="offset points", xytext=(5, 5))
    rp = server_cfg["reference"]["pos"]
    ax.plot(rp[0], rp[1], "ms", ms=10)
    ax.annotate("REF", rp[:2], textcoords="offset points", xytext=(5, 5))
    colors = plt.cm.tab10.colors
    for k, tid in enumerate(tags_to_show):
        v = per_tag.get(tid)
        if v is None or v["n"] == 0:
            continue
        ax.plot(v["gt"][:, 0], v["gt"][:, 1], "-", color=colors[k], lw=1, alpha=0.6, label=f"Tag{tid} true")
        ax.plot(v["est"][:, 0], v["est"][:, 1], ".", color=colors[k], ms=3, label=f"Tag{tid} est (5Hz)")
    ax.set_xlim(-1, W + 1); ax.set_ylim(-1, H + 1); ax.set_aspect("equal")
    ax.set_xlabel("x [m]"); ax.set_ylabel("y [m]")
    ax.legend(loc="upper center", ncol=3, fontsize=8, bbox_to_anchor=(0.5, -0.08))
    ax.set_title("Trajectories: truth vs estimate")
    fig.savefig(path, dpi=110, bbox_inches="tight"); plt.close(fig)


def plot_cdf(results, path):
    fig, ax = plt.subplots(figsize=(8, 5))
    for name, e in results:
        e = np.sort(e) * 100
        ax.plot(e, np.linspace(0, 1, len(e)), label=name)
    ax.set_xlim(0, 60); ax.set_ylim(0, 1); ax.grid(alpha=0.3)
    ax.set_xlabel("horizontal error [cm]"); ax.set_ylabel("CDF")
    ax.legend(); ax.set_title("Position error CDF (all tags, 5Hz outputs)")
    fig.savefig(path, dpi=110, bbox_inches="tight"); plt.close(fig)


def plot_err_time(per_tag, path):
    fig, ax = plt.subplots(figsize=(10, 4))
    for tid, v in per_tag.items():
        if v["n"]:
            ax.plot(v["t"], v["err"] * 100, lw=0.7, label=f"Tag{tid}")
    ax.set_xlabel("time [s]"); ax.set_ylabel("error [cm]"); ax.grid(alpha=0.3)
    ax.legend(ncol=5, fontsize=7); ax.set_title("Error over time")
    fig.savefig(path, dpi=110, bbox_inches="tight"); plt.close(fig)


# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default=os.path.join(HERE, "config/scenario.yaml"))
    ap.add_argument("--server", default=os.path.join(HERE, "config/server.yaml"))
    ap.add_argument("--out", default=os.path.join(HERE, "out"))
    ap.add_argument("--compare", action="store_true")
    ap.add_argument("--replay", help="生データログを再生してサーバの出力だけを見る")
    ap.add_argument("--calibrate", help="生データログからAnchor座標を校正する")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    sc, cfg = load_yaml(args.scenario), load_yaml(args.server)

    if args.replay:
        srv = replay(cfg, P.read_log(args.replay))
        print("counters:", srv.counters)
        for tid, o in sorted(srv.outputs.items()):
            print(f"Tag{tid}: {len(o)} outputs, last = ({o[-1][1]:.2f}, {o[-1][2]:.2f})")
        return

    if args.calibrate:
        srv = replay(cfg, P.read_log(args.calibrate))
        new, dists, delay, resid = calibrate_cfg(cfg, srv)
        print("Anchor間の距離（DS-TWR、中央値）:")
        for k, (m, sd, n) in sorted(dists.items()):
            print(f"  {k}: {m:.4f} m  (std {sd*1000:.0f} mm, n={n}, 残差 {resid[k]*1000:+.1f} mm)")
        print("Anchor座標の補正:")
        for a0, a1 in zip(cfg["anchors"], new["anchors"]):
            d = np.array(a1["pos"]) - np.array(a0["pos"])
            print(f"  A{a0['id']}: {a0['pos']} -> {a1['pos']}  (移動 {np.linalg.norm(d[:2])*100:.1f} cm, δ={delay.get(a0['id'],0)*100:+.1f} cm)")
        path = os.path.join(args.out, "server_calibrated.yaml")
        with open(path, "w", encoding="utf-8") as f:
            yaml.safe_dump(new, f, allow_unicode=True, sort_keys=False)
        print("->", path)
        return

    lines = []
    sim, log, truth, stats = run_scenario(sc, cfg)
    P.write_log(os.path.join(args.out, "raw.log"), log)
    np.savez(os.path.join(args.out, "truth.npz"),
             **{f"tag{k}_{f}": v[f] for k, v in truth.items() for f in ("t", "local", "xy")})
    lines.append(f"シナリオ: {sc['duration_s']}秒, Anchor {sc['num_anchors']}台, Tag {len(truth)}台, seed {sc['seed']}")
    lines.append(f"UWB送信 {stats['uwb_tx']}, 受信 {stats['uwb_rx']}, NLOS {stats['nlos']} "
                 f"({stats['nlos']/max(1,stats['uwb_rx'])*100:.1f}%), 取りこぼし {stats['lost']}, UDP欠落 {stats['udp_lost']}")
    lines.append(f"UDPの通信量 {stats['udp_bytes_per_s']/1000:.1f} kB/s, UDPパケット {len(log)}")

    srv_on = replay(cfg, log, True)
    srv_off = replay(cfg, log, False)
    pt_on, o_on, e_on = evaluate(srv_on, truth, sc["duration_s"])
    pt_off, o_off, e_off = evaluate(srv_off, truth, sc["duration_s"])
    lines.append("")
    lines.append(fmt_overall("Anchor6台・補正あり", o_on))
    lines.append(fmt_overall("Anchor6台・補正なし", o_off))
    lines.append("")
    lines.append("Tagごと（補正あり）")
    for tid, v in sorted(pt_on.items()):
        lines.append(f"  Tag{tid:<3} z={truth[tid]['z']:.2f}m  RMS {v['rms']*100:5.1f}cm  95% {v['p95']*100:5.1f}cm  "
                     f"最大 {v['max']*100:5.1f}cm  出力率 {v['avail']*100:5.1f}%")
    lines.append("")
    lines.append(f"サーバのカウンタ: {srv_on.counters}")
    lines.append("基準点バイアス推定 [cm] (i,j): " +
                 ", ".join(f"{k}:{v[0]*100:+.1f}" for k, v in sorted(srv_on.bias.items())))
    lines.append(f"Anchorの監視: {srv_on.anchor_status}")

    cdf = [("6 anchors, ref ON", e_on), ("6 anchors, ref OFF", e_off)]
    if args.compare:
        rows = []
        sc4 = copy.deepcopy(sc); sc4["num_anchors"] = 4
        _, log4, truth4, _ = run_scenario(sc4, cfg)
        for label, name, rc in (("Anchor4台・補正あり", "4 anchors, ref ON", True),
                                ("Anchor4台・補正なし", "4 anchors, ref OFF", False)):
            _, o, e = evaluate(replay(cfg, log4, rc), truth4, sc4["duration_s"])
            rows.append(fmt_overall(label, o)); cdf.append((name, e))
        scc = copy.deepcopy(sc); scc["nlos"]["obstacles"] = []; scc["nlos"]["robot_body_radius_m"] = 0.0
        _, logc, truthc, _ = run_scenario(scc, cfg)
        _, o, e = evaluate(replay(cfg, logc, True), truthc, scc["duration_s"])
        rows.append(fmt_overall("6台・補正あり・NLOSなし", o)); cdf.append(("6 anchors, ref ON, no NLOS", e))
        # Anchorの測量誤差が大きい場合（10cm）：校正なし / Anchor間DS-TWRで校正
        scs = copy.deepcopy(sc); scs["noise"]["anchor_survey_sigma_m"] = 0.10
        _, logs, truths, _ = run_scenario(scs, cfg)
        srv_s = replay(cfg, logs, True)
        _, o, e = evaluate(srv_s, truths, scs["duration_s"])
        rows.append(fmt_overall("測量誤差10cm・校正なし", o)); cdf.append(("survey 10cm, no calib", e))
        cal_cfg, _, _, _ = calibrate_cfg(cfg, srv_s)
        _, o, e = evaluate(replay(cal_cfg, logs, True), truths, scs["duration_s"])
        rows.append(fmt_overall("測量誤差10cm・校正あり", o)); cdf.append(("survey 10cm, DS-TWR calib", e))
        lines[6:6] = rows

    plot_field(sim, pt_on, cfg, os.path.join(args.out, "trajectories.png"))
    plot_cdf(cdf, os.path.join(args.out, "error_cdf.png"))
    plot_err_time(pt_on, os.path.join(args.out, "error_time.png"))
    txt = "\n".join(lines)
    print(txt)
    with open(os.path.join(args.out, "summary.txt"), "w", encoding="utf-8") as f:
        f.write(txt + "\n")


if __name__ == "__main__":
    main()
