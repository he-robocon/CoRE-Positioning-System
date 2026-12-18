#!/usr/bin/env python3
"""ログから、機械学習用のデータセット（NumPy の .npz）を書き出す

生ログ（server/logs/raw_*.log）を今の測位計算に流し、次の 2 つの表と、条件（meta）を 1 つのファイルにする。

  rx   受信 1 回ごと（Anchor のパケットを Tag・基準点が受信した 1 件）
       node_type, node_id, server_t, anchor, seq, rx_pwr, fp_pwr, nlos_db(=rx_pwr−fp_pwr), cir_q, flags
       → NLOS（遮られたか）の判定、受信品質から雑音の大きさを当てる、などの入力に使う
  meas TDoA の測定 1 本ごと（Tag のものだけ）
       tag, t（Tag の時計）, server_t, i, j, dt_ij, meas（基準点補正の前の距離差）, nlos_db,
       bias（そのとき引いた基準点補正 b_ij。なければ 0）, result（0 = 採用 / 1 = 棄却 / 2 = 初期化）,
       px, py, pz（疑似の真値 = 測位計算がなめらかにした出力を、t に補間した位置。範囲外は NaN）,
       speed（その点での速さ [m/s]）, static（前後 0.5 s で動きが 5 cm 未満なら 1）,
       resid（meas − 疑似の真値から計算した距離差。補正前）, resid_corr（resid − bias）

注意（大事）:
  * 「疑似の真値」は測位計算自身の出力なので、真の位置ではない。これで学習したものは、測位計算が気づけない誤り
    （全体にそろったずれ・遮り）は直せない。本当の正解は fieldtest の静止点（evaluate_points）・線上の移動
    （evaluate_path）・別の方法で測った位置から作る。詳しくは docs/ML_PREP.md
  * 学習と評価は、ログ（試合）・日ごとに分ける。同じログの中で時間をランダムに分けると、ほぼ同じ点が両方に入って、
    実際より良く見える

使い方:
  python3 export_dataset.py server/logs/raw_20261220_093000.log --out day1.npz
  python3 export_dataset.py LOG --calib server/logs/calibration.json --out day1.npz
  python3 export_dataset.py LOG --out day1.npz --csv       # day1.rx.csv・day1.meas.csv も書く（表計算・pandas 用）
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np

import ftcommon as F
from analyze_session import load_cfg

P = F.P
RESULT = {"ok": 0, "reject": 1, "init": 2}
RX_COLS = ["node_type", "node_id", "server_t", "anchor", "seq", "rx_pwr", "fp_pwr", "nlos_db", "cir_q", "flags"]
MEAS_COLS = ["tag", "t", "server_t", "i", "j", "dt_ij", "meas", "nlos_db", "bias", "result",
             "px", "py", "pz", "speed", "static", "resid", "resid_corr"]


class RecordingServer(F.Server):
    """測位計算に、Tag の TDoA の測定 1 本ごとの記録を足したもの（計算は変えない）"""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.rows: list[list] = []

    def _on_tdoa(self, ns, i, j, t, dtij, meas, nlos_db, server_t):
        rec = None
        if ns.node_type == P.NODE_TAG and ns.ekf is not None:
            b = self.bias.get((i, j))
            bias = b[0] if (self.ref_corr and b is not None and b[1] >= self.s["bias_min_samples"]) else 0.0
            before = {k: self.counters.get(k, 0) for k in RESULT}
            rec = [ns.node_id, t, server_t, i, j, dtij, meas, nlos_db, bias]
        super()._on_tdoa(ns, i, j, t, dtij, meas, nlos_db, server_t)
        if rec is not None:
            res = next((v for k, v in RESULT.items() if self.counters.get(k, 0) > before[k]), 0)
            self.rows.append(rec + [res])


def parse_rx(log):
    """生ログから、受信 1 回ごとの表（rx）を作る。読めない報告・Anchor パケットでない記録は飛ばす"""
    rows = []
    for t, b in log:
        try:
            rep = P.Report.decode(b)
        except Exception:
            continue
        for r in rep.records:
            try:
                pkt = P.AnchorPacket.decode(r.payload)
            except Exception:
                continue
            rows.append([rep.node_type, rep.node_id, t, pkt.anchor_id, pkt.seq, r.rx_pwr, r.fp_pwr, r.rx_pwr - r.fp_pwr,
                         r.cir_q, r.flags])
    return np.array(rows, float).reshape(-1, len(RX_COLS))


def pseudo_truth(rows: np.ndarray, outs: dict, anc: dict, tag_z: dict):
    """測定ごとに、疑似の真値（出力の補間）・速さ・静止・残差を足す。rows の列は MEAS_COLS の前半（10 列）"""
    n = len(rows)
    extra = np.full((n, 7), np.nan)       # px, py, pz, speed, static, resid, resid_corr
    for tid in np.unique(rows[:, 0]).astype(int):
        o = np.array([(a, x, y) for a, x, y, *_ in outs.get(tid, [])], float)
        if len(o) < 5:
            continue
        sel = np.where(rows[:, 0] == tid)[0]
        t = rows[sel, 1]
        ok = (t >= o[0, 0]) & (t <= o[-1, 0])
        s = sel[ok]
        tt = rows[s, 1]
        px, py = np.interp(tt, o[:, 0], o[:, 1]), np.interp(tt, o[:, 0], o[:, 2])
        # 速さ・静止: 出力の間隔（約 1/output_hz）の差分から
        vx, vy = np.gradient(o[:, 1], o[:, 0]), np.gradient(o[:, 2], o[:, 0])
        sp = np.hypot(np.interp(tt, o[:, 0], vx), np.interp(tt, o[:, 0], vy))
        a, b = np.interp(tt - 0.5, o[:, 0], o[:, 1]), np.interp(tt + 0.5, o[:, 0], o[:, 1])
        c, d = np.interp(tt - 0.5, o[:, 0], o[:, 2]), np.interp(tt + 0.5, o[:, 0], o[:, 2])
        static = (np.hypot(b - a, d - c) < 0.05).astype(float)
        z = float(tag_z.get(tid, 1.0))
        ai = np.array([anc[int(i)] for i in rows[s, 3]])
        aj = np.array([anc[int(j)] for j in rows[s, 4]])
        p = np.stack([px, py, np.full_like(px, z)], 1)
        expect = np.linalg.norm(p - aj, axis=1) - np.linalg.norm(p - ai, axis=1)
        resid = rows[s, 6] - expect
        extra[s] = np.stack([px, py, np.full_like(px, z), sp, static, resid, resid - rows[s, 8]], 1)
    return extra


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("log")
    ap.add_argument("--out", required=True, help="output .npz")
    ap.add_argument("--config", default=F.DEFAULT_CFG)
    ap.add_argument("--calib")
    ap.add_argument("--default-z", type=float, default=1.0)
    ap.add_argument("--csv", action="store_true")
    a = ap.parse_args()

    log = P.read_log(a.log)
    if not log:
        print("ERROR: the log is empty")
        return 1
    cfg = load_cfg(a.config, a.calib)
    known = {t["id"] for t in cfg["tags"]}
    for _, b in log:
        k = P.peek_node(b)
        if k is not None and k[0] == P.NODE_TAG and k[1] not in known:
            known.add(k[1])
            cfg["tags"].append({"id": k[1], "robot": f"TAG{k[1]}", "antenna_z": a.default_z})
            print(f"WARNING: tag {k[1]} is not in the config; assuming antenna_z={a.default_z} m", file=sys.stderr)
    s = RecordingServer(cfg)
    for t, b in log:
        s.feed(t, b)
    rows = np.array(s.rows, float).reshape(-1, 10)
    extra = pseudo_truth(rows, s.outputs, s.anc, s.tag_z)
    meas = np.concatenate([rows[:, :10], extra], 1)
    rx = parse_rx(log)

    meta = dict(log=os.path.basename(a.log), packets=len(log), seconds=log[-1][0] - log[0][0],
                anchors={int(k): [float(x) for x in v] for k, v in s.anc.items()}, tag_z={int(k): float(v) for k, v in s.tag_z.items()},
                solver=cfg["solver"], counters={k: int(v) for k, v in s.counters.items()},
                rx_cols=RX_COLS, meas_cols=MEAS_COLS)
    side = a.log + ".session.json"
    if os.path.exists(side):
        meta["session"] = json.load(open(side, encoding="utf-8"))
    mk = F.default_marker_path(a.log)
    if os.path.exists(mk):
        meta["markers"] = [list(m) for m in F.read_markers(mk)]
    np.savez_compressed(a.out, rx=rx, meas=meas, meta=json.dumps(meta, ensure_ascii=False, default=str))
    ok = np.isfinite(meas[:, 15])
    print(f"Wrote {a.out}: rx {len(rx)} rows, meas {len(meas)} rows ({int(ok.sum())} with a pseudo-truth label, "
          f"{int(np.nansum(meas[:, 14]))} static)")
    if a.csv:
        base = os.path.splitext(a.out)[0]
        np.savetxt(base + ".rx.csv", rx, delimiter=",", header=",".join(RX_COLS), comments="")
        np.savetxt(base + ".meas.csv", meas, delimiter=",", header=",".join(MEAS_COLS), comments="")
        print(f"Wrote {base}.rx.csv and {base}.meas.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
