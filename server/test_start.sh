#!/bin/bash
# start-server.sh の試験（実機不要）。別のポート＋ログ再生で動かすので、すでに動いているサーバには触れない
# 使い方: server/test_start.sh <再生するログ（例: ../simulator/out/raw.log）>
set -u
LOG=${1:-$(dirname "$0")/../simulator/out/raw.log}
[ -f "$LOG" ] || { echo "ログ $LOG がありません（先に simulator/run_sim.py）" >&2; exit 2; }
LOG=$(realpath "$LOG")        # このあと cd するので絶対パスにする
cd "$(dirname "$0")"

export UWB_START_NO_BROWSER=1
H=18080 U=14710          # 試験用のポート
tmp=$(mktemp -d)
pids=()
cleanup() { for p in "${pids[@]}"; do kill "$p" 2>/dev/null; done; rm -rf "$tmp"; }
trap cleanup EXIT
fail() { echo "NG: $*" >&2; exit 1; }
wait_up() { for _ in $(seq 1 50); do curl -fs -m 1 "http://localhost:$1/api/state" >/dev/null && return 0; sleep 0.2; done; return 1; }

# 1. 設定ファイルがなければ、起動せずに止まる
./start-server.sh -c /nonexistent.yaml >"$tmp/o" 2>&1 && fail "存在しない設定で成功した"
grep -q "Config file not found" "$tmp/o" || fail "設定がない理由が出ない"

# 2. ログがなければ止まる
./start-server.sh -r /nonexistent.log >"$tmp/o" 2>&1 && fail "存在しないログで成功した"

# 3. 再生で起動できる（相対パスの設定・ログでも。cd しても壊れない）
./start-server.sh -n -p $H -u $U -r "$LOG" -c ../simulator/config/server.yaml -- --log-dir "" >"$tmp/srv.txt" 2>&1 &
pids+=($!)
wait_up $H || { cat "$tmp/srv.txt"; fail "サーバが起動しない"; }
curl -fs "http://localhost:$H/api/state" | python3 -c "import sys,json; assert json.load(sys.stdin)['mode']" \
    || fail "状態が JSON で返らない"
grep -q "http://localhost:$H/" "$tmp/srv.txt" || fail "ダッシュボードの場所が出ない"

# 4. すでに動いているときは、起動せず場所を教えて 0 で終わる（二重起動しない）
./start-server.sh -n -p $H -u $U -r "$LOG" >"$tmp/o" 2>&1 || fail "二重起動の検出が失敗した"
grep -q "already running" "$tmp/o" || fail "二重起動の案内が出ない"
[ "$(pgrep -fc "live_server.py.*--http-port $H")" = 1 ] || fail "サーバが2つ動いている"

# 5. 別のものが使っているポートでは、理由を言って止まる
python3 -m http.server 18081 --bind 127.0.0.1 >/dev/null 2>&1 &
pids+=($!)
sleep 0.5
./start-server.sh -n -p 18081 -u 14711 -r "$LOG" >"$tmp/o" 2>&1 && fail "使用中のポートで成功した"
grep -q "used by something else" "$tmp/o" || fail "使用中の案内が出ない"

echo "test_start: OK"
