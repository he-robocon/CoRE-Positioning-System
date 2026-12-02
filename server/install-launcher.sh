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
#   ./install-launcher.sh --remove   # 取り除く
#
# 試験用: APPS_DIR で入れ先を変えられる。

set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
APPS_DIR=${APPS_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/applications}
FILE=$APPS_DIR/core-positioning-setup.desktop

if [ "${1:-}" = "--remove" ]; then
    rm -f "$FILE"
    echo "Removed: $FILE"
    exit 0
fi
app="$HERE/desktop_app.py"
[ -x "$app" ] || { echo "ERROR: $app is missing or not executable" >&2; exit 1; }
# Exec 行は空白で区切られるので、空白や引用符などを含むパスは、ここでは扱わない
case "$HERE" in *[\"\'\\\$\`\ ]*) echo "ERROR: the path contains spaces or special characters: $HERE" >&2; exit 1 ;; esac

mkdir -p "$APPS_DIR"
cat > "$FILE" <<EOF
[Desktop Entry]
Type=Application
Name=CoRE Positioning
Name[ja]=CoRE 測位
Comment=UWB positioning server and dashboard in its own window
Comment[ja]=UWB 測位サーバを起動して、専用のウィンドウでダッシュボードを開く
Exec=$app
Path=$HERE
Terminal=false
Icon=network-wireless
Categories=Network;
StartupWMClass=core-positioning-setup
Actions=Desk;

[Desktop Action Desk]
Name=Start with desk-test settings
Name[ja]=机の上の試験の設定で起動
Exec=$app -c $HERE/../fieldtest/desk_server.yaml
EOF
chmod 644 "$FILE"
command -v desktop-file-validate >/dev/null && desktop-file-validate "$FILE" || true
echo "Installed: $FILE"
echo "It now appears in the app menu (press the Super key, then type \"CoRE\")."
