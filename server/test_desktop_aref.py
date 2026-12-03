#!/usr/bin/env python3
"""デスクトップアプリ（desktop_app.py）が、審判システムへの橋渡し（aref_bridge.py）も一緒に起動する部分の試験。
実機・審判システムなし。本物の mosquitto が入っていれば、ダッシュボードの DUMMY ボタンの偽の位置が
測位サーバ → 配信の UDP → 橋渡し → MQTT の position/red に届くところまで通しで確かめる（なければその部分だけ飛ばす）。

  1. 引数: --aref-mqtt / --aref-dummy / --aref-udp-port の検査（HOST[:PORT] が不正・--aref-mqtt なしの --aref-dummy は止める）
  2. 起動コマンド: 橋渡しをつけたときだけサーバに --pub-udp が付く。橋渡しは既定で --live-only（ダミーは送らない）、--aref-dummy で --with-dummy
  3. 通し（mosquitto）: DUMMY ボタンの位置が、--aref-dummy のときだけ position/red に届く。出撃しているロボットだけ
  4. 起動失敗は測位を止めない: ブローカーにつながらない・UDP ポートが使用中でも、サーバは立ち上がり、理由を警告で言う
  5. 終了すると、橋渡しもサーバも残らない

使い方: python3 server/test_desktop_aref.py
"""
import contextlib
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import desktop_app as D  # noqa: E402

fails = 0


def check(c, msg):
    global fails
    print(("  ok   " if c else "  NG   ") + msg)
    if not c:
        fails += 1


def wait_for(cond, timeout=5.0, step=0.05):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(step)
    return False


def free_port(kind=socket.SOCK_STREAM):
    s = socket.socket(socket.AF_INET, kind)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def parse(argv):
    """parse_args を呼ぶ。不正で止まったら SystemExit(2) と標準エラーの文を返す"""
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            return D.parse_args(argv), None
    except SystemExit as e:
        return None, (e.code, err.getvalue())


def http_json(port, path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=3) as r:
        return json.load(r)


def sub_once(mport, topic, wait=4):
    """mosquitto_sub で topic を 1 件だけ読む（retain も含む）。来なければ None"""
    r = subprocess.run(["mosquitto_sub", "-h", "127.0.0.1", "-p", str(mport), "-t", topic, "-C", "1", "-W", str(wait)],
                       capture_output=True, text=True)
    out = r.stdout.strip()
    return json.loads(out) if out else None


# ---------------------------------------------------------------------------
print("[引数]")
a, e = parse([])
check(a is not None and a.aref_mqtt is None and not a.aref_dummy and a.aref_udp_port == 47101, "何も付けなければ橋渡しなし（UDP 47101）")
a, e = parse(["--aref-mqtt", "localhost:21883"])
check(a is not None and a.aref_mqtt == "localhost:21883", "--aref-mqtt HOST:PORT")
a, e = parse(["--aref-mqtt", "192.168.3.100"])
check(a is not None and a.aref_mqtt == "192.168.3.100", "ポートなしも通る（橋渡しが 1883 にする）")
a, e = parse(["--aref-dummy"])
check(e is not None and e[0] == 2 and "--aref-mqtt" in e[1], "--aref-mqtt なしの --aref-dummy は止める（何も起きないまま黙らない）")
a, e = parse(["--aref-udp-port", "47200"])
check(e is not None and e[0] == 2, "--aref-mqtt なしの --aref-udp-port も止める")
for bad in ("host:99999", "host:", ":1883", "host:abc"):
    a, e = parse(["--aref-mqtt", bad])
    check(e is not None and e[0] == 2, f"不正な --aref-mqtt は起動前に止める（{bad!r}）")
a, e = parse(["--aref-mqtt", "h:1883", "--aref-udp-port", "0"])
check(e is not None and e[0] == 2, "UDP ポート 0 は止める")
a, e = parse(["--aref-mqtt", "h:1883", "--aref-udp-port", "70000"])
check(e is not None and e[0] == 2, "UDP ポート 70000 は止める")

# ---------------------------------------------------------------------------
print("[起動コマンド]")
a, _ = parse([])
cmd = D.server_cmd(a)
check("--pub-udp" not in cmd, "橋渡しなしなら、サーバに --pub-udp を付けない（これまでどおり）")
a, _ = parse(["--aref-mqtt", "localhost:21883", "-p", "8081", "-u", "47109"])
cmd = D.server_cmd(a)
check(cmd[cmd.index("--pub-udp") + 1] == "127.0.0.1:47101", "橋渡しありなら、サーバに --pub-udp 127.0.0.1:47101 を付ける")
check(cmd[cmd.index("--udp-port") + 1] == "47109" and cmd[cmd.index("--http-port") + 1] == "8081", "測位の UDP・HTTP のポートはそのまま")
a, _ = parse(["--aref-mqtt", "localhost:21883", "--aref-udp-port", "47555", "--", "--pub-udp", "239.255.47.101:47101"])
cmd = D.server_cmd(a)
pubs = [cmd[i + 1] for i, x in enumerate(cmd) if x == "--pub-udp"]
check(pubs == ["127.0.0.1:47555", "239.255.47.101:47101"], f"橋渡しの UDP ポートを変えられる・自分で渡した --pub-udp も残る（{pubs}）")
b = D.bridge_cmd(a)
check(b[1].endswith("aref_bridge.py") and b[b.index("--udp") + 1] == "127.0.0.1:47555" and b[b.index("--mqtt") + 1] == "localhost:21883",
      "橋渡しは、サーバの宛先と同じ UDP で待ち、指定のブローカーへ出す")
