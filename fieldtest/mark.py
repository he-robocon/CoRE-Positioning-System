#!/usr/bin/env python3
"""測位サーバにマーカー（試験の区切り）を入れる。ダッシュボードの MARK ボタンと同じ。

  python3 mark.py REF                 # 基準点に置いた
  python3 mark.py P1 --host 192.168.1.10
  python3 mark.py MOVE                # 移動中（評価しない区間）
"""
import argparse
import json
import sys
import urllib.request


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("label")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8080)
    a = ap.parse_args(argv)
    req = urllib.request.Request(f"http://{a.host}:{a.port}/api/marker", data=json.dumps({"label": a.label}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=3) as r:
        res = json.loads(r.read())
    print(f"MARK {res['label']} at T+{res['t']:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
