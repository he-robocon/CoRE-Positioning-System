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

import copy
import ipaddress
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


def clean_ip(v):
    """取得元 IP の予定（Tag・基準点の RPi の IP アドレス）を検査して整える。空（None・""）は None（予定なし）。
    IPv4・IPv6 のどちらも受け付ける（前後の空白は取る）。おかしければ ValueError"""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    if isinstance(v, bool) or not isinstance(v, str):
        raise ValueError("IP は 192.168.1.10 のような文字列にしてください")  # ja: 校正ページに出す文
    try:
        return str(ipaddress.ip_address(v.strip()))
    except ValueError:
        raise ValueError(f"IP「{v.strip()[:40]}」は 192.168.1.10 のような IP アドレスではありません") from None  # ja: 校正ページに出す文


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
    """Tag の設定 [{id, antenna_z, robot?, ip?}] を検査して整える → {id: {robot, antenna_z, ip?}}。
    id は 0〜255（報告の node_id は 1 バイト）で重複なし、高さは 0〜3 m（0.1mm に丸める）、ロボット名は印字できる文字で 32 文字まで。
    ip は取得元 IP の予定（事前に登録しておく。空なら予定なし）。**書いたときだけ**結果に入る（ip が None なら「予定を消す」）。
    enabled は「実際に使うか」（false なら、登録は残したまま、測位・画面・配信から外す）。書いたときだけ結果に入る。
    別の Tag と同じ IP は不可（1 台の RPi は 1 つの Tag）。おかしければ ValueError"""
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
        if "ip" in v:
            try:
                out[tid]["ip"] = clean_ip(v["ip"])
            except ValueError as e:
                raise ValueError(f"Tag {tid}: {e}") from None
        if "enabled" in v:
            if not isinstance(v["enabled"], bool):
                raise ValueError(f"Tag {tid}: 「使う」は true か false にしてください")  # ja: 校正ページに出す文
            out[tid]["enabled"] = v["enabled"]
    used = {}
    for tid, t in out.items():
        if t.get("ip"):
            if t["ip"] in used:
                raise ValueError(f"Tag {used[t['ip']]} と Tag {tid} が同じ IP（{t['ip']}）です。1 台の RPi は 1 つの Tag です")  # ja: 校正ページに出す文
            used[t["ip"]] = tid
    return out


def clean_references(values, max_refs=8) -> list[dict]:
    """基準点の一覧 [{id, pos: [x, y, z], ip?}] を検査して整える（id は 1〜255 で重複なし、1〜max_refs 個）。
    ip は取得元 IP の予定（書いたときだけ結果に入る。Tag と同じ検査。基準点どうしで同じ IP は不可）"""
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
        r = dict(id=rid, pos=p)
        if "ip" in v:
            try:
                r["ip"] = clean_ip(v["ip"])
            except ValueError as e:
                raise ValueError(f"基準点 {rid}: {e}") from None  # ja: 校正ページに出す文
        out.append(r)
    ips = [r["ip"] for r in out if r.get("ip")]
    if len(ips) != len(set(ips)):
        raise ValueError("基準点どうしで同じ IP が使われています")  # ja: 校正ページに出す文
    return out


# ---------------------------------------------------------------------------
# 設定ページ（Anchor の組・測位の設定・フィールドの大きさ。docs/SETUP_API.md）
ANCHOR_MIN = 3             # TDoA で 2 次元の位置を出すのに要る最少の台数
ANCHOR_MAX = 12            # Anchor パケットの anchor_id は 0〜11（docs/ARCHITECTURE.md）
ANCHOR_ID_MAX = ANCHOR_MAX - 1
ANCHOR_MIN_GAP_M = 0.05    # どの 2 台もこれ以上離す（同じ場所には置けない）
ANCHOR_Z_MAX = 10.0        # Anchor の高さ z [m]
FIELD_MIN_M, FIELD_MAX_M = 0.1, 100.0

SOLVER_GROUPS = [
    dict(id="output", label="出力"),  # ja: 設定ページに出す文
    dict(id="noise", label="雑音・外れ値"),  # ja: 設定ページに出す文
    dict(id="motion", label="ロボットの動き"),  # ja: 設定ページに出す文
    dict(id="correction", label="補正"),  # ja: 設定ページに出す文
]


def _spec(key, group, label, unit, kind, default, lo, hi, step, help_):
    return dict(key=key, group=group, label=label, unit=unit, kind=kind, default=default, min=lo, max=hi, step=step, help=help_)


