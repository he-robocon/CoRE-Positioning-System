#!/bin/bash
# RPi に uwb-tagd を入れて、RPi を起動したら UWB も自動で動くようにする。
# make も gcc も要らない（PC で作った実行ファイルを、このスクリプトと同じ場所に置いて使う）。
#
# 同じ場所に置くもの:
#   uwb-tagd, uwb-probe, uwb-tagd.service（このリポジトリの rpi-tagd/ にあるもの）
#   設定ファイル（-c で指定。例: rpi.conf）
#
# 使い方（RPi 上で）:
#   sudo ./install-rpi.sh -c rpi.conf     # 入れて、有効にして、いま起動する
#   sudo ./install-rpi.sh -n              # 入れて有効にするだけ（いまは起動しない。次の再起動から動く）
#   sudo ./install-rpi.sh -u              # 自動起動をやめて、取り除く（設定ファイルは残す）
#
# 設定ファイル /etc/uwb-tagd.conf がすでにあって -c を付けないときは、それをそのまま使う。
# -c を付けたとき、中身が違えば古い方を /etc/uwb-tagd.conf.bak-日時 に残す。

set -eu

DIR=$(cd "$(dirname "$0")" && pwd)
# 試験用に入れ先を変えられる。UWB_INSTALL_TEST=1 のときは root でなくてよく、systemctl も呼ばない
BIN_DIR=${BIN_DIR:-/usr/local/bin}
CONF=${CONF:-/etc/uwb-tagd.conf}
UNIT_DIR=${UNIT_DIR:-/etc/systemd/system}
TEST=${UWB_INSTALL_TEST:-0}

usage() {
    cat >&2 <<'EOF'
usage: sudo ./install-rpi.sh [-c config-file] [-n] [-u]
  -c FILE   install FILE as /etc/uwb-tagd.conf (an existing different config is kept as .bak-DATE)
  -n        install and enable only; do not start now (it starts at the next boot)
  -u        disable and remove (the config file is kept)
Put uwb-tagd, uwb-probe and uwb-tagd.service next to this script.
Without -c, the existing /etc/uwb-tagd.conf is used as it is.
EOF
}

src_conf=
start=1
uninstall=0
while getopts "c:nuh" opt; do
    case $opt in
        c) src_conf=$OPTARG ;;
        n) start=0 ;;
        u) uninstall=1 ;;
        *) usage; exit 2 ;;
    esac
done

die() { echo "ERROR: $*" >&2; exit 1; }
sysctl() { [ "$TEST" = 1 ] || systemctl "$@"; }

[ "$TEST" = 1 ] || [ "$(id -u)" = 0 ] || die "run as root (sudo $0 ...)"

if [ "$uninstall" = 1 ]; then
    sysctl disable --now uwb-tagd 2>/dev/null || true
    rm -f "$UNIT_DIR/uwb-tagd.service" "$BIN_DIR/uwb-tagd" "$BIN_DIR/uwb-probe"
    sysctl daemon-reload
    echo "Removed (the config file $CONF is kept)"
    exit 0
fi

for f in uwb-tagd uwb-probe uwb-tagd.service; do
    [ -f "$DIR/$f" ] || die "$DIR/$f not found"
done
[ -x "$DIR/uwb-tagd" ] || chmod +x "$DIR/uwb-tagd" "$DIR/uwb-probe"

# 使う設定ファイルを決める。例の設定（uwb-tagd.conf.example）は GPIO の番号などが
# この RPi と合わないので、黙って使わない
if [ -n "$src_conf" ]; then
    [ -f "$src_conf" ] || die "config file $src_conf not found"
elif [ -f "$CONF" ]; then
    src_conf=$CONF
else
    die "config file $CONF not found -> give one with -c (example: -c rpi.conf)"
fi

# 何も変える前に、設定の誤り（ピン・spidev・宛先など）を調べる。誤りがあればここで止まる
echo "== checking the config: $src_conf"
"$DIR/uwb-tagd" -t -c "$src_conf" || die "the config has errors -> fix them and run again (nothing was changed)"

echo "== installing"
mkdir -p "$BIN_DIR" "$UNIT_DIR" "$(dirname "$CONF")"
install -m 755 "$DIR/uwb-tagd" "$DIR/uwb-probe" "$BIN_DIR/"
if [ "$src_conf" != "$CONF" ]; then
    if [ -f "$CONF" ] && ! cmp -s "$src_conf" "$CONF"; then
        bak="$CONF.bak-$(date +%Y%m%d-%H%M%S)"
        cp -p "$CONF" "$bak"
        echo "the old config was kept as $bak"
    fi
    install -m 644 "$src_conf" "$CONF"
fi
install -m 644 "$DIR/uwb-tagd.service" "$UNIT_DIR/"
sysctl daemon-reload

echo "== enabling (starts automatically at boot)"
sysctl enable uwb-tagd
if [ "$start" = 1 ]; then
    # 動いていれば入れ替えた実行ファイルで再起動、止まっていれば起動
    # （Type=notify なので、無線の初期化が終わるまでここで待つ。最長 30 秒）
    sysctl restart uwb-tagd || {
        echo "ERROR: failed to start -> check: journalctl -u uwb-tagd -n 30 --no-pager" >&2
        exit 1
    }
fi

echo "== status"
if [ "$TEST" != 1 ]; then
    echo "enabled: $(systemctl is-enabled uwb-tagd)"
    echo "active:  $(systemctl is-active uwb-tagd)"
    echo "log:     journalctl -u uwb-tagd -f"
fi
echo "Done"
