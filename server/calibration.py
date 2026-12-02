"""校正ページ（管理者画面 /calibration）の計算と保存

HTTP や時計に依存しない（実機なしでテストできるように live_server.py から分けてある）。

  pair_stats / solve_antenna / solve_positions
      Anchor 同士の DS-TWR から、アンテナ遅延と Anchor 座標を求める（fieldtest/calib_antenna.py と同じ計算）
  StaticCheck
      既知の点に Tag を置いて、位置の誤差（偏り・ばらつき・RMS）を測る（fieldtest/evaluate_points.py のライブ版）
  CalibStore
      校正ページの設定（今のアンテナ遅延・Anchor 座標の上書き・測定点）を calibration.json に保存する
"""
from __future__ import annotations

import json
import math
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "simulator"))
from uwbsim import protocol as P  # noqa: E402
from uwbsim.calib import solve_anchor_positions  # noqa: E402

TICK_M = P.C * P.TICK_S            # 1tick あたりの距離 ≒ 4.69mm
DEFAULT_ANTENNA_DELAY = 16385      # DW3000 系の既定値（QM33120 の既定は実機で確認する。fieldtest/PROCEDURE.md）
ANTENNA_SAMPLES = 200              # アンテナ遅延の校正に勧めるペアごとの DS-TWR の回数（calib_antenna.py と同じ）


def _finite(v) -> float:
    v = float(v)
    if not math.isfinite(v):
        raise ValueError("数値ではありません")  # ja: 校正ページに出す文
    return v


# ---------------------------------------------------------------------------
# Anchor 同士の DS-TWR
def pair_stats(samples: dict, anc: dict) -> list[dict]:
    """ペアごとの DS-TWR（中央値・標準偏差・回数）と、設定の座標から求めた距離との差。
    samples: (i, j) -> 距離 [m] の列。anc: id -> 座標 (x, y, z)。単位は m"""
    rows = []
    for (i, j), v in sorted(samples.items()):
        if i not in anc or j not in anc or len(v) == 0:
            continue
        a = np.asarray(v, float)
        true = float(np.linalg.norm(np.asarray(anc[i], float) - np.asarray(anc[j], float)))
        med = float(np.median(a))
        rows.append(dict(i=int(i), j=int(j), n=int(len(a)), measured=med, std=float(a.std()),
                         true=true, error=med - true))
    return rows


def _dists(rows, min_samples):
    return {(r["i"], r["j"]): (r["measured"], r["std"], r["n"]) for r in rows if r["n"] >= min_samples}


def _solvable(dists, anc_ids):
    ids = sorted({i for k in dists for i in k} & set(anc_ids))
    # 3 台以上で、式（ペア）が未知数（Anchor）より少なくないこと
    return ids, len(ids) >= 3 and len(dists) >= len(ids)


def solve_antenna(rows, anc: dict, current: dict, min_samples=ANTENNA_SAMPLES, pos_sigma=0.005) -> dict:
    """座標は実測どおり（pos_sigma = 5mm）に固定して、Anchor ごとのアンテナ遅延のずれ δ を求める。

    測った距離 − 真の距離 = δ_i + δ_j。δ_i > 0（距離が長く出る）なら遅延の設定値が小さすぎるので、
    送信・受信の両方の設定値に Δ = δ_i / (c · 1tick) を足す。current: id -> 今の設定値 [tick]"""
    dists = _dists(rows, min_samples)
    ids, ok = _solvable(dists, anc)
    out = dict(ok=False, reason="", min_samples=min_samples, anchors=[], residual_rms_mm=None, pairs=[])
    if not ok:
        out["reason"] = (f"3 台以上の Anchor で、ペアごとに {min_samples} 回以上の DS-TWR が必要です"  # ja: 校正ページに出す文
                         f"（いま {len(dists)} ペア、Anchor {ids}）")  # ja: 校正ページに出す文
        return out
    sub = {i: anc[i] for i in ids}
    dists = {k: v for k, v in dists.items() if k[0] in sub and k[1] in sub}
    _, delay, resid = solve_anchor_positions(sub, dists, prior_pos_sigma=pos_sigma, prior_delay_sigma=1.0,
                                             meas_sigma=0.01)
    rms = float(np.sqrt(np.mean([r * r for r in resid.values()])))
    for i in sorted(anc):
        cur = int(current.get(i, DEFAULT_ANTENNA_DELAY))
        if i in delay:
            dt = int(round(delay[i] / TICK_M))
            out["anchors"].append(dict(id=int(i), delta_mm=delay[i] * 1000, delta_ticks=dt, current=cur, new=cur + dt))
        else:
            out["anchors"].append(dict(id=int(i), delta_mm=None, delta_ticks=None, current=cur, new=None))
    out["pairs"] = [dict(i=int(k[0]), j=int(k[1]), resid_mm=r * 1000) for k, r in sorted(resid.items())]
    out["residual_rms_mm"] = rms * 1000
    out["ok"] = True
    return out


