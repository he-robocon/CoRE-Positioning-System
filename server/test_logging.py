#!/usr/bin/env python3
"""ログ（生ログ・イベント・session.json）が確実に残ることのテスト（本番向け）
  python3 test_logging.py ../simulator/out/raw.log
確かめること: 測位の計算が例外でも・IP フィルタで弾いても生ログに残る／flush すれば別のファイルハンドルから読める／
受信ループは 1 件の失敗で止まらない／events・session.json が書かれる
"""
import os
import socket
import sys
import tempfile
import threading
import time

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
log = L.P.read_log(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "simulator", "out", "raw.log"))[:200]
tmp = tempfile.mkdtemp()

print("[flush すれば、閉じなくても別のハンドルから読める]")
live = L.Live(cfg, tmp, "TEST")
for t, b in log[:100]:
    live.feed(b, server_t=t)
live.flush_logs(sync=True)
n = len(L.P.read_log(os.path.join(tmp, live.log_name)))
check(n == 100, f"100 件が読める（{n}）")

print("[測位の計算が例外でも生ログに残る]")
orig = live.srv.feed
live.srv.feed = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
t, b = log[100]
try:
    live.feed(b, server_t=t)
    check(False, "例外が出るはず")
except RuntimeError:
    check(True, "例外は呼び出し側に出る")
live.srv.feed = orig
live.flush_logs()
check(len(L.P.read_log(os.path.join(tmp, live.log_name))) == 101, "例外のときの報告も生ログにある")

print("[IP フィルタで弾いた報告も生ログに残る]")
before = len(L.P.read_log(os.path.join(tmp, live.log_name)))
live.ip_filter = True
live._expected_ip = lambda key: "203.0.113.9"
for t, b in log[101:130]:
    live.feed(b, server_t=t, addr=("198.51.100.1", 5000))
live.flush_logs()
after = len(L.P.read_log(os.path.join(tmp, live.log_name)))
check(live.ip_rejected > 0 and after - before == 29, f"弾いた報告も記録（弾いた {live.ip_rejected}、増えた {after - before}）")
live.ip_filter = False

print("[イベントと session.json]")
live.note("test event")
live.write_session()
ev = open(os.path.join(tmp, live.log_name + ".events.jsonl"), encoding="utf-8").read()
check("test event" in ev, "events.jsonl にイベントが残る")
check(os.path.exists(os.path.join(tmp, live.log_name + ".session.json")), "session.json がある")

print("[受信ループは 1 件の失敗で止まらない]")
live2 = L.Live(cfg, tmp, "TEST")
calls = {"n": 0}
orig2 = live2.srv.feed


def flaky(t, data):
    calls["n"] += 1
    if calls["n"] == 1:
        raise RuntimeError("boom")
    return orig2(t, data)


live2.srv.feed = flaky
probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
probe.bind(("127.0.0.1", 0))
port = probe.getsockname()[1]
probe.close()
threading.Thread(target=L.udp_loop, args=(live2, "127.0.0.1", port), daemon=True).start()
time.sleep(0.3)
tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
for t, b in log[:20]:
    tx.sendto(b, ("127.0.0.1", port))
    time.sleep(0.005)
time.sleep(0.5)
live2.flush_logs()
check(live2.feed_errors == 1, f"失敗は数えて続ける（{live2.feed_errors}）")
check(calls["n"] >= 15, f"失敗のあとも処理が続く（{calls['n']} 件）")
check(len(L.P.read_log(os.path.join(tmp, live2.log_name))) >= 15, "生ログに受信が残る")

print("FAIL" if fails else "ALL OK", fails)
sys.exit(1 if fails else 0)
