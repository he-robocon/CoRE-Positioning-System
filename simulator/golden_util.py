"""回帰テスト用: Server の出力を、比べられる小さな要約にする（simulator/test_layers.py と golden/ で使う）"""
from __future__ import annotations

import copy

import numpy as np

CASES = {
    # 名前: (ログの先頭から何秒使うか、solver / 設定の上書き)
    "default": (15.0, {}),
    "no_link_correction": (15.0, {"solver": {"link_correction": False}}),
    "range_offsets": (15.0, {"range_offsets": {1: 0.05, 2: -0.03, 3: 0.02}}),
    "no_ref_correction": (15.0, {"solver": {"reference_correction": False}}),
}


def make_cfg(base: dict, over: dict) -> dict:
    cfg = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict):
            cfg[k].update(v)
        else:
            cfg[k] = v
    return cfg


def summarize(srv) -> dict:
    """出力（位置）・カウンタ・学習した値・Anchor の状態を要約する。数値は 9 桁に丸める"""
    r9 = lambda v: round(float(v), 9)
    outs = {}
    for tid, o in sorted(srv.outputs.items()):
        a = np.array([[p[0], p[1], p[2]] for p in o], float)
        outs[str(tid)] = dict(n=len(o), sum_x=r9(a[:, 1].sum()), sum_y=r9(a[:, 2].sum()), sum_t=r9(a[:, 0].sum()),
                              head=[[r9(v) for v in p[:3]] for p in o[:3]], tail=[[r9(v) for v in p[:3]] for p in o[-3:]])
    return dict(
        outputs=outs,
        counters={k: int(v) for k, v in sorted(srv.counters.items())},
        bias={f"{i}-{j}": [r9(b[0]), int(b[1])] for (i, j), b in sorted(srv.bias.items())},
        anchors={str(a): dict(count=int(st["count"]), sync_lost=int(st["sync_lost"]), cfg_mismatch=int(st["cfg_mismatch"]),
                              flags=int(st.get("flags", 0)), n_rx=int(st.get("n_rx", 0)))
                 for a, st in sorted(srv.anchor_status.items())},
        nodes={f"{k[0]}:{k[1]}": dict(reports=ns.reports, records=ns.records, udp_lost=ns.udp_lost, nlos=ns.nlos_records,
                                      alphas=len(ns.alpha))
               for k, ns in sorted(srv.nodes.items())},
        twr={f"{i}-{j}": [r9(m), int(n)] for (i, j), (m, n) in sorted(srv.twr._median.items())},
    )