# 画面に出す測位の設定。範囲・型はここで決める（画面は渡された値で入力欄を作る）。default は設定ファイルに無いときの値
SOLVER_SPECS = [
    _spec("output_hz", "output", "位置の出力の周期", "Hz", "int", 20, 1, 50, 1, "1 秒に何回位置を出すか。測定（20Hz）より多くしても、増えるのは補間だけ"),  # ja: 設定ページに出す文
    _spec("output_lag_s", "output", "出力の遅れ（なめらかさ）", "s", "float", 0.3, 0.0, 1.0, 0.05, "大きいほどなめらかだが、位置が出るのが遅れる。0 でなめらか化なし"),  # ja: 設定ページに出す文
    _spec("meas_sigma_m", "noise", "TDoA 1 本の雑音", "m", "float", 0.08, 0.01, 0.5, 0.01, "測定のばらつきの見積もり。小さいと測定を信じすぎ、大きいと位置が鈍くなる"),  # ja: 設定ページに出す文
    _spec("nlos_sigma_scale", "noise", "NLOS の疑いの雑音の倍率", "倍", "float", 4.0, 1.0, 20.0, 0.5, "遮られた疑いのある測定の雑音を何倍に見積もるか"),  # ja: 設定ページに出す文
    _spec("nlos_db_threshold", "noise", "NLOS と見なす電力差", "dB", "float", 6.0, 1.0, 20.0, 0.5, "全体の受信電力と最初の到来波の電力の差がこれ以上なら、遮られた疑い"),  # ja: 設定ページに出す文
    _spec("gate_chi2", "noise", "外れ値のゲート", "", "float", 9.0, 3.0, 30.0, 0.5, "予想から大きく外れた測定を捨てる基準（χ²）。小さいほど厳しい"),  # ja: 設定ページに出す文
    _spec("accel_sigma", "motion", "ロボットの加速度の想定", "m/s²", "float", 6.0, 0.5, 20.0, 0.5, "大きいと速い動きに追いつくが、止まっているときの揺れが増える"),  # ja: 設定ページに出す文
    _spec("max_speed_mps", "motion", "ロボットの移動速度の上限", "m/s", "float", 0.0, 0.0, 20.0, 0.5, "推定する速さの上限。これをこえる速さは、向きを保ったままこの速さにする。0 は上限なし。加速度の想定は速度の変わりやすさで、これは速さそのものの上限"),  # ja: 設定ページに出す文
    _spec("bound_margin_m", "motion", "Anchor の外に許す幅", "m", "float", 1.0, 0.0, 5.0, 0.1, "位置として受け入れる範囲は、Anchor を囲む四角形にこの幅を足したもの"),  # ja: 設定ページに出す文
    _spec("link_correction", "correction", "Anchor 間リンクの補正", "", "bool", True, None, None, None, "Anchor 同士の DS-TWR 距離で、リンクの偏りを TDoA から引く。変えると基準点の学習値は使えなくなる"),  # ja: 設定ページに出す文
    _spec("reference_correction", "correction", "基準点補正", "", "bool", True, None, None, None, "基準点で学習したペアごとのバイアスを引く。比べるときは校正ページの切り替えで一時的に変えられる"),  # ja: 設定ページに出す文
]
SOLVER_SPEC_BY_KEY = {s["key"]: s for s in SOLVER_SPECS}


def _num(v, what="値"):  # ja: 校正ページに出す文
    """数値（bool は数値として扱わない）。そうでなければ ValueError"""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"{what}は数値にしてください")  # ja: 校正ページに出す文
    v = float(v)
    if not math.isfinite(v):
        raise ValueError(f"{what}が数値ではありません")  # ja: 校正ページに出す文
    return v


