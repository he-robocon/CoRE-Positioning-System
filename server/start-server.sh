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
        *) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
    esac
done
shift $((OPTIND - 1))
[ "${1:-}" = "--" ] && shift

die() { echo "エラー: $*" >&2; exit 1; }
# 試験用: UWB_START_NO_BROWSER=1 でもブラウザを開かない
[ -z "${UWB_START_NO_BROWSER:-}" ] || open_browser=0

# 1. Python と依存（numpy・PyYAML）
command -v python3 >/dev/null || die "python3 がありません（sudo apt install python3）"
python3 -c "import numpy, yaml" 2>/dev/null \
    || die "numpy / PyYAML が入っていません。次を実行してください: pip install numpy pyyaml"

# 2. 設定・ログ（ファイルの有無）
args=(--http-port "$http_port" --udp-port "$udp_port")
if [ -n "$config" ]; then
    [ -f "$config" ] || die "設定ファイル $config がありません"
    args+=(--config "$(realpath "$config")")   # 後で cd するので絶対パスにする
fi
if [ -n "$replay" ]; then
    [ -f "$replay" ] || die "ログ $replay がありません（先に simulator/run_sim.py で作るか、server/logs/ のものを指定）"
    args+=(--replay "$(realpath "$replay")")
fi

# 3. すでに動いているか（同じ HTTP ポートでダッシュボードが答えるか）
url="http://localhost:$http_port/"
if curl -fs -m 2 "http://localhost:$http_port/api/state" >/dev/null 2>&1; then
    echo "すでにサーバが動いています: $url"
    ps -eo pid,etime,args | grep '[l]ive_server.py' | sed 's/^/  /' || true
    echo "止めるには、そのサーバを起動した端末で Ctrl+C。"
    [ "$open_browser" = 1 ] && { xdg-open "$url" >/dev/null 2>&1 || true; }
    exit 0
fi
# 別のものが使っているポートでは起動できない（理由を先に伝える）
if [ -z "$replay" ] && ss -lun 2>/dev/null | awk '{print $5}' | grep -q ":$udp_port\$"; then
    die "UDP $udp_port は別のものが使っています（-u で変えるか、使っているものを止める）"
fi
if ss -ltn 2>/dev/null | awk '{print $4}' | grep -q ":$http_port\$"; then
    die "TCP $http_port は別のものが使っています（-p で変えるか、使っているものを止める）"
fi

# 4. RPi に設定するアドレスを案内する（docker・tailscale などは除く。IPv4 のみ）
echo "== 測位サーバ"
echo "ダッシュボード: $url      校正ページ: ${url}calibration"
if [ -z "$replay" ]; then
    echo "RPi の /etc/uwb-tagd.conf の server_host には、この PC の次のどれかを書く（port = $udp_port）:"
    ip -4 -o addr show scope global 2>/dev/null \
        | awk '{split($4, a, "/"); print "  " a[1] "   (" $2 ")"}' \
        | grep -v -E '\((docker|br-|veth|tailscale)' || true
fi
echo "停止: Ctrl+C"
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
