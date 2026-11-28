#!/bin/bash
# install-rpi.sh の試験（実機・root 不要）。入れ先を一時ディレクトリにして、疑似無線の設定で動かす
# 使い方: rpi-tagd/ で ./test/test_install.sh（make test から呼ばれる）
set -eu
cd "$(dirname "$0")/.."

fail() { echo "NG: $*" >&2; exit 1; }

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# 配布する3点を、スクリプトと同じ場所に置く
pkg=$tmp/pkg
mkdir -p "$pkg"
cp uwb-tagd uwb-probe uwb-tagd.service install-rpi.sh "$pkg/"

export UWB_INSTALL_TEST=1
export BIN_DIR=$tmp/bin CONF=$tmp/etc/uwb-tagd.conf UNIT_DIR=$tmp/systemd
run() { "$pkg/install-rpi.sh" "$@" >"$tmp/out.txt" 2>&1; }

# 1. 設定を指定して入れる
run -c test/fake.conf || { cat "$tmp/out.txt"; fail "install with -c"; }
[ -x "$BIN_DIR/uwb-tagd" ] && [ -x "$BIN_DIR/uwb-probe" ] || fail "実行ファイルが入っていない"
[ -f "$UNIT_DIR/uwb-tagd.service" ] || fail "ユニットが入っていない"
cmp -s test/fake.conf "$CONF" || fail "設定が入っていない"

# 2. 設定を変えて入れ直すと、古い設定が残る
sed 's/node_id = 1/node_id = 2/' test/fake.conf > "$tmp/other.conf"
run -c "$tmp/other.conf" || fail "reinstall with other conf"
cmp -s "$tmp/other.conf" "$CONF" || fail "新しい設定になっていない"
ls "$CONF".bak-* >/dev/null 2>&1 || fail "古い設定のバックアップがない"
cmp -s test/fake.conf "$(ls "$CONF".bak-* | head -1)" || fail "バックアップの中身が違う"

# 3. -c なしなら、いまの設定をそのまま使う（変えない）
run || fail "install without -c"
cmp -s "$tmp/other.conf" "$CONF" || fail "-c なしで設定が変わった"

# 4. 設定の誤りでは、何も入れずに止まる
rm -rf "$BIN_DIR" "$UNIT_DIR" "$tmp/etc"
printf 'node_type = tag\nnode_id = 1\nradio = fake\nserver_port = 99999\n' > "$tmp/bad.conf"
if run -c "$tmp/bad.conf"; then fail "誤った設定で成功した"; fi
[ ! -e "$BIN_DIR/uwb-tagd" ] && [ ! -e "$CONF" ] && [ ! -e "$UNIT_DIR/uwb-tagd.service" ] \
    || fail "誤った設定なのに何かを入れた"

# 5. 設定が無く -c も無いときは、例の設定を黙って使わずに止まる
if run; then fail "設定なしで成功した"; fi
grep -q -- '-c' "$tmp/out.txt" || fail "-c の案内が出ない"

# 6. 取り除く（設定は残す）
run -c test/fake.conf || fail "reinstall"
run -u || fail "uninstall"
[ ! -e "$BIN_DIR/uwb-tagd" ] && [ ! -e "$UNIT_DIR/uwb-tagd.service" ] || fail "取り除けていない"
[ -f "$CONF" ] || fail "設定まで消えた"

echo "test_install: OK"
