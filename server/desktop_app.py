#!/usr/bin/env python3
"""測位サーバのデスクトップアプリ。

端末もブラウザも開かずに、専用のウィンドウでダッシュボードを使う。
  1. live_server.py を裏で起動する（すでに同じポートで動いていれば、それにつなぐだけ）
  2. サーバが答えるようになったら、ウィンドウでダッシュボードを開く
  3. ウィンドウを閉じたら、自分で起動したサーバを止める（つないだだけのサーバは止めない）

ウィンドウは WebKitGTK（python3-gi と gir1.2-webkit2-4.1。Ubuntu なら最初から入っている）。
使えないときは、Chrome / Chromium のアプリモード（アドレスバーなしのウィンドウ）で開く。

使い方（start-server.sh と同じ印）:
  ./desktop_app.py                          # 既定の設定でライブ受信
  ./desktop_app.py -c ../fieldtest/desk_server.yaml
  ./desktop_app.py -r ../simulator/out/raw.log    # 保存したログを再生
  ./desktop_app.py -p 8081 -u 47101         # HTTP・UDP のポートを変える
  ./desktop_app.py -- --speed 2 --loop      # -- のあとは live_server.py にそのまま渡す
  ./desktop_app.py --browser                # WebKitGTK を使わず、Chrome のアプリモードで開く
  ./desktop_app.py --check                  # ウィンドウを出さずに、起動して答えるかだけ確かめて終わる（試験用）

サーバの出力は logs/desktop_server.log に残す（端末がないので）。
"""
import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
TITLE = "CoRE Positioning"
ICON_FILE = os.path.join(HERE, "web", "app-icon.png")      # 作り直すのは make_icon.py
ICON = "network-wireless"                                   # ファイルが無いときのテーマのアイコン
APP_ID = "core-positioning-setup"      # ウィンドウの識別名。CoRE-Positioning-Aggregator の desktop_app.py（core-positioning-system）と分ける（両方のアイコンを並べても混ざらないように）
LOG_DIR = os.path.join(HERE, "logs")
SERVER_LOG = os.path.join(LOG_DIR, "desktop_server.log")


def set_icon(window):
    """ウィンドウのアイコン。専用の画像があればそれ、無ければテーマのアイコン。"""
    try:
        if os.path.isfile(ICON_FILE):
            window.set_icon_from_file(ICON_FILE)
            return
    except Exception:
        pass
    window.set_icon_name(ICON)


# ---------- 画面に出すメッセージ（端末がないので、ダイアログで知らせる） ----------

def show_error(msg):
    print("error:", msg, file=sys.stderr, flush=True)
    if os.environ.get("UWB_DESKTOP_NO_DIALOG"):
        return
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk
        if not Gtk.init_check()[0]:
            raise RuntimeError("no display")
        d = Gtk.MessageDialog(message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.CLOSE, text=TITLE)
        d.format_secondary_text(msg)
        set_icon(d)
        d.run()
        d.destroy()
        return
    except Exception:
        pass
    for cmd in (["zenity", "--error", "--title", TITLE, "--no-markup", "--text", msg],
                ["notify-send", TITLE, msg]):
        if shutil.which(cmd[0]):
            subprocess.call(cmd, stderr=subprocess.DEVNULL)
            return


def tail(path, n=12):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-n:]).strip()
    except OSError:
        return ""


# ---------- サーバの起動と停止 ----------

