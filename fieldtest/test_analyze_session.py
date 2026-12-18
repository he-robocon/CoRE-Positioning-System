#!/usr/bin/env python3
"""analyze_session.py のテスト（シミュレータのログで、受信・追跡の集計と設定の総当たりが動く）
  python3 test_analyze_session.py ../simulator/out/raw.log
"""
import os
import subprocess
import sys
import tempfile
import json

HERE = os.path.dirname(os.path.abspath(__file__))
log = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "simulator", "out", "raw.log")
fails = 0


def check(c, msg):
    global fails
    print(("  ok   " if c else "  FAIL ") + msg)
    fails += 0 if c else 1


out = os.path.join(tempfile.mkdtemp(), "r.json")
r = subprocess.run([sys.executable, os.path.join(HERE, "analyze_session.py"), log, "--end", "20",
                    "--set", "solver.output_lag_s=0,0.3", "--json", out], capture_output=True, text=True)
check(r.returncode == 0, f"終了コード 0（{r.returncode}） {r.stderr[-200:]}")
check("[Reception per node]" in r.stdout and "[Tracking per tag]" in r.stdout and "[Comparison]" in r.stdout, "3 つの表が出る")
res = json.load(open(out, encoding="utf-8"))
check(len(res) == 2 and res[0]["label"] != res[1]["label"], "総当たり 2 通り")
check(res[0]["summary"]["tags"] == 10 and res[0]["summary"]["min_rate"] > 18, f"10 台とも約 20Hz（{res[0]['summary']}）")
check(res[1]["summary"]["step_p95_cm"] < res[0]["summary"]["step_p95_cm"], "ラグ 0.3 s のほうが動きがなめらか")
print("FAIL" if fails else "ALL OK", fails)
sys.exit(1 if fails else 0)
