"""desktop_app.py の実ウィンドウの試験用フック（test_desktop.sh から UWB_DESKTOP_TEST_HOOK で渡される）。

ウィンドウが開いたあとに実行され、次を確かめて、結果を $HOOK_RESULT のファイルに書いてウィンドウを閉じる:
  1. ダッシュボードが表示され、サーバの状態が来ている（タイトル・モード表示）
  2. confirm() のダイアログが出て、OK で true が返る
  3. blob のダウンロード（CSV の保存）が、ダウンロードフォルダ（$HOOK_DOWNLOAD_DIR）に入る
"""
import json
import os

from gi.repository import GLib, Gtk

RESULT = os.environ["HOOK_RESULT"]
DL_DIR = os.environ["HOOK_DOWNLOAD_DIR"]
res = {}


def finish():
    res["download_files"] = sorted(os.listdir(DL_DIR))
    with open(RESULT, "w", encoding="utf-8") as f:
        json.dump(res, f)
    win.close()
    return False


def js(code, cb):
    def done(v, r):
        try:
            cb(v.run_javascript_finish(r).get_js_value().to_string())
        except Exception as e:                    # noqa: BLE001
            cb("ERR " + str(e))
    view.run_javascript(code, None, done)


def step_state():
    # ダッシュボードの描画とサーバとのつながり（再生モードの表示は /api/state から来る）
    js("JSON.stringify({title: document.title, mode: document.getElementById('mode').textContent})",
       lambda v: (res.__setitem__("state", v), GLib.timeout_add(100, step_confirm)))
    return False


def step_confirm():
    def press_ok():                               # confirm() は同期なので、ダイアログに OK を押す役を先に仕掛ける
        for w in Gtk.Window.list_toplevels():
            if w.get_name() == "script-dialog" and w.get_visible():
                res["dialog_seen"] = True
                w.response(Gtk.ResponseType.OK)
                return False
        return True
    GLib.timeout_add(200, press_ok)
    js("String(confirm('test?'))", lambda v: (res.__setitem__("confirm", v), GLib.timeout_add(100, step_download)))
    return False


def step_download():
    js("(()=>{const b=new Blob(['a,b\\n1,2\\n'],{type:'text/csv'});const a=document.createElement('a');"
       "a.href=URL.createObjectURL(b);a.download='test_points.csv';a.click();return 'clicked'})()",
       lambda v: GLib.timeout_add(1500, finish))
    return False


GLib.timeout_add(4000, step_state)
