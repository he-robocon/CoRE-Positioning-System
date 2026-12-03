#!/bin/bash
# desktop_app.py（デスクトップアプリ）と install-launcher.sh の試験（実機不要）。
# 別のポート＋ログ再生で動かすので、すでに動いているサーバには触れない。
# 画面（DISPLAY / WAYLAND_DISPLAY）と WebKitGTK があるときは、実際のウィンドウも開いて確かめる（なければ飛ばす）。
# 使い方: server/test_desktop.sh <再生するログ（例: ../simulator/out/raw.log）>
set -u
LOG=${1:-$(dirname "$0")/../simulator/out/raw.log}
[ -f "$LOG" ] || { echo "ログ $LOG がありません（先に simulator/run_sim.py）" >&2; exit 2; }
LOG=$(realpath "$LOG")
cd "$(dirname "$0")"

export UWB_DESKTOP_NO_DIALOG=1          # エラーをダイアログでなく標準エラーに出す
H=18082 U=14720                         # 試験用のポート
tmp=$(mktemp -d)
pids=()
cleanup() { for p in "${pids[@]}"; do kill "$p" 2>/dev/null; done; rm -rf "$tmp"; }
trap cleanup EXIT
fail() { echo "NG: $*" >&2; exit 1; }
servers() { pgrep -fc "live_server.py.*--http-port $1" || true; }
wait_up() { for _ in $(seq 1 50); do curl -fs -m 1 "http://localhost:$1/api/state" >/dev/null && return 0; sleep 0.2; done; return 1; }
NOLOG=(-- --log-dir "")

# 1. 起動して答えるのを確かめ、終わったらサーバが残らない
./desktop_app.py --check -p $H -u $U -r "$LOG" "${NOLOG[@]}" >"$tmp/o" 2>&1 || { cat "$tmp/o"; fail "--check が失敗した"; }
grep -q "check: OK" "$tmp/o" || fail "check の結果が出ない"
sleep 0.3
[ "$(servers $H)" = 0 ] || fail "終わったあとにサーバが残っている"

# 2. 設定・ログがなければ、起動せずに理由を言って止まる
./desktop_app.py --check -p $H -u $U -c /nonexistent.yaml >"$tmp/o" 2>&1 && fail "存在しない設定で成功した"
grep -q "Config file not found" "$tmp/o" || fail "設定がない理由が出ない"
./desktop_app.py --check -p $H -u $U -r /nonexistent.log >"$tmp/o" 2>&1 && fail "存在しないログで成功した"
grep -q "Replay log not found" "$tmp/o" || fail "ログがない理由が出ない"

# 3. 別のものが使っているポートでは、理由を言って止まる
python3 -m http.server 18083 --bind 127.0.0.1 >/dev/null 2>&1 &
pids+=($!)
sleep 0.5
./desktop_app.py --check -p 18083 -u 14723 -r "$LOG" "${NOLOG[@]}" >"$tmp/o" 2>&1 && fail "使用中のポートで成功した"
grep -q "used by something else" "$tmp/o" || fail "使用中の案内が出ない"

# 4. 終了した直後に、同じポートでもう一度起動できる（閉じたばかりの接続を使用中と見間違えない）
for i in 1 2 3; do
    ./desktop_app.py --check -p $H -u $U -r "$LOG" "${NOLOG[@]}" >"$tmp/o" 2>&1 || { cat "$tmp/o"; fail "続けて起動できない（$i 回目）"; }
done

# 5. すでに動いているサーバにはつなぐだけで、終わっても止めない
python3 live_server.py --http-port $H --udp-port $U --replay "$LOG" --log-dir "" >"$tmp/srv.txt" 2>&1 &
pids+=($!)
wait_up $H || { cat "$tmp/srv.txt"; fail "別に起動したサーバが立ち上がらない"; }
./desktop_app.py --check -p $H -u $U -r "$LOG" >"$tmp/o" 2>&1 || fail "動いているサーバにつなげない"
grep -q "attaching" "$tmp/o" || fail "つないだ案内が出ない"
[ "$(servers $H)" = 1 ] || fail "つないだだけのサーバを止めてしまった（または2つ動いている）"
kill "${pids[-1]}"; sleep 0.5

# 6. 終了シグナル（kill）でも、起動したサーバを残さない
./desktop_app.py --browser -p $H -u $U -r "$LOG" "${NOLOG[@]}" >"$tmp/o" 2>&1 &
app=$!
wait_up $H || { cat "$tmp/o"; fail "アプリ経由でサーバが立ち上がらない"; }
kill -TERM $app
for _ in $(seq 1 30); do [ "$(servers $H)" = 0 ] && break; sleep 0.2; done
[ "$(servers $H)" = 0 ] || fail "SIGTERM のあとにサーバが残っている"
pkill -f "[u]ser-data-dir=.*core-positioning-setup/chrome-profile" 2>/dev/null   # 開いてしまった Chrome のウィンドウ
wait $app 2>/dev/null