def solve_positions(rows, anc: dict, min_samples=ANTENNA_SAMPLES, prior_pos_sigma=0.15, prior_delay_sigma=0.05) -> dict:
    """座標（x, y）とアンテナ遅延を一緒に求める。測量値の不確かさ（prior_pos_sigma）を拘束条件にする。
    高さ z は動かさない。測量値が ±数 cm で合っているなら、座標はあまり動かない（動くなら測り間違いを疑う）"""
    dists = _dists(rows, min_samples)
    ids, ok = _solvable(dists, anc)
    out = dict(ok=False, reason="", min_samples=min_samples, anchors=[], residual_rms_mm=None)
    if not ok:
        out["reason"] = (f"3 台以上の Anchor で、ペアごとに {min_samples} 回以上の DS-TWR が必要です"  # ja: 校正ページに出す文
                         f"（いま {len(dists)} ペア、Anchor {ids}）")  # ja: 校正ページに出す文
        return out
    sub = {i: anc[i] for i in ids}
    dists = {k: v for k, v in dists.items() if k[0] in sub and k[1] in sub}
    pos, delay, resid = solve_anchor_positions(sub, dists, prior_pos_sigma=prior_pos_sigma,
                                               prior_delay_sigma=prior_delay_sigma, meas_sigma=0.01)
    for i in sorted(anc):
        cur = [float(v) for v in anc[i]]
        if i in pos:
            new = [float(v) for v in pos[i]]
            out["anchors"].append(dict(id=int(i), config=cur, solved=new, delta_mm=delay[i] * 1000,
                                       move_mm=float(np.linalg.norm(np.array(new[:2]) - np.array(cur[:2]))) * 1000))
        else:
            out["anchors"].append(dict(id=int(i), config=cur, solved=None, delta_mm=None, move_mm=None))
    out["residual_rms_mm"] = float(np.sqrt(np.mean([r * r for r in resid.values()]))) * 1000
    out["ok"] = True
    return out


def clean_positions(values, known_ids) -> dict:
    """{id: [x, y, z]} を検査して整える。知らない Anchor・おかしな値は ValueError"""
    if not isinstance(values, dict) or not values:
        raise ValueError("positions は {id: [x, y, z]} の形にしてください")  # ja: 校正ページに出す文
    out = {}
    for k, v in values.items():
        i = int(k)
        if i not in known_ids:
            raise ValueError(f"知らない Anchor です: {i}")  # ja: 校正ページに出す文
        if not isinstance(v, (list, tuple)) or len(v) != 3:
            raise ValueError("座標は [x, y, z] の形にしてください")  # ja: 校正ページに出す文
        p = [round(_finite(c), 4) for c in v]
        if any(abs(c) > 1000 for c in p):
            raise ValueError("座標が範囲外です")  # ja: 校正ページに出す文
        out[i] = p
    return out


def clean_antenna(values) -> dict:
    """{id: tick} を検査して整える。アンテナ遅延は 16 bit の整数"""
    if not isinstance(values, dict):
        raise ValueError("antenna_current は {id: tick} の形にしてください")  # ja: 校正ページに出す文
    out = {}
    for k, v in values.items():
        t = int(_finite(v))
        if not 0 <= t <= 65535:
            raise ValueError("アンテナ遅延は 0〜65535 にしてください")  # ja: 校正ページに出す文
        out[int(k)] = t
    return out


TAG_Z_MAX = 3.0          # Tag のアンテナ高さの上限 [m]。ロボットは高さ 1.0m 以下だが、台の上に置いた試験なども許す


