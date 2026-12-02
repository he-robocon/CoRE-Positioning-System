#!/bin/bash
# Tag と基準点の切り替え（RPi は 1 台を兼用する）。設定ファイルの node_type / node_id を書き換えて、
# サービスを再起動する。必要なら送り先（server_host / server_port）も同時に変えられる。
#
# 使い方:
#   sudo ./set-role.sh tag 1                       # Tag 1 にする
#   sudo ./set-role.sh ref 100                     # 基準点にする
#   sudo ./set-role.sh tag 3 --server 192.168.10.2 --port 47100
#   sudo ./set-role.sh tag 3 --no-restart          # 書き換えるだけ
#
# 変わらないときは何もしない（再起動もしない）。変えるときは、古い設定を /etc/uwb-tagd.conf.bak-日時 に残す。
# 試験用の環境変数: CONF=設定ファイルの場所、UWB_SETUP_TEST=1（systemctl を呼ばない）

set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
RPI_DIR=$(cd "$HERE/.." && pwd)
# shellcheck source=conf-lib.sh
. "$HERE/conf-lib.sh"

CONF=${CONF:-/etc/uwb-tagd.conf}
TEST=${UWB_SETUP_TEST:-0}

usage() {
    cat <<'EOF'
Usage: sudo set-role.sh tag|ref NODE_ID [--server HOST] [--port N] [--no-restart]

Switches this Raspberry Pi between a tag (IDs 1-10) and the reference node (ID 100)
by editing /etc/uwb-tagd.conf, then restarts uwb-tagd.

  --server HOST   also change the positioning server address
  --port N        also change the positioning server UDP port
  --no-restart    only edit the file
  -h, --help      show this help
EOF
}

die() {
    echo "ERROR: $*" >&2
    exit 1
}
say() { printf '%s\n' "$*"; }
warn() { printf 'WARN: %s\n' "$*"; }

node_type=
node_id=
server=
port=
restart=1
npos=0

while [ $# -gt 0 ]; do
    case $1 in
        --server | --port)
            [ $# -ge 2 ] || die "$1 needs a value"
            if [ "$1" = --server ]; then server=$2; else port=$2; fi
            shift 2
            ;;
        --no-restart) restart=0; shift ;;
        -h | --help) usage; exit 0 ;;
        -*) usage >&2; die "unknown option: $1" ;;
        *)
            npos=$((npos + 1))
            case $npos in
                1) node_type=$1 ;;
                2) node_id=$1 ;;
                *) usage >&2; die "too many arguments: $1" ;;
            esac
            shift
            ;;
    esac
done

[ "$npos" = 2 ] || { usage >&2; die "give a role and an ID, e.g. 'set-role.sh tag 1'"; }
valid_node_type "$node_type" || die "role must be tag or ref (got '$node_type')"
valid_int "$node_id" 0 255 || die "NODE_ID must be a number from 0 to 255 (got '$node_id')"
node_id=$((10#$node_id))
[ -z "$port" ] || valid_int "$port" 1 65535 || die "--port must be a number from 1 to 65535 (got '$port')"
[ -z "$port" ] || port=$((10#$port))
[ -z "$server" ] || valid_host "$server" || die "--server must be a host name or IP address (got '$server')"

[ -f "$CONF" ] || die "$CONF not found. Run setup.sh first."
[ -w "$CONF" ] || die "cannot write $CONF (run with sudo)"

# 慣習からはずれていたら知らせる（設定としては通る）
if [ "$node_type" = tag ] && ! { [ "$node_id" -ge 1 ] && [ "$node_id" -le 10 ]; }; then
    warn "tag IDs are normally 1-10 (got $node_id)"
fi
if [ "$node_type" = ref ] && [ "$node_id" != 100 ]; then
    warn "the reference node ID is normally 100 (got $node_id)"
fi

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
new=$tmp/new.conf
cp "$CONF" "$new"
conf_set "$new" node_type "$node_type"
conf_set "$new" node_id "$node_id"
[ -z "$server" ] || conf_set "$new" server_host "$server"
[ -z "$port" ] || conf_set "$new" server_port "$port"

if cmp -s "$CONF" "$new"; then
    say "unchanged: already $(conf_summary "$CONF")"
    exit 0
fi

before=$(conf_summary "$CONF")
bak="$CONF.bak-$(date +%Y%m%d-%H%M%S)"
cp -p "$CONF" "$bak"
cat "$new" >"$CONF"
say "changed: $before"
say "      -> $(conf_summary "$CONF")"
say "old config saved as $bak"

[ "$restart" = 1 ] || { say "not restarting (--no-restart)"; exit 0; }
if [ "$TEST" = 1 ]; then
    say "[test mode] skip: systemctl restart uwb-tagd"
    exit 0
fi
if ! command -v systemctl >/dev/null 2>&1 || [ ! -d /run/systemd/system ]; then
    say "systemd is not running here; restart uwb-tagd yourself"
    exit 0
fi
if ! systemctl is-enabled --quiet uwb-tagd 2>/dev/null && ! systemctl is-active --quiet uwb-tagd 2>/dev/null; then
    say "uwb-tagd service is not installed; run setup.sh first"
    exit 0
fi

tagd=/usr/local/bin/uwb-tagd
[ -x "$tagd" ] || tagd=$RPI_DIR/uwb-tagd
if [ -x "$tagd" ] && ! "$tagd" -t -c "$CONF" >"$tmp/check.txt" 2>&1; then
    warn "config check failed, so uwb-tagd was NOT restarted:"
    sed 's/^/    /' "$tmp/check.txt"
    exit 0
fi
systemctl restart uwb-tagd || warn "failed to restart. Cause: journalctl -u uwb-tagd -n 30 --no-pager"
say "restarted uwb-tagd"