def clean_anchor_set(values) -> list[dict]:
    """Anchor の組 [{id, pos: [x, y, z]}] を検査して整える（id の順）。
    ANCHOR_MIN〜ANCHOR_MAX 台、id は 0〜ANCHOR_ID_MAX の整数で重複なし、座標は有限の数、z は 0〜ANCHOR_Z_MAX m、
    どの 2 台も ANCHOR_MIN_GAP_M 以上離す。おかしければ ValueError"""
    if not isinstance(values, list) or not values:
        raise ValueError("Anchor は {id, pos: [x, y, z]} の配列にしてください")  # ja: 校正ページに出すエラー文
    if not ANCHOR_MIN <= len(values) <= ANCHOR_MAX:
        raise ValueError(f"Anchor は {ANCHOR_MIN}〜{ANCHOR_MAX} 台にしてください（{len(values)} 台が指定されました）")  # ja: 校正ページに出すエラー文
    out, seen = [], set()
    for v in values:
        if not isinstance(v, dict):
            raise ValueError("Anchor は {id, pos: [x, y, z]} の形にしてください")  # ja: 校正ページに出すエラー文
        aid = _num(v.get("id"), "Anchor の id ")  # ja: 校正ページに出す文
        if not aid.is_integer() or not 0 <= aid <= ANCHOR_ID_MAX:
            raise ValueError(f"Anchor の id は 0〜{ANCHOR_ID_MAX} の整数にしてください")  # ja: 校正ページに出すエラー文
        aid = int(aid)
        if aid in seen:
            raise ValueError(f"Anchor の id {aid} が重複しています")  # ja: 校正ページに出すエラー文
        seen.add(aid)
        pos = v.get("pos")
        if not isinstance(pos, (list, tuple)) or len(pos) != 3:
            raise ValueError(f"A{aid} の座標は [x, y, z] の形にしてください")  # ja: 校正ページに出すエラー文
        p = [round(_num(c, f"A{aid} の座標"), 4) for c in pos]  # ja: 校正ページに出す文
        if any(abs(c) > 1000 for c in p):
            raise ValueError(f"A{aid} の座標が範囲外です")  # ja: 校正ページに出すエラー文
        if not 0 <= p[2] <= ANCHOR_Z_MAX:
            raise ValueError(f"A{aid} の高さ z は 0〜{ANCHOR_Z_MAX:g} m にしてください")  # ja: 校正ページに出すエラー文
        out.append(dict(id=aid, pos=p))
    out.sort(key=lambda a: a["id"])
    for k, a in enumerate(out):
        for b in out[k + 1:]:
            d = math.dist(a["pos"], b["pos"])
            if d < ANCHOR_MIN_GAP_M:
                raise ValueError(f"A{a['id']} と A{b['id']} が近すぎます（{d * 100:.1f} cm）。同じ場所には置けません")  # ja: 校正ページに出すエラー文
    return out


def clean_solver(values, strict=True) -> dict:
    """測位の設定 {key: 値} を検査して、型を整えて返す（int・float・bool）。
    strict なら、知らないキー・型違い・範囲外は ValueError。strict でなければ（保存ファイルの読み込み）、そのキーを捨てる"""
    if not isinstance(values, dict):
        raise ValueError("values は {設定名: 値} の形にしてください")  # ja: 校正ページに出すエラー文
    out = {}
    for key, v in values.items():
        sp = SOLVER_SPEC_BY_KEY.get(key)
        try:
            if sp is None:
                raise ValueError(f"知らない設定です: {key}")  # ja: 校正ページに出すエラー文
            if sp["kind"] == "bool":
                if not isinstance(v, bool):
                    raise ValueError(f"{sp['label']}は true / false にしてください")  # ja: 校正ページに出すエラー文
                out[key] = v
                continue
            x = _num(v, f"{sp['label']}")
            if sp["kind"] == "int":
                if not x.is_integer():
                    raise ValueError(f"{sp['label']}は整数にしてください")  # ja: 校正ページに出すエラー文
                x = int(x)
            if not sp["min"] <= x <= sp["max"]:
                raise ValueError(f"{sp['label']}は {sp['min']:g}〜{sp['max']:g} にしてください（{x:g}）")  # ja: 校正ページに出すエラー文
            out[key] = x
        except ValueError:
            if strict:
                raise
    return out