# 7. 起動アイコン: 端末なし・Exec がアプリ・フォーマットが正しい
apps="$tmp/apps"
APPS_DIR=$apps ./install-launcher.sh >/dev/null || fail "install-launcher.sh が失敗した"
f="$apps/core-positioning-setup.desktop"
grep -q "^Terminal=false" "$f" || fail "端末つきになっている"
grep -q "^Exec=$(pwd)/desktop_app.py\$" "$f" || fail "Exec がデスクトップアプリでない"
grep -q "desk_server.yaml" "$f" || fail "机の上の試験の起動項目がない"
if command -v desktop-file-validate >/dev/null; then desktop-file-validate "$f" || fail "起動アイコンの形式が正しくない"; fi
# Exec・Path・机の上の試験の設定ファイルが、すべて実在する絶対パスを指す
exec_path=$(sed -n 's/^Exec=//p' "$f" | head -1 | cut -d' ' -f1)
[ "${exec_path#/}" != "$exec_path" ] && [ -x "$exec_path" ] || fail "Exec が実在する絶対パスでない: $exec_path"
path_dir=$(sed -n 's/^Path=//p' "$f")
[ "${path_dir#/}" != "$path_dir" ] && [ -d "$path_dir" ] || fail "Path が実在する絶対パスでない: $path_dir"
icon=$(sed -n 's/^Icon=//p' "$f")
[ "${icon#/}" != "$icon" ] && [ -f "$icon" ] || fail "Icon が実在する絶対パスの画像でない: $icon"
python3 - "$icon" <<'EOF' || fail "Icon が正方形の PNG（256px 以上）でない: $icon"
import struct, sys
d = open(sys.argv[1], "rb").read(32)
assert d[:8] == b"\x89PNG\r\n\x1a\n"
w, h = struct.unpack(">II", d[16:24])
assert w == h >= 256, (w, h)
EOF
desk_yaml=$(sed -n 's/^Exec=.* -c //p' "$f")
[ -f "$desk_yaml" ] || fail "机の上の試験の設定ファイルが実在しない: $desk_yaml"
case "$desk_yaml" in *..*) fail "パスに .. が残っている: $desk_yaml" ;; esac
# --check: 正しい項目は通り、指す先が消えた項目（フォルダを移した・消したあと）は見つけて直し方を出す
APPS_DIR=$apps ./install-launcher.sh --check >/dev/null || fail "--check が正しい項目を通さない"
sed -i 's#^Exec=/[^ ]*#Exec=/nonexistent/desktop_app.py#' "$f"
if APPS_DIR=$apps ./install-launcher.sh --check >"$tmp/chk" 2>&1; then fail "--check が壊れた項目を見逃す"; fi
grep -q "install-launcher.sh" "$tmp/chk" || fail "--check が直し方（再実行）を出さない"
APPS_DIR=$apps ./install-launcher.sh >/dev/null || fail "壊れた項目を入れ直せない"
APPS_DIR=$apps ./install-launcher.sh --check >/dev/null || fail "入れ直したあとの --check が通らない"
APPS_DIR=$apps ./install-launcher.sh --remove >/dev/null
[ ! -e "$f" ] || fail "取り除けない"
# 空白を含むフォルダでも入れられる（シンボリックリンク経由で、実体のパスが書かれる）
mkdir -p "$tmp/with space"; ln -s "$(pwd)" "$tmp/with space/server"
APPS_DIR=$apps "$tmp/with space/server/install-launcher.sh" >/dev/null || fail "シンボリックリンク経由で入れられない"
grep -q "with space" "$f" && fail "シンボリックリンクのパスが書かれている（実体のパスにする）"
APPS_DIR=$apps ./install-launcher.sh --check >/dev/null || fail "シンボリックリンク経由の項目が壊れている"
APPS_DIR=$apps ./install-launcher.sh --remove >/dev/null

