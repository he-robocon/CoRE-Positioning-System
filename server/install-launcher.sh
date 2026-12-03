#!/bin/bash
# 測位サーバのデスクトップアプリを、アプリメニューに入れる（このユーザーだけ。root 不要）。
# アイコンをクリックすると、端末なしで専用のウィンドウが開く（desktop_app.py）。ウィンドウを閉じるとサーバも止まる。
# 右クリックから「机の上の試験の設定で起動」も選べる。端末で動かしたいときは ./start-server.sh（従来どおり）。
#
# 名前は「CoRE 測位」。ファイル名は core-positioning-setup.desktop、ウィンドウの識別名も core-positioning-setup。
# CoRE-Positioning-Aggregator（集約部門）の install-launcher.sh は core-positioning-aggregator.desktop という別の項目を作る。
# 両方を入れるとメニューに同じ名前の項目が 2 つ並ぶので、使うほうだけを入れる（もう一方は --remove で外す）。
#
#   ./install-launcher.sh            # 入れる（リポジトリを移したら、もう一度実行する）
#   ./install-launcher.sh --aref-mqtt localhost:21883            # 審判システムへの橋渡しも一緒に起動する項目にする（下を読む）
#   ./install-launcher.sh --aref-mqtt localhost:21883 --aref-dummy   # DUMMY ボタンの偽の位置も審判システムへ送る（審判画面のリハーサル用。本番では付けない）
#   ./install-launcher.sh --check    # 入っている項目が指す先（Exec・Path・設定ファイル）が実在するか確かめる
#   ./install-launcher.sh --remove   # 取り除く
#
# 橋渡し（--aref-mqtt HOST[:PORT]）: アイコンから起動すると、測位サーバと同時に aref_bridge.py も起動し、閉じると一緒に止まる
# （出撃したロボットの位置だけを、審判システムの MQTT ブローカーへ送る。desktop_app.py の説明）。HOST[:PORT] は審判システムの MQTT ブローカーで、
# ポートは審判システムの .env の MQTT_REF_PORT（既定 1883。この PC の 1883 は別のブローカーが使っていて 21883）。
# 設定を変えるときは、オプションを付けて入れ直す（付けなければ橋渡しなしに戻る）。
#
# パスは、シンボリックリンクと「..」をたどった実体の絶対パスで書く（リンクが張り替わっても、項目は壊れない）。
# フォルダを移したり名前を変えたりすると項目は壊れる（メニューから起動しても何も起きない）。--check で見つかり、もう一度実行すれば直る。
#
# 試験用: APPS_DIR で入れ先を変えられる。

set -eu
HERE=$(cd -P "$(dirname "$0")" && pwd -P)
APPS_DIR=${APPS_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/applications}
FILE=$APPS_DIR/core-positioning-setup.desktop
DESK_YAML=$(cd -P "$HERE/../fieldtest" 2>/dev/null && pwd -P)/desk_server.yaml