def clean_tags(values) -> dict:
    """Tag の設定 [{id, antenna_z, robot?}] を検査して整える → {id: {robot, antenna_z}}。
    id は 0〜255（報告の node_id は 1 バイト）で重複なし、高さは 0〜3 m（0.1mm に丸める）、ロボット名は印字できる文字で 32 文字まで。
    おかしければ ValueError"""
    if not isinstance(values, list) or not values:
        raise ValueError("Tag は {id, antenna_z} の配列にしてください（1 つ以上）")  # ja: 校正ページに出す文
    out = {}
    for v in values:
        if not isinstance(v, dict):
            raise ValueError("Tag は {id, antenna_z} の形にしてください")  # ja: 校正ページに出す文
        try:
            raw_id = _finite(v.get("id"))
        except (TypeError, ValueError):
            raise ValueError("Tag の id は数値にしてください") from None  # ja: 校正ページに出す文
        tid = int(raw_id)
        if tid != raw_id or not 0 <= tid <= 255:
            raise ValueError("Tag の id は 0〜255 の整数にしてください（報告の node_id は 1 バイト）")  # ja: 校正ページに出す文
        if tid in out:
            raise ValueError(f"Tag の id {tid} が重複しています")  # ja: 校正ページに出す文
        try:
            z = _finite(v.get("antenna_z"))
        except (TypeError, ValueError):
            raise ValueError(f"Tag {tid} の高さ（antenna_z）は数値にしてください") from None  # ja: 校正ページに出す文
        if not 0.0 <= z <= TAG_Z_MAX:
            raise ValueError(f"Tag {tid} の高さは 0〜{TAG_Z_MAX:g} m にしてください（床からアンテナまで）")  # ja: 校正ページに出す文
        robot = " ".join("".join(c if c.isprintable() else " " for c in str(v.get("robot") or "")).split())[:32]
        out[tid] = dict(robot=robot, antenna_z=round(z, 4))
    return out


def clean_references(values, max_refs=8) -> list[dict]:
    """基準点の一覧 [{id, pos: [x, y, z]}] を検査して整える（id は 1〜255 で重複なし、1〜max_refs 個）"""
    if not isinstance(values, list) or not values:
        raise ValueError("基準点は {id, pos: [x, y, z]} の配列にしてください（1 つ以上）")  # ja: 校正ページに出す文
    if len(values) > max_refs:
        raise ValueError(f"基準点は {max_refs} 個までです")  # ja: 校正ページに出す文
    out, seen = [], set()
    for v in values:
        if not isinstance(v, dict):
            raise ValueError("基準点は {id, pos: [x, y, z]} の形にしてください")  # ja: 校正ページに出す文
        rid = int(_finite(v.get("id")))
        if not 1 <= rid <= 255:
            raise ValueError("基準点の id は 1〜255 にしてください（報告の node_id は 1 バイト）")  # ja: 校正ページに出す文
        if rid in seen:
            raise ValueError(f"基準点の id {rid} が重複しています")  # ja: 校正ページに出す文
        seen.add(rid)
        pos = v.get("pos")
        if not isinstance(pos, (list, tuple)) or len(pos) != 3:
            raise ValueError("基準点の位置は [x, y, z] の形にしてください")  # ja: 校正ページに出す文
        p = [round(_finite(c), 4) for c in pos]
        if any(abs(c) > 1000 for c in p):
            raise ValueError("基準点の位置が範囲外です")  # ja: 校正ページに出す文
        out.append(dict(id=rid, pos=p))
    return out


def clean_label(label, default="P") -> str:
    s = "".join(c for c in str(label).strip().upper()[:16] if c.isprintable() and not c.isspace())
    return s or default


def clean_points(values) -> list[dict]:
    """測定点の一覧 [{label, x, y}] を検査して整える（ラベルは大文字、重複は後のものを残す、最大 50 点）"""
    if not isinstance(values, list):
        raise ValueError("points は配列にしてください")  # ja: 校正ページに出す文
    seen = {}
    for p in values[:50]:
        if not isinstance(p, dict):
            raise ValueError("点は {label, x, y} の形にしてください")  # ja: 校正ページに出す文
        label = clean_label(p.get("label"), "")
        if not label:
            raise ValueError("点にはラベルが必要です")  # ja: 校正ページに出す文
        seen[label] = dict(label=label, x=round(_finite(p.get("x")), 4), y=round(_finite(p.get("y")), 4))
    return list(seen.values())


