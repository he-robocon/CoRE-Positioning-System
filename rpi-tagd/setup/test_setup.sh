#!/bin/bash
# setup.sh と set-role.sh の試験（実機・root・systemd・SPI は要らない）。
#   rpi-tagd/setup/test_setup.sh   （scripts/test_all.sh から呼ばれる）
#
# 設定ファイルと config.txt を一時ディレクトリに作り、試験モード（UWB_SETUP_TEST=1）で動かす。
# 確かめること: 構文、--dry-run が何も変えないこと、設定の生成（変わるのは指定した行だけ）、
# 何度実行しても同じ結果（冪等）、既存の設定を上書きしないこと、config.txt への追記（重複しない）、
# 誤った値の拒否、UWB ボードがなくても最後まで進むこと、set-role.sh の書き換え。
set -eu
cd "$(dirname "$0")"
SETUP=$PWD/setup.sh
ROLE=$PWD/set-role.sh
EXAMPLE=$PWD/../uwb-tagd.conf.example
# shellcheck source=conf-lib.sh
. ./conf-lib.sh

fail() {
    echo "NG: $*" >&2
    [ ! -f "${tmp:-/nonexistent}/out.txt" ] || sed 's/^/    | /' "$tmp/out.txt" >&2
    exit 1
}

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

export UWB_SETUP_TEST=1
export CONF=$tmp/etc/uwb-tagd.conf
export BOOT_CONFIG=$tmp/config.txt
# run: 出力を $tmp/out.txt に取って、終了コードをそのまま返す
run() { "$@" >"$tmp/out.txt" 2>&1; }

# ---- 0. 構文 ----
for f in conf-lib.sh setup.sh set-role.sh test_setup.sh; do
    bash -n "$f" || fail "bash -n $f"
done
if command -v shellcheck >/dev/null 2>&1; then
    shellcheck -x -e SC1091 conf-lib.sh setup.sh set-role.sh test_setup.sh || fail "shellcheck"
else
    echo "(shellcheck not installed: skipped)"
fi

# ---- 1. conf-lib（値の検査と、コメント・並びを残した書き換え） ----
valid_int 100 0 255 && valid_int 007 0 255 || fail "valid_int accepts 100 / 007"
! valid_int 256 0 255 && ! valid_int -1 0 255 && ! valid_int '' 0 255 && ! valid_int 1x 0 255 || fail "valid_int rejects bad numbers"
valid_node_type tag && valid_node_type ref && ! valid_node_type anchor || fail "valid_node_type"
valid_host 192.168.10.2 && valid_host pc-1.local && valid_host fe80::1 && ! valid_host 'a b' && ! valid_host 'a#b' && ! valid_host '' \
    || fail "valid_host"
cp "$EXAMPLE" "$tmp/lib.conf"
conf_set "$tmp/lib.conf" node_id 100
[ "$(conf_get "$tmp/lib.conf" node_id)" = 100 ] || fail "conf_set / conf_get"
grep -q '^node_id   = 100 .*# Tag: 1' "$tmp/lib.conf" || fail "conf_set did not keep the comment"
conf_set "$tmp/lib.conf" brand_new_key 5
[ "$(conf_get "$tmp/lib.conf" brand_new_key)" = 5 ] || fail "conf_set did not append a missing key"

# ---- 2. --dry-run は何も変えない（root でなくてもよい） ----
printf '[pi4]\ndtparam=audio=on\n' >"$BOOT_CONFIG"
cp "$BOOT_CONFIG" "$tmp/config.orig"
run "$SETUP" --dry-run --node-type ref --node-id 100 --server 10.0.0.5 || fail "dry-run exits 0"
[ ! -e "$CONF" ] || fail "dry-run created the config"
cmp -s "$BOOT_CONFIG" "$tmp/config.orig" || fail "dry-run changed config.txt"
grep -q '\[dry-run\]' "$tmp/out.txt" || fail "dry-run prints [dry-run] lines"
grep -q 'DRY RUN finished' "$tmp/out.txt" || fail "dry-run did not reach the end"

# ---- 3. 設定の生成（指定した行だけが例と違う） ----
run "$SETUP" --node-type ref --node-id 100 --server 10.0.0.5 --port 47101 --gpio-chip /dev/gpiochip4 --no-start \
    || fail "setup with options (no UWB board, no systemd)"