check("--live-only" in b and "--with-dummy" not in b, "既定は --live-only（ダミーを審判システムへ送らない）")
check("--dummy" not in b and ("--select" not in b), "ダミーの橋渡し単体（--dummy）や全ロボット送信（--select all）にはしない（出撃したロボットだけ）")
a, _ = parse(["--aref-mqtt", "localhost:21883", "--aref-dummy"])
b = D.bridge_cmd(a)
check("--with-dummy" in b and "--live-only" not in b, "--aref-dummy なら --with-dummy（LIVE と DUMMY ボタンの偽の位置。ログの再生は送らない）")

# ---------------------------------------------------------------------------
print("[橋渡しつきで動かす（本物の mosquitto で通し）]")
mosq = shutil.which("mosquitto") or ("/usr/sbin/mosquitto" if os.path.exists("/usr/sbin/mosquitto") else None)
have = bool(mosq) and bool(shutil.which("mosquitto_sub")) and bool(shutil.which("mosquitto_pub"))
if not have:
    print("  SKIP mosquitto が入っていない")
else:
    tmp = tempfile.mkdtemp()
    D.LOG_DIR = tmp                                     # 動いているアプリのログを上書きしない
    D.SERVER_LOG, D.BRIDGE_LOG = os.path.join(tmp, "server.log"), os.path.join(tmp, "bridge.log")
    mport, hport, uport, bport = free_port(), free_port(), free_port(socket.SOCK_DGRAM), free_port(socket.SOCK_DGRAM)
    conf = os.path.join(tmp, "m.conf")
    open(conf, "w").write(f"listener {mport} 127.0.0.1\nallow_anonymous true\npersistence false\n")
    mp = subprocess.Popen([mosq, "-c", conf], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    server = bridge = None
    try:
        check(wait_for(lambda: socket.socket().connect_ex(("127.0.0.1", mport)) == 0, 5), "mosquitto が起動した")
        base = ["-p", str(hport), "-u", str(uport), "--aref-mqtt", f"127.0.0.1:{mport}", "--aref-udp-port", str(bport)]
        args, _ = parse(base + ["--", "--log-dir", ""])
        server = D.start_server(args)
        check(D.wait_for_server(server, hport), "サーバが立ち上がった")
        check(D.server_pub_targets(hport) == [f"127.0.0.1:{bport}"], f"サーバの状態に、配信の宛先が出る（つないだだけのとき、橋渡しに届くか確かめる用）: {D.server_pub_targets(hport)}")
        # 審判システムの出撃: Red1 に TKG。Tag の名前は RED 1（既定の設定。ダミーは RED 1 などの枠の名前でも対応づく）
        # 試合の状態（gamePhase）は、Setting 以降のときだけ位置を送る（橋渡しの既定）。ここでは試合中にしておく
        pv = json.dumps({"gamePhase": "Running", "robotStatus": [{"allianceId": "Red1", "teamName": "TKG", "NodeType": "Attacker"}]})
        subprocess.run(["mosquitto_pub", "-h", "127.0.0.1", "-p", str(mport), "-t", "game/playerView", "-r", "-q", "1", "-m", pv], timeout=5)

        # --- 既定（--live-only）: DUMMY ボタンの偽の位置は、審判システムへ送らない
        bridge = D.start_bridge(args)
        check(D.wait_for_bridge(bridge), "橋渡しが立ち上がった（UDP の待ち受けまで進んだ）")
        r = http_json(hport, "/api/dummy", {"on": True})
        check(r.get("ok") and r["dummy"]["on"], "DUMMY ボタン（POST /api/dummy）が入った")
        time.sleep(2.5)
        got = sub_once(mport, "position/#", wait=3)
        check(got is None, f"--live-only の橋渡しは、DUMMY の位置を MQTT に出さない（{got}）")
        D.stop_server(bridge)
        check(bridge.poll() is not None, "橋渡しを止められた")

        # --- --aref-dummy（--with-dummy）: 出撃している Red1（TKG）の位置だけ、position/red に届く
        args2, _ = parse(base + ["--aref-dummy", "--", "--log-dir", ""])
        bridge = D.start_bridge(args2)
        check(D.wait_for_bridge(bridge), "--aref-dummy の橋渡しが立ち上がった")
        red = None
        for _ in range(5):
            red = sub_once(mport, "position/red", wait=2)
            if red:
                break
        check(red is not None and [p["id"] for p in red["positions"]] == ["Red1"],
              f"DUMMY ボタンの位置が position/red に届く。出撃している Red1 だけ（{red}）")
        check(red is not None and all(isinstance(p["x"], float) and isinstance(p["y"], float) for p in red["positions"]), "位置は x・y（m）")
        blue = sub_once(mport, "position/blue", wait=3)
        check(blue is None or blue["positions"] == [], f"出撃していない青のロボットは、position/blue に出ない（{blue}）")
        log = open(D.BRIDGE_LOG, encoding="utf-8").read()
        check("sortie: Red1=TKG" in log, "ログに、読み取った出撃が出る（どのブローカーを見ているかの手がかりになる）")
        D.stop_server(bridge)
        http_json(hport, "/api/dummy", {"on": False})
    finally:
        D.stop_server(bridge)
        D.stop_server(server)
        mp.terminate()
        mp.wait(5)

    # --- desktop_app.py をそのまま（--check）: 橋渡しも起動して、終わったら両方残らない
    print("[desktop_app.py --check（橋渡しつき）]")
    mport2 = free_port()
    open(conf, "w").write(f"listener {mport2} 127.0.0.1\nallow_anonymous true\npersistence false\n")
    mp = subprocess.Popen([mosq, "-c", conf], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_for(lambda: socket.socket().connect_ex(("127.0.0.1", mport2)) == 0, 5)
        env = {**os.environ, "UWB_DESKTOP_NO_DIALOG": "1"}
        base = [sys.executable, os.path.join(HERE, "desktop_app.py"), "--check", "-p", str(hport), "-u", str(uport)]
        r = subprocess.run(base + ["--aref-mqtt", f"127.0.0.1:{mport2}", "--aref-udp-port", str(bport), "--", "--log-dir", ""],
                           capture_output=True, text=True, env=env, timeout=60)
        check(r.returncode == 0 and "check: OK" in r.stdout and "bridge started" in r.stdout and "bridge: running" in r.stdout,
              f"サーバと橋渡しが起動して、答える: {r.stdout.strip().splitlines()[-3:]}")
        time.sleep(0.5)
        left = subprocess.run(["pgrep", "-fc", f"(live_server|aref_bridge).py.*({hport}|127.0.0.1:{bport})"], capture_output=True, text=True).stdout.strip()
        check(left == "0", f"終わったあと、サーバも橋渡しも残らない（{left} 個）")

        # --- 橋渡しが立ち上がらなくても、測位（サーバ）は止まらない。理由は警告で言う
        r = subprocess.run(base + ["--aref-mqtt", f"127.0.0.1:{free_port()}", "--aref-udp-port", str(bport), "--", "--log-dir", ""],
                           capture_output=True, text=True, env=env, timeout=60)
        check(r.returncode == 0 and "check: OK" in r.stdout, "ブローカーにつながらなくても、サーバは立ち上がる（橋渡しは再接続を続ける）")
        check("Cannot reach the referee system's MQTT broker" in r.stderr and "MQTT_REF_PORT" in r.stderr,
              f"つながらない理由を言う（審判システムの .env の MQTT_REF_PORT を確かめるよう案内）: {r.stderr.strip()[:200]}")
        blocker = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        blocker.bind(("127.0.0.1", bport))
        r = subprocess.run(base + ["--aref-mqtt", f"127.0.0.1:{mport2}", "--aref-udp-port", str(bport), "--", "--log-dir", ""],
                           capture_output=True, text=True, env=env, timeout=60)
        blocker.close()
        check(r.returncode == 0 and "check: OK" in r.stdout and "bridge: not running" in r.stdout,
              f"UDP ポートが使用中でも、サーバは立ち上がる（橋渡しだけ起動しない）: {r.stdout.strip().splitlines()[-2:]}")
        check("already in use" in r.stderr, f"使用中の理由を言う: {r.stderr.strip()[:200]}")

        # --- つないだだけのサーバ: 橋渡しへ送っていないサーバなら、その旨を言う
        srv = subprocess.Popen([sys.executable, os.path.join(HERE, "live_server.py"), "--http-port", str(hport), "--udp-port", str(uport), "--log-dir", ""],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            check(wait_for(lambda: D.server_answers(hport), 15), "別に起動したサーバが立ち上がった")
            check(D.server_pub_targets(hport) == [], "--pub-udp なしのサーバは、宛先が空")
            r = subprocess.run(base + ["--aref-mqtt", f"127.0.0.1:{mport2}", "--aref-udp-port", str(bport), "--", "--log-dir", ""],
                               capture_output=True, text=True, env=env, timeout=60)
            check("attaching" in r.stdout and "not sending positions to the bridge" in r.stderr and f"--pub-udp 127.0.0.1:{bport}" in r.stderr,
                  f"つないだサーバが --pub-udp なしなら、橋渡しに届かないと言う: {r.stderr.strip()[:240]}")
            check(D.server_answers(hport), "つないだだけのサーバは止めない")
        finally:
            srv.terminate()
            srv.wait(5)
    finally:
        mp.terminate()
        mp.wait(5)
        shutil.rmtree(tmp, ignore_errors=True)

print(f"\n{'OK' if not fails else 'NG'}: {fails} 件失敗")
sys.exit(1 if fails else 0)