# ---------------------------------------------------------------------------
# 静止点の精度
def point_stats(est, x: float, y: float) -> dict | None:
    """est: [(x, y)]（推定位置）。真の位置 (x, y) からの誤差を集計する（単位 m）。evaluate_points.py と同じ式"""
    if len(est) == 0:
        return None
    est = np.asarray(est, float)
    err = est - [x, y]
    e = np.linalg.norm(err, axis=1)
    mean = err.mean(axis=0)
    return dict(n=int(len(e)), mean_dx=float(mean[0]), mean_dy=float(mean[1]),
                bias=float(np.linalg.norm(mean)), rms=float(np.sqrt(np.mean(e ** 2))),
                std=float(np.sqrt(np.mean(np.sum((est - est.mean(axis=0)) ** 2, axis=1)))),
                p95=float(np.percentile(e, 95)), max=float(e.max()))


def overall(results) -> dict | None:
    """点ごとの結果（同じラベルは最後のものだけ）を、数で重みを付けて合わせる"""
    last = {}
    for r in results:
        if r.get("ok"):
            last[r["label"]] = r
    if not last:
        return None
    rs = list(last.values())
    n = sum(r["n"] for r in rs)
    return dict(points=len(rs), n=n, rms=float(np.sqrt(sum(r["rms"] ** 2 * r["n"] for r in rs) / n)),
                worst_bias=max(r["bias"] for r in rs), worst_p95=max(r["p95"] for r in rs))