# 7b. 審判システムへの橋渡し（--aref-mqtt）: 起動項目の Exec に引数が入り、机の上の試験の項目にも入る。--check も通る。入れ直すと橋渡しなしに戻る
APPS_DIR=$apps ./install-launcher.sh --aref-mqtt localhost:21883 --aref-dummy >"$tmp/o" || fail "--aref-mqtt つきで入れられない"
grep -q "^Exec=$(pwd)/desktop_app.py --aref-mqtt localhost:21883 --aref-dummy\$" "$f" || fail "Exec に橋渡しの引数が入っていない"
grep -q "^Exec=$(pwd)/desktop_app.py --aref-mqtt localhost:21883 --aref-dummy -c .*desk_server.yaml\$" "$f" || fail "机の上の試験の項目に橋渡しの引数が入っていない"
grep -q "desktop_bridge.log" "$tmp/o" || fail "橋渡しのログの場所を案内しない"
if command -v desktop-file-validate >/dev/null; then desktop-file-validate "$f" || fail "橋渡しつきの起動アイコンの形式が正しくない"; fi
APPS_DIR=$apps ./install-launcher.sh --check >/dev/null || fail "橋渡しつきの項目を --check が通さない"
desk_yaml=$(sed -n 's/^Exec=.* -c \([^ ]*\).*$/\1/p' "$f")
[ -f "$desk_yaml" ] || fail "橋渡しつきでも、机の上の試験の設定ファイルが取り出せる: $desk_yaml"
APPS_DIR=$apps ./install-launcher.sh --aref-mqtt 192.168.3.100 >/dev/null || fail "ダミーなしで入れられない"
grep -q "^Exec=$(pwd)/desktop_app.py --aref-mqtt 192.168.3.100\$" "$f" || fail "ダミーなしの Exec が違う"
grep -q "aref-dummy" "$f" && fail "--aref-dummy を付けていないのに入っている"
APPS_DIR=$apps ./install-launcher.sh >/dev/null || fail "入れ直せない"
grep -q "aref" "$f" && fail "付けずに入れ直したのに、橋渡しの引数が残っている"
APPS_DIR=$apps ./install-launcher.sh --aref-mqtt 'bad host' >/dev/null 2>&1 && fail "不正な --aref-mqtt で入れられてしまった"
APPS_DIR=$apps ./install-launcher.sh --aref-mqtt 'x;rm' >/dev/null 2>&1 && fail "Exec 行を壊す文字を含む --aref-mqtt で入れられてしまった"
APPS_DIR=$apps ./install-launcher.sh --aref-dummy >/dev/null 2>&1 && fail "--aref-mqtt なしの --aref-dummy で入れられてしまった"
APPS_DIR=$apps ./install-launcher.sh --bogus >/dev/null 2>&1 && fail "知らないオプションで入れられてしまった"
APPS_DIR=$apps ./install-launcher.sh --remove >/dev/null

# 8. 実際のウィンドウ（画面と WebKitGTK があるときだけ）: 表示・confirm()・CSV の保存
if { [ -n "${DISPLAY:-}" ] || [ -n "${WAYLAND_DISPLAY:-}" ]; } \
   && python3 -c 'import gi; gi.require_version("Gtk","3.0"); gi.require_version("WebKit2","4.1"); from gi.repository import Gtk, WebKit2; assert Gtk.init_check()[0]' 2>/dev/null; then
    dl="$tmp/downloads"; mkdir -p "$dl" "$tmp/cfg"
    echo "XDG_DOWNLOAD_DIR=\"$dl\"" > "$tmp/cfg/user-dirs.dirs"        # 保存先を試験用に変える
    XDG_CONFIG_HOME="$tmp/cfg" HOOK_RESULT="$tmp/result.json" HOOK_DOWNLOAD_DIR="$dl" \
        UWB_DESKTOP_TEST_HOOK="$(pwd)/test_desktop_window.py" \
        timeout 60 ./desktop_app.py -p $H -u $U -r "$LOG" "${NOLOG[@]}" >"$tmp/o" 2>&1
    rc=$?
    [ $rc = 0 ] || { cat "$tmp/o"; fail "ウィンドウのアプリが正常に終わらない（コード $rc）"; }
    [ -f "$tmp/result.json" ] || fail "ウィンドウの試験の結果が出ない"
    python3 - "$tmp/result.json" <<'EOF' || fail "ウィンドウの中の動作が違う"
import json, sys
r = json.load(open(sys.argv[1]))
assert json.loads(r["state"])["title"] == "UWB Positioning", r
assert json.loads(r["state"])["mode"].startswith("REPLAY"), r      # サーバの状態がウィンドウに届いている
assert r.get("dialog_seen") and r["confirm"] == "true", r          # confirm() のダイアログが出て OK が返る
assert r["download_files"] == ["test_points.csv"], r               # CSV がダウンロードフォルダに入る
EOF
    sleep 0.3
    [ "$(servers $H)" = 0 ] || fail "ウィンドウを閉じたのにサーバが残っている"
    echo "(実ウィンドウの試験も実施)"
else
    echo "(画面または WebKitGTK がないので、実ウィンドウの試験は飛ばした)"
fi

echo "test_desktop: OK"
