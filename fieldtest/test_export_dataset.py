#!/usr/bin/env python3
"""export_dataset.py のテスト（シミュレータのログで、表の形・疑似の真値の残差・棄却と NLOS の関係を確かめる）
  python3 test_export_dataset.py ../simulator/out/raw.log
"""
import json
import os
import subprocess
import sys
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
log = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "simulator", "out", "raw.log")
fails = 0


def check(c, msg):
    global fails
    print(("  ok   " if c else "  FAIL ") + msg)
    fails += 0 if c else 1


out = os.path.join(tempfile.mkdtemp(), "d.npz")
r = subprocess.run([sys.executable, os.path.join(HERE, "export_dataset.py"), log, "--out", out, "--csv"],
                   capture_output=True, text=True)
check(r.returncode == 0, f"終了コード 0（{r.returncode}） {r.stderr[-200:]}")
d = np.load(out)
meta = json.loads(str(d["meta"]))
m, rx = d["meas"], d["rx"]
check(m.shape[1] == len(meta["meas_cols"]) and rx.shape[1] == len(meta["rx_cols"]), "列の数が meta と合う")
check(len(m) > 10000 and len(rx) > 10000, f"行がある（meas {len(m)}, rx {len(rx)}）")
check(set(np.unique(m[:, 9])) <= {0.0, 1.0, 2.0} and (m[:, 9] == 0).sum() > (m[:, 9] == 1).sum(), "結果は 採用 > 棄却")
ok = np.isfinite(m[:, 16])
check(ok.mean() > 0.9, f"疑似の真値のラベルが 9 割以上についている（{ok.mean():.2f}）")
check(np.nanmedian(abs(m[ok, 16])) < 0.10, f"補正後の残差の中央値 < 10 cm（{np.nanmedian(abs(m[ok, 16])) * 100:.1f} cm）")
rej = m[:, 9] == 1
check((m[rej, 7] > 6).mean() > 2 * (m[:, 7] > 6).mean(), "棄却された測定は NLOS の疑いが多い（学習の入力に意味がある）")
check(os.path.exists(out.replace(".npz", ".meas.csv")) and os.path.exists(out.replace(".npz", ".rx.csv")), "CSV も書ける")
print("FAIL" if fails else "ALL OK", fails)
sys.exit(1 if fails else 0)
