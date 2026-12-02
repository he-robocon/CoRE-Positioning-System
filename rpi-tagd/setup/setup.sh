#!/bin/bash
# Raspberry Pi を、1本のスクリプトで「uwb-tagd が起動時に自動で動く」状態にする。
# OS を入れ直したあとの復旧にも使える（何度実行しても同じ結果になる）。
#
# やること（上から順に。実機（UWB ボード）や SPI・systemd がなくても、該当の手順を飛ばして最後まで進む）:
#   1. 依存のインストール（gcc・make がなければ apt で build-essential だけ）
#   2. SPI の有効化（raspi-config、なければ config.txt に dtparam=spi=on。IRQ が GPIO7 のときは dtoverlay=spi0-1cs も）
#   3. ビルド（sudo で動かしたときは、ビルドだけ元のユーザーで行う）
#   4. /etc/uwb-tagd.conf の用意（なければ例から作る。あれば上書きしない）
#   5. make install と、設定の検査（uwb-tagd -t）
#   6. systemd の有効化と起動
#   7. 状態の表示（SPI デバイス・uwb-probe id・サービス）
#
# 使い方（RPi 上の、リポジトリの rpi-tagd/setup/ で）:
#   sudo ./setup.sh --node-type tag --node-id 3 --server 192.168.10.2
#   sudo ./setup.sh --node-type ref --node-id 100 --server 192.168.10.2
#   ./setup.sh --dry-run          # 何も変えずに、やることだけ表示（root 不要）
#   詳しいオプションは ./setup.sh --help
#
# 試験用の環境変数（test_setup.sh が使う。普段は使わない）:
#   CONF=...           設定ファイルの場所（既定 /etc/uwb-tagd.conf）
#   BOOT_CONFIG=...    config.txt の場所（既定は /boot/firmware/config.txt か /boot/config.txt）
#   UWB_SETUP_TEST=1   root 不要。apt・raspi-config・make install・systemctl は行わず、飛ばしたと表示する
#
# Wi-Fi はこのスクリプトでは設定しない（パスワードを扱わない）。rpi-tagd/README.md の nmcli の例を見る。

set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
RPI_DIR=$(cd "$HERE/.." && pwd)
# shellcheck source=conf-lib.sh
. "$HERE/conf-lib.sh"

CONF=${CONF:-/etc/uwb-tagd.conf}
TEST=${UWB_SETUP_TEST:-0}
EXAMPLE=$RPI_DIR/uwb-tagd.conf.example

usage() {
    cat <<'EOF'
Usage: sudo setup.sh [options]

Sets up this Raspberry Pi so that uwb-tagd starts at boot. Safe to run again.

Options:
  --node-type tag|ref   Tag or reference node (default: tag)
  --node-id N           0-255 (tags 1-10, reference node 100; default: 1)
  --server HOST         positioning server address (default: the example's 192.168.10.2, set the real one)
  --port N              positioning server UDP port (default: 47100)
  --gpio-chip PATH      GPIO device (default: detected, else /dev/gpiochip0; Pi 5 may need /dev/gpiochip4)
  --no-start            enable only; do not start now (it starts at the next boot)
  --dry-run             change nothing, only print what would be done (no root needed)
  -h, --help            show this help

An existing /etc/uwb-tagd.conf is never overwritten; the differences are shown instead.
To change the role or server later: sudo set-role.sh tag 3 [--server HOST] [--port N]
Wi-Fi is not configured here (see rpi-tagd/README.md).
EOF
}

die() {
    echo "ERROR: $*" >&2
    exit 1
}
say() { printf '%s\n' "$*"; }
step() { printf '\n== %s\n' "$*"; }
warn() { printf 'WARN: %s\n' "$*"; }

node_type=
node_id=
server=
port=
gpio_chip=
start=1
dry=0

while [ $# -gt 0 ]; do
    case $1 in
        --node-type | --node-id | --server | --port | --gpio-chip)
            [ $# -ge 2 ] || die "$1 needs a value"
            case $1 in
                --node-type) node_type=$2 ;;
                --node-id) node_id=$2 ;;
                --server) server=$2 ;;
                --port) port=$2 ;;
                --gpio-chip) gpio_chip=$2 ;;
            esac
            shift 2
            ;;
        --no-start) start=0; shift ;;
        --dry-run) dry=1; shift ;;
        -h | --help) usage; exit 0 ;;
        *) usage >&2; die "unknown option: $1" ;;
    esac
done