# 入っている項目の Exec・Path・設定ファイルが実在するかを確かめる（0: 正常 / 1: 壊れている / 2: 入っていない）
check_entry() {
    [ -f "$FILE" ] || { echo "Not installed: $FILE  (run $HERE/install-launcher.sh)" >&2; return 2; }
    local bad=0 line target
    while IFS= read -r line; do
        case "$line" in
            Exec=*) target=${line#Exec=}; target=${target%% *} ;;   # 引数（-c ...）の前まで
            Path=*) target=${line#Path=} ;;
            Icon=/*) target=${line#Icon=} ;;     # 名前だけのアイコン（テーマのもの）は対象外
            *) continue ;;
        esac
        if [ ! -e "$target" ]; then echo "Broken: $line  ->  $target does not exist" >&2; bad=1; fi
    done < "$FILE"
    target=$(sed -n 's/^Exec=.* -c \([^ ]*\).*$/\1/p' "$FILE")
    if [ -n "$target" ] && [ ! -f "$target" ]; then echo "Broken: config file does not exist: $target" >&2; bad=1; fi
    if [ "$bad" = 1 ]; then
        echo "The menu entry points to a moved or deleted folder. Fix: run $HERE/install-launcher.sh again." >&2
        return 1
    fi
    echo "OK: $FILE"
}

ACTION=install
AREF_MQTT=""
AREF_DUMMY=0
while [ $# -gt 0 ]; do
    case "$1" in
        --check) ACTION=check ;;
        --remove) ACTION=remove ;;
        --aref-mqtt)
            [ $# -ge 2 ] || { echo "ERROR: --aref-mqtt needs HOST[:PORT] (the referee system's MQTT broker)" >&2; exit 1; }
            AREF_MQTT=$2; shift ;;
        --aref-dummy) AREF_DUMMY=1 ;;
        *) echo "ERROR: unknown option: $1" >&2; exit 1 ;;
    esac
    shift
done

if [ "$ACTION" = check ]; then
    check_entry
    exit $?
fi

if [ "$ACTION" = remove ]; then
    rm -f "$FILE"
    echo "Removed: $FILE"
    exit 0
fi
# 橋渡しの設定。Exec 行は空白で区切られるので、ホスト名・ポートに使える文字だけにする
AREF_ARGS=""
if [ -n "$AREF_MQTT" ]; then
    case "$AREF_MQTT" in *[!A-Za-z0-9._:-]*) echo "ERROR: --aref-mqtt must be HOST or HOST:PORT (letters, digits, . _ - and :): $AREF_MQTT" >&2; exit 1 ;; esac
    AREF_ARGS=" --aref-mqtt $AREF_MQTT"
    [ "$AREF_DUMMY" = 1 ] && AREF_ARGS="$AREF_ARGS --aref-dummy"
elif [ "$AREF_DUMMY" = 1 ]; then
    echo "ERROR: --aref-dummy needs --aref-mqtt (nothing would be sent to the referee system)" >&2; exit 1
fi
app="$HERE/desktop_app.py"
[ -x "$app" ] || { echo "ERROR: $app is missing or not executable" >&2; exit 1; }
# Exec 行・Icon 行は空白で区切られるので、空白や引用符などを含むパスは、ここでは扱わない
case "$HERE" in *[\"\'\\\$\`\ ]*) echo "ERROR: the path contains spaces or special characters: $HERE" >&2; exit 1 ;; esac

ICON=$HERE/web/app-icon.png      # 作り直すのは make_icon.py
[ -f "$ICON" ] || { echo "ERROR: $ICON is missing (python3 $HERE/make_icon.py makes it)" >&2; exit 1; }
[ -f "$DESK_YAML" ] || { echo "ERROR: $DESK_YAML is missing" >&2; exit 1; }
case "$DESK_YAML" in *[\"\'\\\$\`\ ]*) echo "ERROR: the path contains spaces or special characters: $DESK_YAML" >&2; exit 1 ;; esac

mkdir -p "$APPS_DIR"
cat > "$FILE" <<EOF
[Desktop Entry]
Type=Application
Name=CoRE Positioning
Name[ja]=CoRE 測位
Comment=UWB positioning server and dashboard in its own window
Comment[ja]=UWB 測位サーバを起動して、専用のウィンドウでダッシュボードを開く
Exec=$app$AREF_ARGS
Path=$HERE
Terminal=false
Icon=$ICON
Categories=Network;
StartupWMClass=core-positioning-setup
Actions=Desk;

[Desktop Action Desk]
Name=Start with desk-test settings
Name[ja]=机の上の試験の設定で起動
Exec=$app$AREF_ARGS -c $DESK_YAML
EOF
chmod 644 "$FILE"
command -v desktop-file-validate >/dev/null && desktop-file-validate "$FILE" || true
# メニューの索引を更新する（無ければ、次にメニューを開いたときに反映される）
command -v update-desktop-database >/dev/null && update-desktop-database "$APPS_DIR" 2>/dev/null || true
check_entry >/dev/null
echo "Installed: $FILE"
echo "  Exec: $app$AREF_ARGS"
if [ -n "$AREF_MQTT" ]; then
    echo "  Also starts the bridge to the referee system (MQTT $AREF_MQTT$([ "$AREF_DUMMY" = 1 ] && echo ', DUMMY data forwarded: rehearsal only')). Log: $HERE/logs/desktop_bridge.log"
fi
# 同じ名前の項目が 2 つ並ばないか
other=$APPS_DIR/core-positioning-aggregator.desktop
if [ -f "$other" ]; then
    echo "NOTE: $other is also installed; two entries named \"CoRE Positioning\" will appear. Remove one." >&2
fi
echo "It now appears in the app menu (press the Super key, then type \"CoRE\")."