class StaticCheck:
    """既知の点に Tag を置いて、位置の誤差を測る。

    start() してから settle_s 秒は捨て（置いた直後は手が動いている。出力は output_lag_s だけ遅れて届くのも含めて）、
    そのあと duration_s 秒の出力（Tag の位置）を集めて、真の位置との差を集計する。
    時刻はすべて呼ぶ側が渡す（サーバの時計）"""

    MIN_FIXES = 5               # これより少なければ失敗として記録する

    def __init__(self, max_results=200):
        self.active = None
        self.results = []
        self.max_results = max_results

    def start(self, now, tag_id, label, x, y, duration_s=30.0, settle_s=3.0, meta=None):
        duration_s, settle_s = _finite(duration_s), _finite(settle_s)
        if not 1.0 <= duration_s <= 600.0:
            raise ValueError("測定時間は 1〜600 秒にしてください")  # ja: 校正ページに出す文
        if not 0.0 <= settle_s <= 60.0:
            raise ValueError("待ち時間は 0〜60 秒にしてください")  # ja: 校正ページに出す文
        self.active = dict(tag=int(tag_id), label=clean_label(label), x=_finite(x), y=_finite(y), t0=now,
                           settle=settle_s, duration=duration_s, est=[], meta=dict(meta or {}))
        return self.active["label"]

    def cancel(self):
        self.active = None

    def clear(self):
        self.results = []

    def feed(self, tag_id, outputs, now):
        """Tag の新しい出力 [(tag 時刻, x, y, サーバ時刻)] を渡す。測定が終わっていれば結果を返す"""
        a = self.active
        if a is None:
            return None
        if a["tag"] == tag_id:
            t_ok, t_end = a["t0"] + a["settle"], a["t0"] + a["settle"] + a["duration"]
            a["est"].extend((o[1], o[2]) for o in outputs if t_ok <= o[3] < t_end)
        return self.tick(now)

    def tick(self, now):
        a = self.active
        if a is None or now < a["t0"] + a["settle"] + a["duration"]:
            return None
        self.active = None
        st = point_stats(a["est"], a["x"], a["y"])
        r = dict(label=a["label"], x=a["x"], y=a["y"], tag=a["tag"], settle=a["settle"], duration=a["duration"],
                 at=time.strftime("%H:%M:%S"), meta=a["meta"], ok=bool(st and st["n"] >= self.MIN_FIXES))
        if st:
            r.update(st)
            # 散らばりの図用に、真の位置からの差 [mm] を最大 150 個に間引いて持つ
            step = max(1, len(a["est"]) // 150)
            r["scatter"] = [[round((e[0] - a["x"]) * 1000, 1), round((e[1] - a["y"]) * 1000, 1)]
                            for e in a["est"][::step]]
        if not r["ok"]:
            r["reason"] = f"位置が {st['n'] if st else 0} 回しか出ませんでした（{self.MIN_FIXES} 回以上必要）。Tag は追跡できていますか？"  # ja: 校正ページに出す文
        self.results.append(r)
        del self.results[:-self.max_results]
        return r

    def status(self, now) -> dict:
        a = self.active
        act = None
        if a is not None:
            el = now - a["t0"]
            act = dict(label=a["label"], x=a["x"], y=a["y"], tag=a["tag"], n=len(a["est"]),
                       phase="SETTLING" if el < a["settle"] else "MEASURING",
                       elapsed=round(max(el, 0.0), 1), settle=a["settle"], duration=a["duration"],
                       remaining=round(max(a["t0"] + a["settle"] + a["duration"] - now, 0.0), 1))
        return dict(active=act, results=[{k: v for k, v in r.items()} for r in self.results],
                    overall=overall(self.results))


# ---------------------------------------------------------------------------
class CalibStore:
    """校正ページの設定の保存先（calibration.json）。

      antenna_current  Anchor ごとの今のアンテナ遅延の設定値（Tab5 のコンソールで入れた値。サーバは知る手段がない）
      anchors          校正で決めた Anchor 座標（設定ファイルの値の上書き）。null なら設定ファイルのまま
      offsets          自己校正で求めた Anchor ごとの距離のオフセット [m]（null なら使わない）
      references       校正ページで決めた基準点の一覧（同上）
      points           静止点の測定点
      tags             校正ページで入力した Tag の高さ・ロボット名 {id: {robot, antenna_z}}（設定ファイルの値の上書き。設定にない Tag の追加も）
    path が空か readonly なら、メモリの上だけで保存しない（再生のとき）"""

    def __init__(self, path: str | None = None, readonly: bool = False):
        self.path = path or None
        self.readonly = readonly
        self.antenna_current: dict[int, int] = {}
        self.anchors: dict[int, list] | None = None
        self.offsets: dict[int, float] | None = None      # 自己校正で求めた Anchor ごとの距離のオフセット [m]（null なら使わない）
        self.points: list[dict] = []
        self.references: list[dict] | None = None      # 校正ページで決めた基準点（設定ファイルの値の上書き）
        self.tags: dict[int, dict] = {}                # 校正ページで入力した Tag の高さ・ロボット名（設定ファイルの値の上書き）
        self.saved_at: str | None = None
        self.note: str | None = None          # 読み込めなかった理由

    def load(self):
        if not self.path or not os.path.exists(self.path):
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            self.antenna_current = clean_antenna(d.get("antenna_current") or {})
            self.points = clean_points(d.get("points") or [])
            a = d.get("anchors")
            self.anchors = None if not a else {int(k): [float(c) for c in v] for k, v in a.items()}
            o = d.get("offsets")
            self.offsets = None if not o else {int(k): _finite(v) for k, v in o.items()}
            self.references = clean_references(d["references"]) if d.get("references") else None
            self.tags = clean_tags([dict(id=k, **v) for k, v in d["tags"].items()]) if d.get("tags") else {}
            self.saved_at = d.get("saved_at")
        except (OSError, ValueError, TypeError, AttributeError) as e:
            self.note = f"{self.path} を読めません: {e}"  # ja: 校正ページに出す文

    def save(self) -> bool:
        """書きかけのファイルを残さないよう、一時ファイル → 名前の変更"""
        if not self.path or self.readonly:
            return False
        self.saved_at = time.strftime("%Y-%m-%d %H:%M:%S")
        d = dict(version=1, saved_at=self.saved_at,
                 antenna_current={str(k): v for k, v in sorted(self.antenna_current.items())},
                 anchors=None if self.anchors is None else {str(k): v for k, v in sorted(self.anchors.items())},
                 offsets=None if self.offsets is None else {str(k): v for k, v in sorted(self.offsets.items())},
                 references=self.references, points=self.points,
                 tags={str(k): v for k, v in sorted(self.tags.items())})
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=1)
        os.replace(tmp, self.path)
        return True
