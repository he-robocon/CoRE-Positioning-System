"""fieldtest の共通部品（ログ・マーカー・設定の読み込み、区間分け）"""
from __future__ import annotations

import copy
import json
import os
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "simulator"))

from uwbsim import protocol as P  # noqa: E402,F401
from uwbsim.server import Server  # noqa: E402,F401

DEFAULT_CFG = os.path.join(ROOT, "simulator", "config", "server.yaml")
TICK_M = P.C * P.TICK_S            # 1tick あたりの距離 ≒ 4.69mm


def load_yaml(path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def save_yaml(path, data):
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)


def read_markers(path):
    """<log>.markers.jsonl → [(t, label)]（時刻順）"""
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                m = json.loads(line)
                out.append((float(m["t"]), str(m["label"]).upper()))
    return sorted(out, key=lambda m: m[0])


def write_markers(path, markers):
    with open(path, "w", encoding="utf-8") as f:
        for t, label in markers:
            f.write(json.dumps({"t": round(t, 3), "label": label}) + "\n")


def default_marker_path(log_path):
    return log_path + ".markers.jsonl"


def segments(markers, t_end):
    """マーカーで区切った区間 [(label, start, end)]。区間は次のマーカーまで続く。"""
    out = []
    for k, (t, label) in enumerate(markers):
        end = markers[k + 1][0] if k + 1 < len(markers) else t_end
        if end > t:
            out.append((label, t, end))
    return out


def stable_window(start, end, settle_s, tail_s):
    """置いた直後（settle_s）と次に動かす直前（tail_s）を除いた評価区間。短すぎれば None。"""
    a, b = start + settle_s, end - tail_s
    return (a, b) if b - a > 0.5 else None


def relabel_report(data: bytes, node_type: int, node_id: int) -> bytes:
    """報告のノード種別・ID を書き換える（1台の RPi を基準点としても使うため）。"""
    rep = P.Report.decode(data)
    rep.node_type, rep.node_id = node_type, node_id
    return rep.encode()


def report_node(data: bytes):
    try:
        rep = P.Report.decode(data)
    except Exception:
        return None
    return rep.node_type, rep.node_id


def with_tag(cfg, tag_id, antenna_z):
    """設定に評価用の Tag（id と アンテナ高さ）を入れる。"""
    c = copy.deepcopy(cfg)
    c["tags"] = [t for t in c.get("tags", []) if t["id"] != tag_id]
    c["tags"].append({"id": tag_id, "robot": "TEST", "antenna_z": float(antenna_z)})
    return c