def clean_field(values) -> list[float]:
    """フィールドの図の大きさ [w, h]（m）。FIELD_MIN_M〜FIELD_MAX_M でなければ ValueError"""
    if not isinstance(values, (list, tuple)) or len(values) != 2:
        raise ValueError("フィールドの大きさは [幅, 高さ] の形にしてください")  # ja: 校正ページに出すエラー文
    w, h = (_num(v, "フィールドの大きさ") for v in values)  # ja: 校正ページに出す文
    if not (FIELD_MIN_M <= w <= FIELD_MAX_M and FIELD_MIN_M <= h <= FIELD_MAX_M):
        raise ValueError(f"フィールドの大きさは {FIELD_MIN_M:g}〜{FIELD_MAX_M:g} m にしてください")  # ja: 校正ページに出すエラー文
    return [round(w, 3), round(h, 3)]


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
      anchor_set       Anchor の id の並び（設定ページで台数・ID を変えたとき。null なら設定ファイルの組。座標は anchors に入る）
      solver           測位の設定の上書き {キー: 値}（設定ファイルの値と同じものは入れない）
      field            フィールドの図の大きさ [w, h]（null なら設定ファイルの形の大きさ）
    path が空か readonly なら、メモリの上だけで保存しない（再生のとき）"""

    def __init__(self, path: str | None = None, readonly: bool = False):
        self.path = path or None
        self.readonly = readonly
        self.antenna_current: dict[int, int] = {}
        self.anchors: dict[int, list] | None = None
        self.offsets: dict[int, float] | None = None      # 自己校正で求めた Anchor ごとの距離のオフセット [m]（null なら使わない）
        self.points: list[dict] = []
        self.references: list[dict] | None = None      # 校正ページで決めた基準点（設定ファイルの値の上書き）
        self.ip_filter = False                         # true なら、予定の IP から来た Tag の報告だけを使う（IP の予定がない Tag は追跡しない）
        self.tags: dict[int, dict] = {}                # 校正ページで入力した Tag の高さ・ロボット名（設定ファイルの値の上書き）
        self.anchor_set: list[int] | None = None       # 設定ページで決めた Anchor の組（id の並び。null なら設定ファイルの組）
        self.solver: dict = {}                         # 設定ページで変えた測位の設定（設定ファイルの値の上書き）
        self.field: list[float] | None = None          # 設定ページで決めた図の大きさ
        self.saved_at: str | None = None
        self.note: str | None = None          # 読み込めなかった理由

    def load(self):
        if not self.path or not os.path.exists(self.path):
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            self.load_dict(d, strict=False)
        except (OSError, ValueError, TypeError, AttributeError) as e:
            self.note = f"{self.path} を読めません: {e}"  # ja: 校正ページに出す文

    def load_dict(self, d: dict, strict: bool = False):
        """保存内容（to_dict の形）を取り込む。strict でなければ、測位の設定・フィールドの大きさの知らない・おかしな項目は捨てる
        （保存ファイルの読み込み。ほかの設定は残す）。strict なら ValueError（ファイルの取り込み）。途中で失敗したら、何も取り込まない"""
        if not isinstance(d, dict):
            raise ValueError("設定は JSON のオブジェクトにしてください")  # ja: 校正ページに出す文
        antenna_current = clean_antenna(d.get("antenna_current") or {})
        points = clean_points(d.get("points") or [])
        a = d.get("anchors")
        anchors = None if not a else {int(k): [float(c) for c in v] for k, v in a.items()}
        o = d.get("offsets")
        offsets = None if not o else {int(k): _finite(v) for k, v in o.items()}
        references = clean_references(d["references"]) if d.get("references") else None
        tags = clean_tags([dict(id=k, **v) for k, v in d["tags"].items()]) if d.get("tags") else {}
        ids = d.get("anchor_set")
        anchor_set = None if not ids else [int(k) for k in ids]
        solver = clean_solver(d.get("solver") or {}, strict=strict)      # 知らない・おかしな項目は捨てる（ほかの設定は残す）
        try:
            field = clean_field(d["field"]) if d.get("field") else None
        except ValueError:
            if strict:
                raise
            field = None
        self.antenna_current, self.points, self.anchors, self.offsets = antenna_current, points, anchors, offsets
        self.references, self.tags, self.anchor_set, self.solver, self.field = references, tags, anchor_set, solver, field
        self.ip_filter = d.get("ip_filter") is True
        self.saved_at = d.get("saved_at")

    def to_dict(self) -> dict:
        """保存する内容（calibration.json の中身）。あとで内部の値が変わっても影響しないよう、コピーを返す"""
        return copy.deepcopy(dict(version=1, saved_at=self.saved_at,
                    antenna_current={str(k): v for k, v in sorted(self.antenna_current.items())},
                    anchors=None if self.anchors is None else {str(k): v for k, v in sorted(self.anchors.items())},
                    offsets=None if self.offsets is None else {str(k): v for k, v in sorted(self.offsets.items())},
                    references=self.references, points=self.points, ip_filter=self.ip_filter,
                    tags={str(k): v for k, v in sorted(self.tags.items())},
                    anchor_set=self.anchor_set, solver=self.solver, field=self.field))

    def save(self) -> bool:
        """書きかけのファイルを残さないよう、一時ファイル → 名前の変更"""
        if not self.path or self.readonly:
            return False
        self.saved_at = time.strftime("%Y-%m-%d %H:%M:%S")
        write_json_atomic(self.path, self.to_dict())
        return True


def write_json_atomic(path: str, obj) -> None:
    """書きかけのファイルを残さないよう、一時ファイル → 名前の変更"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)