def server_answers(port):
    """同じ HTTP ポートで、このサーバが答えるか。"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=2) as r:
            json.load(r)
        return True
    except (OSError, ValueError):
        return False


def port_free(kind, port):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM if kind == "udp" else socket.SOCK_STREAM)
    if kind == "tcp":
        # 閉じたばかりの接続の残り（TIME_WAIT）を「使用中」と見間違えない。サーバ本体も同じ設定で開く
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("0.0.0.0", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def check_environment(args):
    """起動前に、起動できない理由を日本語でなく画面向けの英語で返す（なければ None）。"""
    try:
        import numpy, yaml  # noqa: F401
    except ImportError:
        return "numpy / PyYAML are not installed.\nRun: pip install numpy pyyaml"
    if args.config and not os.path.isfile(args.config):
        return f"Config file not found:\n{args.config}"
    if args.replay and not os.path.isfile(args.replay):
        return f"Replay log not found:\n{args.replay}"
    if not port_free("tcp", args.http_port):
        return (f"TCP port {args.http_port} is used by something else.\n"
                f"Stop it, or start with a different port (-p).")
    if not args.replay and not port_free("udp", args.udp_port):
        return (f"UDP port {args.udp_port} is used by something else.\n"
                f"Stop it, or start with a different port (-u).")
    return None


def start_server(args):
    os.makedirs(LOG_DIR, exist_ok=True)
    cmd = [sys.executable, os.path.join(HERE, "live_server.py"),
           "--http-port", str(args.http_port), "--udp-port", str(args.udp_port)]
    if args.config:
        cmd += ["--config", os.path.abspath(args.config)]
    if args.replay:
        cmd += ["--replay", os.path.abspath(args.replay)]
    cmd += args.extra
    log = open(SERVER_LOG, "w", encoding="utf-8")
    log.write("$ " + " ".join(cmd) + "\n")
    log.flush()
    # 別のプロセスグループにする（端末の Ctrl+C がサーバに直接届かず、止める順番をこちらで決められる）
    proc = subprocess.Popen(cmd, cwd=HERE, stdout=log, stderr=subprocess.STDOUT,
                            env={**os.environ, "PYTHONUNBUFFERED": "1"}, start_new_session=True)
    return proc


def wait_for_server(proc, port, timeout=15.0):
    """答えるまで待つ。途中でサーバが終わったら False。"""
    end = time.time() + timeout
    while time.time() < end:
        if proc.poll() is not None:
            return False
        if server_answers(port):
            return True
        time.sleep(0.2)
    return False


def stop_server(proc):
    """SIGINT（Ctrl+C と同じ）で止める。ログのファイルを閉じてから終わらせるため。"""
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGINT)
        proc.wait(timeout=5)
    except (subprocess.TimeoutExpired, ProcessLookupError, PermissionError):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        proc.wait()


# ---------- ウィンドウ（WebKitGTK） ----------

def run_webkit_window(url, port):
    """ウィンドウを開き、閉じるまで戻らない。使えなければ None、使えて閉じたら True。"""
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        gi.require_version("WebKit2", "4.1")
        from gi.repository import Gdk, GLib, Gtk, WebKit2
        if not Gtk.init_check()[0]:
            return None
    except (ImportError, ValueError):
        return None

    GLib.set_prgname(APP_ID)
    GLib.set_application_name(TITLE)
    win = Gtk.Window(title=TITLE)
    set_icon(win)
    win.set_default_size(1440, 900)
    win.connect("destroy", Gtk.main_quit)

    settings = WebKit2.Settings()
    settings.set_property("enable-developer-extras", bool(os.environ.get("UWB_DESKTOP_DEVTOOLS")))
    ctx = WebKit2.WebContext.get_default()
    view = WebKit2.WebView.new_with_context(ctx)
    view.set_settings(settings)
    win.add(view)

    # タイトルはページのもの（UWB POSITIONING など）に合わせる
    def on_title(v, _p):
        t = v.get_title()
        win.set_title(f"{t} - {TITLE}" if t else TITLE)
    view.connect("notify::title", on_title)

    # 自分のサーバのページだけウィンドウの中で開く。外のリンクは普段のブラウザに任せる
    def own(uri):
        return uri.startswith((f"http://localhost:{port}/", f"http://127.0.0.1:{port}/", "blob:", "about:"))

    def on_decide(v, decision, dtype):
        if dtype in (WebKit2.PolicyDecisionType.NAVIGATION_ACTION, WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION):
            uri = decision.get_navigation_action().get_request().get_uri()
            if not own(uri):
                Gtk.show_uri_on_window(win, uri, Gdk.CURRENT_TIME)
                decision.ignore()
                return True
            if dtype == WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION:
                decision.ignore()          # 新しいウィンドウは作らず、同じウィンドウで開く
                v.load_uri(uri)
                return True
        return False
    view.connect("decide-policy", on_decide)

    # confirm()（設定を消す前の確認など）。これがないと確認が出ずに「いいえ」扱いになる
    def on_dialog(v, dlg):
        dtype = dlg.get_dialog_type()
        T = WebKit2.ScriptDialogType
        kind = Gtk.MessageType.QUESTION if dtype == T.CONFIRM else Gtk.MessageType.INFO
        buttons = Gtk.ButtonsType.OK_CANCEL if dtype in (T.CONFIRM, T.PROMPT, T.BEFORE_UNLOAD_CONFIRM) else Gtk.ButtonsType.OK
        d = Gtk.MessageDialog(transient_for=win, modal=True, message_type=kind, buttons=buttons,
                              text=dlg.get_message())
        d.set_title(TITLE)
        d.set_name("script-dialog")
        entry = None
        if dtype == T.PROMPT:
            entry = Gtk.Entry(text=dlg.prompt_get_default_text() or "")
            entry.set_activates_default(True)
            d.get_message_area().pack_start(entry, False, False, 0)
            d.set_default_response(Gtk.ResponseType.OK)
            d.show_all()
        ok = d.run() == Gtk.ResponseType.OK
        if dtype in (T.CONFIRM, T.BEFORE_UNLOAD_CONFIRM):
            dlg.confirm_set_confirmed(ok)
        elif dtype == T.PROMPT:
            dlg.prompt_set_text(entry.get_text() if ok else None)
        d.destroy()
        return True
    view.connect("script-dialog", on_dialog)

    # CSV などの保存（ダウンロードフォルダに入れて、ウィンドウのタイトルで知らせる）
    def on_download(c, dl):
        def decide(d, suggested):
            folder = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD) or os.path.expanduser("~")
            stem, ext = os.path.splitext(suggested or "download")
            path, n = os.path.join(folder, stem + ext), 1
            while os.path.exists(path):
                path = os.path.join(folder, f"{stem} ({n}){ext}")
                n += 1
            d.set_destination("file://" + path)
            d.connect("finished", lambda _d: win.set_title(f"Saved: {path}"))
            return True
        dl.connect("decide-destination", decide)
        dl.connect("failed", lambda _d, err: win.set_title(f"Download failed: {err.message}"))
    ctx.connect("download-started", on_download)

    # キー操作: 再読み込み・戻る/進む・拡大縮小・全画面・終了
    def on_key(_w, ev):
        ctrl = bool(ev.state & Gdk.ModifierType.CONTROL_MASK)
        alt = bool(ev.state & Gdk.ModifierType.MOD1_MASK)
        k = ev.keyval
        if k == Gdk.KEY_F5 or (ctrl and k in (Gdk.KEY_r, Gdk.KEY_R)):
            view.reload()
        elif alt and k == Gdk.KEY_Left:
            view.go_back()
        elif alt and k == Gdk.KEY_Right:
            view.go_forward()
        elif ctrl and k in (Gdk.KEY_plus, Gdk.KEY_equal, Gdk.KEY_KP_Add):
            view.set_zoom_level(min(view.get_zoom_level() + 0.1, 3.0))
        elif ctrl and k in (Gdk.KEY_minus, Gdk.KEY_KP_Subtract):
            view.set_zoom_level(max(view.get_zoom_level() - 0.1, 0.3))
        elif ctrl and k in (Gdk.KEY_0, Gdk.KEY_KP_0):
            view.set_zoom_level(1.0)
        elif k == Gdk.KEY_F11:
            win.unfullscreen() if win.get_window().get_state() & Gdk.WindowState.FULLSCREEN else win.fullscreen()
        elif ctrl and k in (Gdk.KEY_q, Gdk.KEY_Q, Gdk.KEY_w, Gdk.KEY_W):
            win.close()
        else:
            return False
        return True
    win.connect("key-press-event", on_key)

    # Ctrl+C（端末から起動したとき）と終了シグナルでも、きれいに閉じる
    for sig in (signal.SIGINT, signal.SIGTERM):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, lambda: (win.close(), False)[1])

    hook = os.environ.get("UWB_DESKTOP_TEST_HOOK")      # 試験用: 指定した Python ファイルを、開いたあとに実行する
    view.load_uri(url)
    win.show_all()
    if hook:
        ns = {"win": win, "view": view, "Gtk": Gtk, "GLib": GLib, "Gdk": Gdk}
        with open(hook, encoding="utf-8") as f:
            exec(compile(f.read(), hook, "exec"), ns)
    Gtk.main()
    return True


# ---------- ウィンドウ（Chrome のアプリモード。WebKitGTK が使えないときの代わり） ----------

def find_chrome():
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"):
        p = shutil.which(name)
        if p:
            return p
    return None


def run_chrome_window(url):
    chrome = find_chrome()
    if not chrome:
        return None
    profile = os.path.join(os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), APP_ID, "chrome-profile")
    os.makedirs(profile, exist_ok=True)
    # 専用のプロフィールで別プロセスにするので、ウィンドウを閉じるとこのコマンドが終わる
    subprocess.call([chrome, f"--app={url}", f"--user-data-dir={profile}", "--no-first-run",
                     "--no-default-browser-check", "--window-size=1440,900", f"--class={APP_ID}"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


# ---------- 本体 ----------

def parse_args(argv):
    ap = argparse.ArgumentParser(description="CoRE positioning server as a desktop app",
                                 usage="desktop_app.py [-c CONFIG] [-r LOG] [-p HTTP] [-u UDP] [--browser] [--check] [-- live_server args]")
    ap.add_argument("-c", "--config", help="server config yaml (default: live_server.py's default)")
    ap.add_argument("-r", "--replay", help="replay a saved raw log instead of receiving UDP")
    ap.add_argument("-p", "--http-port", type=int, default=8080)
    ap.add_argument("-u", "--udp-port", type=int, default=47100)
    ap.add_argument("--browser", action="store_true", help="open in a Chrome app window instead of WebKitGTK")
    ap.add_argument("--check", action="store_true", help="start, confirm it answers, then stop (no window)")
    args, extra = ap.parse_known_args(argv)
    args.extra = [a for a in extra if a != "--"]
    return args


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    url = f"http://localhost:{args.http_port}/"
    # 終了シグナル（ログアウト・kill など）でも、finally でサーバを止められるようにする
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: sys.exit(1))

    proc = None
    try:             # サーバの起動待ちの最中に終了シグナルが来ても、起動したサーバを残さないよう、起動から try の中に入れる
        if server_answers(args.http_port):
            print(f"server already running, attaching: {url}", flush=True)
        else:
            problem = check_environment(args)
            if problem:
                show_error(problem)
                return 1
            proc = start_server(args)
            if not wait_for_server(proc, args.http_port):
                why = "The server exited on startup." if proc.poll() is not None else "The server did not answer within 15 s."
                stop_server(proc)
                show_error(f"{why}\n\n{tail(SERVER_LOG)}\n\n(full log: {SERVER_LOG})")
                return 1
            print(f"server started (pid {proc.pid}): {url}", flush=True)

        if args.check:
            ok = server_answers(args.http_port)
            print("check:", "OK" if ok else "NG", flush=True)
            return 0 if ok else 1
        opened = None
        if not args.browser:
            opened = run_webkit_window(url, args.http_port)
        if opened is None:
            opened = run_chrome_window(url)
        if opened is None:
            show_error("No window toolkit found.\nInstall python3-gi and gir1.2-webkit2-4.1, or Google Chrome / Chromium.")
            return 1
        # サーバが勝手に終わってウィンドウだけ残る、ということがないようにする（閉じたあと、終わっていたら知らせる）
        if proc is not None and proc.poll() not in (None, 0, -signal.SIGINT):
            show_error(f"The server stopped unexpectedly (code {proc.returncode}).\n\n{tail(SERVER_LOG)}\n\n(full log: {SERVER_LOG})")
            return 1
        return 0
    finally:
        stop_server(proc)


if __name__ == "__main__":
    rc = main()
    # サーバの停止は main() の中で済んでいる。WebKitGTK は Python の終了処理で後片付けをすると
    # 落ちること（コード 139）があるので、出力を流してから、後片付けを飛ばして終わる
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(rc)
