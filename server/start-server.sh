#!/bin/bash
# PC で測位サーバ（live_server.py）を起動する。依存・ポート・アドレスを確かめて、
# 準備ができたらブラウザでダッシュボードを開く。止めるときは Ctrl+C（または端末を閉じる）。
#
# 使い方:
#   ./start-server.sh                       # 既定の設定（simulator/config/server.yaml）でライブ受信
#   ./start-server.sh -c ../fieldtest/desk_server.yaml   # 設定を指定（机の上の試験など）
#   ./start-server.sh -r ../simulator/out/raw.log        # 保存したログを再生（実機なしで画面を見る）
#   ./start-server.sh -n                    # ブラウザを開かない
#   ./start-server.sh -p 8081 -u 47101      # HTTP・UDP のポートを変える（既定 8080・47100）
#   ./start-server.sh -- --speed 2 --loop   # -- のあとは live_server.py にそのまま渡す
#
# すでに同じポートでサーバが動いているときは、起動せずに場所を教えてブラウザを開くだけにする。

set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
# 使い方の表示（英語。冒頭のコメントは日本語の説明）
usage() {
    cat <<'USAGE'
Usage: start-server.sh [options] [-- args passed to live_server.py]
  -c FILE   config file (default: simulator/config/server.yaml)
  -r LOG    replay a saved log instead of listening (view the dashboard without hardware)
  -n        do not open the browser
  -p PORT   HTTP port (default 8080)
  -u PORT   UDP port (default 47100)
USAGE
}
config=
replay=
http_port=8080
udp_port=47100
open_browser=1
while getopts "c:r:p:u:nh" opt; do
    case $opt in
        c) config=$OPTARG ;;
        r) replay=$OPTARG ;;
        p) http_port=$OPTARG ;;
        u) udp_port=$OPTARG ;;
        n) open_browser=0 ;;
        *) usage; exit 2 ;;
    esac
done
shift $((OPTIND - 1))
[ "${1:-}" = "--" ] && shift

die() { echo "ERROR: $*" >&2; exit 1; }
# 試験用: UWB_START_NO_BROWSER=1 でもブラウザを開かない
[ -z "${UWB_START_NO_BROWSER:-}" ] || open_browser=0

# 1. Python と依存（numpy・PyYAML）
command -v python3 >/dev/null || die "python3 not found -> sudo apt install python3"
python3 -c "import numpy, yaml" 2>/dev/null \
    || die "numpy / PyYAML are not installed -> run: pip install numpy pyyaml"

# 2. 設定・ログ（ファイルの有無）
args=(--http-port "$http_port" --udp-port "$udp_port")
if [ -n "$config" ]; then
    [ -f "$config" ] || die "Config file not found: $config"
    args+=(--config "$(realpath "$config")")   # 後で cd するので絶対パスにする
fi
if [ -n "$replay" ]; then
    [ -f "$replay" ] || die "Replay log not found: $replay -> make one with simulator/run_sim.py, or use a file in server/logs/"
    args+=(--replay "$(realpath "$replay")")
fi

# 3. すでに動いているか（同じ HTTP ポートでダッシュボードが答えるか）
url="http://localhost:$http_port/"
if curl -fs -m 2 "http://localhost:$http_port/api/state" >/dev/null 2>&1; then
    echo "Server is already running: $url"
    ps -eo pid,etime,args | grep '[l]ive_server.py' | sed 's/^/  /' || true
    echo "To stop it, press Ctrl+C in the terminal that started it."
    [ "$open_browser" = 1 ] && { xdg-open "$url" >/dev/null 2>&1 || true; }
    exit 0
fi
# 別のものが使っているポートでは起動できない（理由を先に伝える）
if [ -z "$replay" ] && ss -lun 2>/dev/null | awk '{print $5}' | grep -q ":$udp_port\$"; then
    die "UDP port $udp_port is used by something else -> change it with -u, or stop the other program"
fi
if ss -ltn 2>/dev/null | awk '{print $4}' | grep -q ":$http_port\$"; then
    die "TCP port $http_port is used by something else -> change it with -p, or stop the other program"
fi

# 4. RPi に設定するアドレスを案内する（docker・tailscale などは除く。IPv4 のみ）
echo "== Positioning server"
echo "Dashboard: $url      Calibration page: ${url}calibration"
if [ -z "$replay" ]; then
    echo "Set server_host in /etc/uwb-tagd.conf on the RPi to one of these addresses of this PC (port = $udp_port):"
    ip -4 -o addr show scope global 2>/dev/null \
        | awk '{split($4, a, "/"); print "  " a[1] "   (" $2 ")"}' \
        | grep -v -E '\((docker|br-|veth|tailscale)' || true
fi
echo "Stop: Ctrl+C"
echo

# 5. サーバが答えるようになったらブラウザを開く（失敗しても気にしない）
if [ "$open_browser" = 1 ]; then
    (
        for _ in $(seq 1 50); do
            if curl -fs -m 1 "http://localhost:$http_port/api/state" >/dev/null 2>&1; then
                xdg-open "$url" >/dev/null 2>&1 || true
                exit 0
            fi
            sleep 0.2
        done
    ) &
fi

cd "$HERE"
exec python3 live_server.py "${args[@]}" "$@"