# ---- 設定の保存・読み出し（設定ページの「保存と読み出し」）----
SETTINGS_FORMAT = "core-uwb-settings"     # 書き出したファイルの印（別のファイルを間違えて読み込まないように）
SETTINGS_KEYS = ("antenna_current", "anchors", "offsets", "references", "points", "ip_filter", "tags", "anchor_set", "solver", "field")
PRESET_NAME_MAX = 40


def make_settings_file(store: "CalibStore", league: str, name: str | None = None) -> dict:
    """設定ページで決めた設定（リーグ 1 つぶん）を、1 つのファイルにまとめる。書き出し・名前つき保存で同じ形"""
    return dict(format=SETTINGS_FORMAT, version=1, league=league, name=name,
                exported_at=time.strftime("%Y-%m-%d %H:%M:%S"), settings=store.to_dict())


def parse_settings_file(obj, league: str | None = None) -> dict:
    """読み込むファイルの中身から、設定（CalibStore.load_dict に渡す形）を取り出す。
    書き出したファイルのほか、calibration.json そのものも読める。リーグが違えば ValueError（Anchor・基準点の座標はリーグごとに違うので）"""
    if not isinstance(obj, dict):
        raise ValueError("設定ファイルの形が違います（JSON のオブジェクトではありません）")  # ja: 校正ページに出すエラー文
    if obj.get("format") == SETTINGS_FORMAT:
        settings, file_league = obj.get("settings"), obj.get("league")
        if not isinstance(settings, dict):
            raise ValueError("設定ファイルに settings がありません")  # ja: 校正ページに出すエラー文
    elif any(k in obj for k in SETTINGS_KEYS):      # calibration.json そのもの
        settings, file_league = obj, None
    else:
        raise ValueError("UWB の設定ファイルではありません（このページから書き出したファイルを選んでください）")  # ja: 校正ページに出すエラー文
    if league and file_league and file_league != league:
        raise ValueError(f"このファイルは別のリーグ（{file_league}）の設定です。いまは {league} です。"  # ja: 校正ページに出すエラー文
                         "リーグを切り替えてから読み込んでください")
    return settings


def settings_summary(settings: dict) -> dict:
    """設定の中身を一言で（保存の一覧に出す）。anchors と references は、設定ファイルのままなら None"""
    return dict(anchors=len(settings.get("anchor_set") or []) or None, references=len(settings.get("references") or []) or None,
                tags=len(settings.get("tags") or {}), solver=len(settings.get("solver") or {}),
                field=bool(settings.get("field")), points=len(settings.get("points") or []))


def clean_preset_name(name) -> str:
    """保存の名前。ファイル名になるので、/ や . で始まるものなどは断る"""
    if not isinstance(name, str):
        raise ValueError("名前を入れてください")  # ja: 校正ページに出すエラー文
    s = " ".join(name.split())
    if not s:
        raise ValueError("名前を入れてください")  # ja: 校正ページに出すエラー文
    if len(s) > PRESET_NAME_MAX:
        raise ValueError(f"名前は {PRESET_NAME_MAX} 文字までにしてください")  # ja: 校正ページに出すエラー文
    if s.startswith(".") or any((not c.isprintable()) or c in '/\\:*?"<>|' for c in s):
        raise ValueError('名前に使えない文字があります（/ \\ : * ? " < > | と、先頭の . は使えません）')  # ja: 校正ページに出すエラー文
    return s


def preset_path(preset_dir: str, name: str) -> str:
    return os.path.join(preset_dir, clean_preset_name(name) + ".json")


def list_presets(preset_dir: str | None) -> list[dict]:
    """名前つきの保存の一覧（新しい順）。読めないファイルは飛ばす"""
    out = []
    if not preset_dir or not os.path.isdir(preset_dir):
        return out
    for fn in os.listdir(preset_dir):
        if not fn.endswith(".json"):
            continue
        p = os.path.join(preset_dir, fn)
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
            settings = parse_settings_file(d)
            out.append(dict(name=fn[:-5], saved_at=d.get("exported_at") or time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(os.path.getmtime(p))),
                            summary=settings_summary(settings), _t=os.path.getmtime(p)))
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    out.sort(key=lambda x: -x["_t"])
    for x in out:
        del x["_t"]
    return out