[ -f "$CONF" ] || fail "config not created"
[ "$(conf_get "$CONF" node_type)" = ref ] && [ "$(conf_get "$CONF" node_id)" = 100 ] \
    && [ "$(conf_get "$CONF" server_host)" = 10.0.0.5 ] && [ "$(conf_get "$CONF" server_port)" = 47101 ] \
    && [ "$(conf_get "$CONF" gpio_chip)" = /dev/gpiochip4 ] || fail "values in the generated config"
changed=$(diff "$EXAMPLE" "$CONF" | grep -c '^>' || true)
[ "$changed" = 5 ] || fail "expected exactly 5 changed lines vs the example, got $changed"
grep -q 'Done\.' "$tmp/out.txt" || fail "setup did not reach the end"
grep -q 'not starting now' "$tmp/out.txt" || fail "--no-start message"
# UWB ボードも SPI もないので uwb-probe id は失敗するが、止まらない
if [ -x ../uwb-probe ]; then
    grep -q 'WARN: uwb-probe id failed' "$tmp/out.txt" || fail "uwb-probe id failure should be a WARN"
fi

# ---- 4. config.txt: SPI と IRQ 用の overlay を足す（[all] の節に。重複しない） ----
grep -q '^dtparam=spi=on$' "$BOOT_CONFIG" || fail "dtparam=spi=on not appended"
grep -q '^dtoverlay=spi0-1cs$' "$BOOT_CONFIG" || fail "dtoverlay=spi0-1cs not appended (pin_irq = 7)"
[ "$(grep -n '^\[all\]$' "$BOOT_CONFIG" | head -1 | cut -d: -f1)" -lt "$(grep -n '^dtparam=spi=on$' "$BOOT_CONFIG" | cut -d: -f1)" ] \
    || fail "dtparam=spi=on is not after [all]"
grep -q 'REBOOT REQUIRED' "$tmp/out.txt" || fail "reboot notice"
ls "$BOOT_CONFIG".bak-setup-* >/dev/null 2>&1 || fail "config.txt backup"
cmp -s "$tmp/config.orig" "$(ls "$BOOT_CONFIG".bak-setup-* | head -1)" || fail "config.txt backup content"

# ---- 5. 冪等: もう一度（同じ指定で）実行しても何も変わらない ----
cp "$CONF" "$tmp/conf.after1"
cp "$BOOT_CONFIG" "$tmp/config.after1"
run "$SETUP" --node-type ref --node-id 100 --server 10.0.0.5 --port 47101 --gpio-chip /dev/gpiochip4 --no-start \
    || fail "second run"
cmp -s "$CONF" "$tmp/conf.after1" || fail "second run changed the config"
cmp -s "$BOOT_CONFIG" "$tmp/config.after1" || fail "second run changed config.txt"
grep -q 'kept as is' "$tmp/out.txt" || fail "second run should say the config is kept"
! grep -q 'REBOOT REQUIRED' "$tmp/out.txt" || fail "second run should not ask for a reboot"
[ "$(grep -c '^dtparam=spi=on$' "$BOOT_CONFIG")" = 1 ] && [ "$(grep -c '^dtoverlay=spi0-1cs$' "$BOOT_CONFIG")" = 1 ] \
    || fail "config.txt lines duplicated"

# ---- 6. 既存の設定は上書きしない。違う指定は差分で見せる ----
run "$SETUP" --node-type tag --node-id 3 --no-start || fail "run with different options"
cmp -s "$CONF" "$tmp/conf.after1" || fail "existing config was overwritten"
grep -q 'NOT overwritten' "$tmp/out.txt" || fail "no 'NOT overwritten' notice"
grep -q '^+node_id.*3' "$tmp/out.txt" && grep -q '^-node_id.*100' "$tmp/out.txt" || fail "diff not shown"
# 指定なしで実行しても、編集済みの設定（ピンなど）はそのまま
conf_set "$CONF" pin_rst 24
cp "$CONF" "$tmp/conf.edited"
run "$SETUP" --no-start || fail "run without options"
cmp -s "$CONF" "$tmp/conf.edited" || fail "run without options changed the edited config"

