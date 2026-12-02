# shellcheck shell=bash
# uwb-tagd の設定ファイル（/etc/uwb-tagd.conf）を読み書きする関数。
# setup.sh と set-role.sh から `.` で読み込む（直接は実行しない）。
#
# 設定ファイルの書式は「key = value  # コメント」。値だけを書き換えて、コメントと並びはそのまま残す。
# 値の検査はここでは入口だけ（形が正しいか）。ピン・spidev など中身の検査は `uwb-tagd -t -c FILE` が行う。

# ---- 値の検査（正しければ 0 を返す） ----
valid_node_type() {
    case $1 in
        tag|ref) return 0 ;;
    esac
    return 1
}

# valid_int VALUE MIN MAX: 10 進の整数で、MIN〜MAX の範囲
valid_int() {
    case $1 in
        ''|*[!0-9]*) return 1 ;;
    esac
    [ "${#1}" -le 6 ] || return 1
    [ "$((10#$1))" -ge "$2" ] && [ "$((10#$1))" -le "$3" ]
}

# ホスト名・IPv4・IPv6 に使える文字だけ（空白・# ・引用符などは設定ファイルを壊すので不可）
valid_host() {
    case $1 in
        ''|*[!A-Za-z0-9._:-]*) return 1 ;;
    esac
    return 0
}

# conf_get FILE KEY: 値を表示する（なければ何も表示しない）
conf_get() {
    sed -nE "s/^[[:space:]]*${2}[[:space:]]*=[[:space:]]*([^#[:space:]]+).*/\1/p" "$1" | head -n 1
}

# conf_set FILE KEY VALUE: 値を書き換える。キーがなければ末尾に足す。書き換えたあとに読み直して確かめる
# VALUE は valid_* を通ったもの（| & \ を含まない）だけを渡すこと
conf_set() {
    local f=$1 k=$2 v=$3 t
    if grep -qE "^[[:space:]]*${k}[[:space:]]*=" "$f"; then
        t=$(mktemp)
        sed -E "s|^([[:space:]]*${k}[[:space:]]*=[[:space:]]*)[^#[:space:]]+|\1${v}|" "$f" >"$t"
        cat "$t" >"$f" # mv ではなく中身だけ入れ替える（所有者・権限をそのまま残す）
        rm -f "$t"
    else
        # 末尾に改行がなければ足してから追記する（tail で読むのは追記の前なので、同じファイルの読み書きでも問題ない）
        # shellcheck disable=SC2094
        { [ -z "$(tail -c1 "$f")" ] || echo; echo "$k = $v"; } >>"$f"
    fi
    [ "$(conf_get "$f" "$k")" = "$v" ] || {
        echo "ERROR: could not set $k in $f (is the value empty or the line odd?)" >&2
        return 1
    }
}

# conf_summary FILE: 一行の要約（役割・ID・送り先）
conf_summary() {
    printf 'node=%s/%s server=%s:%s' "$(conf_get "$1" node_type)" "$(conf_get "$1" node_id)" \
        "$(conf_get "$1" server_host)" "$(conf_get "$1" server_port)"
}