[ -z "$node_type" ] || valid_node_type "$node_type" || die "--node-type must be tag or ref (got '$node_type')"
[ -z "$node_id" ] || valid_int "$node_id" 0 255 || die "--node-id must be a number from 0 to 255 (got '$node_id')"
[ -z "$port" ] || valid_int "$port" 1 65535 || die "--port must be a number from 1 to 65535 (got '$port')"
[ -z "$server" ] || valid_host "$server" || die "--server must be a host name or IP address (got '$server')"
case $gpio_chip in
    '' | /dev/gpiochip[0-9]*) ;;
    *) die "--gpio-chip must look like /dev/gpiochipN (got '$gpio_chip')" ;;
esac
[ -z "$node_id" ] || node_id=$((10#$node_id))
[ -z "$port" ] || port=$((10#$port))

[ -f "$EXAMPLE" ] || die "$EXAMPLE not found (run this script from a full checkout of the repository)"
if [ "$dry" != 1 ] && [ "$TEST" != 1 ] && [ "$(id -u)" != 0 ]; then
    die "run as root: sudo $0 ... (or add --dry-run to only see what would be done)"
fi

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# 実行の仕方が 2 通りある:
#   dryable: --dry-run では表示だけ。試験モードでも実行する（ビルドなど、変更が作業フォルダの中だけのもの）
#   sysrun : システムを変えるもの。--dry-run では表示だけ、試験モードでは飛ばす
dryable() {
    if [ "$dry" = 1 ]; then echo "[dry-run] $*"; return 0; fi
    "$@"
}
sysrun() {
    if [ "$dry" = 1 ]; then echo "[dry-run] $*"; return 0; fi
    if [ "$TEST" = 1 ]; then echo "[test mode] skip: $*"; return 0; fi
    "$@"
}

NEED_REBOOT=0

# systemd が動いているか（コンテナや chroot では動いていない）
have_systemd() { command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; }

# ---- GPIO チップの判定（わかるときだけ。わからなければ例の値のまま。最後の設定の検査が誤りを教える） ----
detect_gpio_chip() {
    local line
    if command -v gpiodetect >/dev/null 2>&1; then
        # 例: "gpiochip4 [pinctrl-rp1] (54 lines)"
        line=$(gpiodetect 2>/dev/null | grep -E 'pinctrl-rp1|pinctrl-bcm2' | head -n 1 || true)
        if [ -n "$line" ]; then echo "/dev/${line%% *}"; return 0; fi
    fi
    # Pi 5 の古いカーネルでは、ヘッダの GPIO が /dev/gpiochip4 に出る
    if grep -qa 'Raspberry Pi 5' /proc/device-tree/model 2>/dev/null && [ -e /dev/gpiochip4 ]; then
        echo /dev/gpiochip4
        return 0
    fi
    return 1
}

# ---- 設定ファイルの案を作る（まず一時ファイルに。あとで、なければ作る・あれば差分を見せる） ----
prop=$tmp/proposed.conf
if [ -f "$CONF" ]; then
    conf_exists=1
    cp "$CONF" "$prop"
else
    conf_exists=0
    cp "$EXAMPLE" "$prop"
    [ -n "$gpio_chip" ] || gpio_chip=$(detect_gpio_chip || true)
fi
[ -z "$node_type" ] || conf_set "$prop" node_type "$node_type"
[ -z "$node_id" ] || conf_set "$prop" node_id "$node_id"
[ -z "$server" ] || conf_set "$prop" server_host "$server"
[ -z "$port" ] || conf_set "$prop" server_port "$port"
[ -z "$gpio_chip" ] || conf_set "$prop" gpio_chip "$gpio_chip"

# ---- 1. 依存 ----
step_deps() {
    step "1. Dependencies"
    if command -v gcc >/dev/null 2>&1 && command -v make >/dev/null 2>&1; then
        say "OK: gcc and make are installed"
        return 0
    fi
    if command -v apt-get >/dev/null 2>&1 || [ "$dry" = 1 ]; then
        sysrun apt-get update
        sysrun env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends build-essential
    elif [ "$TEST" = 1 ]; then
        say "[test mode] skip: install build-essential (gcc/make missing, no apt-get)"
    else
        die "gcc/make are missing and apt-get is not available. Install them, or build on another PC and use install-rpi.sh"
    fi
}

# ---- 2. SPI ----
boot_config() {
    local f
    if [ -n "${BOOT_CONFIG:-}" ]; then
        if [ -f "$BOOT_CONFIG" ]; then echo "$BOOT_CONFIG"; return 0; fi
        return 1
    fi
    for f in /boot/firmware/config.txt /boot/config.txt; do
        if [ -f "$f" ]; then echo "$f"; return 0; fi
    done
    return 1
}

# cfg_append FILE LINE: 末尾に 1 行足す。最後のセクションが [all] 以外なら、[all] を足してから（条件付きの節に入らないように）
cfg_append() {
    local f=$1 line=$2 last
    last=$(grep -E '^\[.*\]' "$f" | tail -n 1 || true)
    # tail で読むのは追記の前なので、同じファイルの読み書きでも問題ない
    # shellcheck disable=SC2094
    {
        [ -z "$(tail -c1 "$f")" ] || echo
        if [ -n "$last" ] && [ "$last" != "[all]" ]; then echo "[all]"; fi
        echo "$line"
    } >>"$f"
}

boot_backed_up=0
boot_backup() {
    [ "$boot_backed_up" = 0 ] || return 0
    cp -p "$1" "$1.bak-setup-$(date +%Y%m%d-%H%M%S)"
    boot_backed_up=1
}

step_spi() {
    step "2. SPI"
    local bc irq
    if ! bc=$(boot_config); then
        say "SKIP: no /boot/firmware/config.txt or /boot/config.txt (not a Raspberry Pi image?)"
        return 0
    fi
    say "boot config: $bc"

    if grep -qE '^[[:space:]]*dtparam=spi=(on|1|true|yes)[[:space:]]*$' "$bc"; then
        say "OK: dtparam=spi=on is already set"
    elif [ "$dry" = 1 ]; then
        say "[dry-run] enable SPI: raspi-config nonint do_spi 0 (or append dtparam=spi=on to $bc)"
    else
        boot_backup "$bc"
        if [ "$TEST" != 1 ] && command -v raspi-config >/dev/null 2>&1 && raspi-config nonint do_spi 0; then
            say "enabled SPI with raspi-config"
        else
            cfg_append "$bc" "dtparam=spi=on"
            say "appended dtparam=spi=on to $bc"
        fi
        NEED_REBOOT=1
    fi

    # IRQ が GPIO7（= SPI0 の CE1）のとき、CE1 をカーネルの SPI から外す overlay が要る（README の配線の表）
    irq=$(conf_get "$prop" pin_irq)
    if [ "$irq" = 7 ]; then
        if grep -qE '^[[:space:]]*dtoverlay=spi0-1cs([,[:space:]]|$)' "$bc"; then
            say "OK: dtoverlay=spi0-1cs is already set (frees GPIO7 = IRQ)"
        elif grep -qE '^[[:space:]]*dtoverlay=spi0-' "$bc"; then
            warn "another spi0 overlay is set in $bc; pin_irq = 7 needs dtoverlay=spi0-1cs. Check it by hand."
        elif [ "$dry" = 1 ]; then
            say "[dry-run] append dtoverlay=spi0-1cs to $bc (frees GPIO7 = IRQ)"
        else
            boot_backup "$bc"
            cfg_append "$bc" "dtoverlay=spi0-1cs"
            say "appended dtoverlay=spi0-1cs to $bc"
            NEED_REBOOT=1
        fi
    fi
}

# ---- 3. ビルド ----
step_build() {
    step "3. Build"
    local owner=
    if [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != root ]; then
        owner=$SUDO_USER # ビルドの成果物が root のものにならないように
    fi
    if [ -n "$owner" ]; then
        dryable sudo -u "$owner" make -C "$RPI_DIR" all
    else
        dryable make -C "$RPI_DIR" all
    fi
}

# ---- 4. 設定ファイル ----
step_conf() {
    step "4. Config ($CONF)"
    if [ "$conf_exists" = 0 ]; then
        if [ "$dry" = 1 ]; then
            say "[dry-run] would create $CONF from $(basename "$EXAMPLE"): $(conf_summary "$prop")"
            diff -u --label example --label new "$EXAMPLE" "$prop" || true
        else
            mkdir -p "$(dirname "$CONF")"
            install -m 644 "$prop" "$CONF"
            say "created $CONF: $(conf_summary "$CONF")"
        fi
        [ -n "$server" ] || warn "server_host is the example's $(conf_get "$prop" server_host). Set the real server: sudo $HERE/set-role.sh $(conf_get "$prop" node_type) $(conf_get "$prop" node_id) --server HOST"
    elif cmp -s "$CONF" "$prop"; then
        say "OK: $CONF kept as is ($(conf_summary "$CONF"))"
    else
        say "$CONF already exists and is NOT overwritten. What your options would change:"
        diff -u --label current --label requested "$CONF" "$prop" || true
        say "-> to apply: sudo $HERE/set-role.sh tag|ref ID [--server HOST] [--port N], or edit the file"
    fi
}

# ---- 5. インストールと設定の検査 ----
conf_ok=0
step_install() {
    step "5. Install"
    if [ "$dry" != 1 ] && [ "$TEST" != 1 ] && ! have_systemd; then
        # make install は最後に systemctl daemon-reload を呼んで失敗するので、同じものを自分で入れる
        install -m 755 "$RPI_DIR/uwb-tagd" "$RPI_DIR/uwb-probe" /usr/local/bin/
        install -d /etc/systemd/system
        install -m 644 "$RPI_DIR/uwb-tagd.service" /etc/systemd/system/
        say "installed the programs and the unit file (systemd is not running here: no daemon-reload)"
    else
        sysrun make -C "$RPI_DIR" install
    fi
    local tagd=/usr/local/bin/uwb-tagd chk=$CONF
    [ -x "$tagd" ] || tagd=$RPI_DIR/uwb-tagd
    [ -f "$chk" ] || chk=$prop
    if [ ! -x "$tagd" ]; then
        say "SKIP: config check (uwb-tagd is not built yet)"
    elif "$tagd" -t -c "$chk" >"$tmp/check.txt" 2>&1; then
        conf_ok=1
        say "OK: config check passed (uwb-tagd -t)"
    else
        warn "config check failed (uwb-tagd -t -c $chk). Details:"
        sed 's/^/    /' "$tmp/check.txt"
        say "-> no UWB board / SPI yet? Fix the config or wiring, then: sudo systemctl restart uwb-tagd"
    fi
}

# ---- 6. systemd ----
step_service() {
    step "6. systemd"
    if [ "$dry" != 1 ] && [ "$TEST" != 1 ] && ! have_systemd; then
        say "SKIP: systemd is not running here (container?). On the Raspberry Pi: sudo systemctl enable --now uwb-tagd"
        return 0
    fi
    sysrun systemctl daemon-reload
    sysrun systemctl enable uwb-tagd
    if [ "$start" = 0 ]; then
        say "not starting now (--no-start). It starts at the next boot."
    elif [ "$conf_ok" = 0 ] && [ "$dry" != 1 ]; then
        warn "not starting: the config check did not pass (see step 5)"
    else
        sysrun systemctl restart uwb-tagd || warn "failed to start. Cause: journalctl -u uwb-tagd -n 30 --no-pager"
    fi
}

# ---- 7. 状態 ----
step_status() {
    step "7. Status"
    local statconf=$CONF spi probe out
    [ -f "$statconf" ] || statconf=$prop
    say "role:    $(conf_summary "$statconf")"
    spi=$(conf_get "$statconf" spi_dev)
    spi=${spi:-/dev/spidev0.0}
    if [ -e "$spi" ]; then
        say "SPI:     $spi found"
    else
        say "SPI:     $spi not found (SPI off until reboot, or not a Raspberry Pi)"
    fi

    probe=/usr/local/bin/uwb-probe
    [ -x "$probe" ] || probe=$RPI_DIR/uwb-probe
    if [ "$dry" = 1 ]; then
        say "[dry-run] $probe -c $CONF id"
    elif [ ! -x "$probe" ]; then
        say "uwb-probe: not built"
    elif out=$(timeout 15 "$probe" -c "$statconf" id 2>&1); then
        say "uwb-probe id: OK"
        printf '%s\n' "$out" | sed 's/^/    /'
    else
        warn "uwb-probe id failed (UWB board not connected or not powered yet?). This does not stop the setup."
        printf '%s\n' "$out" | tail -n 5 | sed 's/^/    /'
    fi

    if [ "$dry" != 1 ] && [ "$TEST" != 1 ] && have_systemd; then
        say "service: enabled=$(systemctl is-enabled uwb-tagd 2>&1 || true) active=$(systemctl is-active uwb-tagd 2>&1 || true)"
        say "log:     journalctl -u uwb-tagd -f"
    else
        say "service: (not checked)"
    fi
}

[ "$dry" != 1 ] || say "DRY RUN: nothing will be changed."
step_deps
step_spi
step_build
step_conf
step_install
step_service
step_status

echo
if [ "$NEED_REBOOT" = 1 ]; then
    say "REBOOT REQUIRED: the SPI setting in the boot config changes at the next boot -> sudo reboot"
    say "(the service is enabled and starts by itself after the reboot)"
fi
[ "$dry" != 1 ] || say "DRY RUN finished: nothing was changed."
say "Done."