# ---- 7. すでに設定済みの config.txt は触らない ----
printf 'dtparam=spi=on\ndtoverlay=spi0-1cs\n' >"$BOOT_CONFIG"
cp "$BOOT_CONFIG" "$tmp/config.done"
rm -f "$CONF"
run "$SETUP" --no-start || fail "run with a ready config.txt"
cmp -s "$BOOT_CONFIG" "$tmp/config.done" || fail "ready config.txt was changed"
grep -q 'WARN: server_host is the example' "$tmp/out.txt" || fail "should warn that server_host is the example's"
# 別の spi0 overlay があるときは、書き換えず知らせる
printf 'dtparam=spi=on\ndtoverlay=spi0-2cs\n' >"$BOOT_CONFIG"
cp "$BOOT_CONFIG" "$tmp/config.other"
run "$SETUP" --no-start || fail "run with another spi0 overlay"
cmp -s "$BOOT_CONFIG" "$tmp/config.other" || fail "another spi0 overlay was rewritten"
grep -q 'WARN: another spi0 overlay' "$tmp/out.txt" || fail "no warning for another spi0 overlay"
# 見つからない config.txt（RPi ではない環境）は飛ばして最後まで進む
rm -f "$CONF"
BOOT_CONFIG=$tmp/nothing-here.txt run "$SETUP" --no-start || fail "run without config.txt"
grep -q 'SKIP: no /boot' "$tmp/out.txt" || fail "should skip the SPI step without config.txt"
[ ! -e "$tmp/nothing-here.txt" ] || fail "created a config.txt"

# ---- 8. 誤った値は、何も作らずに断る ----
rm -f "$CONF"
cp "$BOOT_CONFIG" "$tmp/config.keep"
for bad in "--node-type anchor" "--node-id 256" "--node-id x" "--port 0" "--port 70000" "--server a#b" "--gpio-chip /tmp/x" "--bogus" "--node-id"; do
    # shellcheck disable=SC2086
    if run "$SETUP" $bad --no-start; then fail "accepted: $bad"; fi
    [ ! -e "$CONF" ] || fail "created a config for: $bad"
done
cmp -s "$BOOT_CONFIG" "$tmp/config.keep" || fail "bad options changed config.txt"

# ---- 9. set-role.sh ----
run "$SETUP" --node-type tag --node-id 1 --server 10.0.0.5 --no-start || fail "setup for set-role"
run "$ROLE" ref 100 || fail "set-role ref 100"
[ "$(conf_get "$CONF" node_type)" = ref ] && [ "$(conf_get "$CONF" node_id)" = 100 ] || fail "set-role did not switch to ref/100"
ls "$CONF".bak-* >/dev/null 2>&1 || fail "set-role did not keep a backup"
grep -q 'changed:' "$tmp/out.txt" || fail "set-role should say changed"
cp "$CONF" "$tmp/conf.role"
run "$ROLE" ref 100 || fail "set-role again"
grep -q 'unchanged' "$tmp/out.txt" || fail "set-role again should say unchanged"
cmp -s "$CONF" "$tmp/conf.role" || fail "set-role again changed the config"
run "$ROLE" tag 7 --server 192.168.1.9 --port 47105 || fail "set-role with server and port"
[ "$(conf_get "$CONF" node_type)" = tag ] && [ "$(conf_get "$CONF" node_id)" = 7 ] \
    && [ "$(conf_get "$CONF" server_host)" = 192.168.1.9 ] && [ "$(conf_get "$CONF" server_port)" = 47105 ] \
    || fail "set-role tag 7 with server and port"
run "$ROLE" tag 70 || fail "set-role tag 70 (unusual ID) should still work"
grep -q 'WARN: tag IDs are normally 1-10' "$tmp/out.txt" || fail "set-role should warn about an unusual tag ID"
for bad in "anchor 1" "tag" "tag 999" "tag 1 --port 0" "tag 1 --server x#y" "tag 1 extra"; do
    cp "$CONF" "$tmp/conf.before"
    # shellcheck disable=SC2086
    if run "$ROLE" $bad; then fail "set-role accepted: $bad"; fi
    cmp -s "$CONF" "$tmp/conf.before" || fail "set-role changed the config for: $bad"
done
rm -f "$CONF"
if run "$ROLE" tag 1; then fail "set-role without a config should fail"; fi
grep -q 'Run setup.sh first' "$tmp/out.txt" || fail "set-role without a config: no hint"

echo "test_setup: OK"
