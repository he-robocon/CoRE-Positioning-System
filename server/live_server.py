#!/usr/bin/env python3
"""リアルタイム測位サーバ ＋ Web ダッシュボード

Tag・基準点（uwb-tagd）からの UDP 報告を受け取り、その場で位置を計算して、
ブラウザのダッシュボードに表示する。受け取った生データはそのままログに保存する
（simulator/run_sim.py --replay / --calibrate でそのまま使える形式）。

  python3 live_server.py                                   # UDP 47100 で受信、http://localhost:8080
  python3 live_server.py --replay ../simulator/out/raw.log # 保存したログを実時間で再生（実機なしの確認用）
  python3 live_server.py --replay raw.log --speed 2 --loop
  python3 live_server.py --replay raw.log --start 325 --http-port 8081 --bias-file logs/bias.json
      # 325 秒目から再生（ライブのサーバとは別のポート）。補正値は読み込むだけ（再生では保存しない）

基準点補正の値（基準点の RPi から学習するペアごとのバイアス）は、--bias-file（既定 logs/bias.json）に
5 秒ごとに保存し、起動時に読み込む。基準点の RPi が止まっても、サーバを起動し直しても、学習した値で
補正を続ける。保存したときの Anchor 座標・基準点の位置が設定と違えば読み込まない。

API:
  GET  /             ダッシュボード
  GET  /api/state    いまの状態（JSON）。ほかのツール（自動審判など）からも使える
  GET  /events       状態を 5Hz で流す（Server-Sent Events）
  POST /api/reset_baseline   Anchor 移動検知の基準を取り直す
  POST /api/reset_bias       基準点補正の値（ペアごとのバイアス）を消す。Anchor か基準点を置き直したあとに使う
  POST /api/field    {"w": 2.0, "h": 1.3}  ダッシュボードの図の大きさ [m] を変える（表示だけ。起動し直すと設定の field に戻る）
  POST /api/league   {"league": "core-1"}  リーグ（CoRE-1 / CoRE-2）を切り替える（Content-Type: application/json が必要）。
                     フィールドの形・Anchor・基準点・Tag の一覧・校正・基準点バイアスがそのリーグのものになり、測位の状態は作り直す。
                     起動時のリーグは --league、なければ server.yaml の league、なければ simulator/config/leagues.yaml の default
  POST /api/dummy    {"on": true}  ダミー（動くロボットの偽の位置）を入れる・切る。**何も接続されていない（Anchor・Tag・基準点からの報告が 3 秒ない）ときだけ**入れられる
                     （本物のデータが来ているときは 409。ダミーの途中で本物が来たら自動で切れる）。モードは DUMMY になり、配信の mode も DUMMY
  GET  /api/tags     Tag・基準点ノードの台帳（取得元の IP・ポート・初めて見た時刻・報告の数・高さ・状態）。設定にない Tag（未登録）も出る
  POST /api/marker   {"label": "P1"}  試験の区切り（マーカー）を記録する。ログと同じ時刻で
                     <ログ名>.markers.jsonl に保存し、fieldtest/evaluate_points.py が区間分けに使う

校正ページ（管理者画面）:
  GET  /calibration  ページ（ANCHORS / REFERENCE / TAGS / STATIC POINTS / DEBUG の 5 タブ）
  GET  /api/calib    校正の状態（Anchor 間の DS-TWR・アンテナ遅延・座標の解・基準点バイアス・静止点の結果）
  GET  /api/debug    デバッグ用の内部状態（カウンタ・ノード・EKF・リンク・設定・イベント）
  POST /api/calib/<操作>   JSON を送る（Content-Type: application/json が必要）。操作の一覧は calib_action()

Tag の高さ（アンテナの床からの高さ）・ロボット名は校正ページの Tag タブから入れる（POST /api/calib/tags）。設定にない Tag も、ここで高さを入れると測位が始まる。
校正の設定（今のアンテナ遅延・校正した Anchor 座標・測定点・Tag の高さ）は --calib-file（既定 logs/calibration.json）に保存し、
起動時に読み込む。Anchor 座標は校正ページの地図・表で手で指定もできる（set_positions）。校正した・指定した座標が保存されていれば、設定ファイルの座標の代わりに使う。
"""
from __future__ import annotations

import argparse
import collections
import copy
import json
import math
import os
import re
import socket
import subprocess
import sys
import threading
import traceback
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "simulator"))
sys.path.insert(0, HERE)
from uwbsim import protocol as P  # noqa: E402
from uwbsim.server import Server  # noqa: E402
from uwbsim import observation as OBS  # noqa: E402
from uwbsim import selfcal as SC  # noqa: E402
from uwbsim import field as FIELD  # noqa: E402
from uwbsim import league as LG  # noqa: E402
from uwbsim.heading import HeadingEstimator  # noqa: E402
import calibration as C  # noqa: E402
import publish as PUB  # noqa: E402
import aref_status as ARS  # noqa: E402
from signal_map import SignalMap  # noqa: E402
import matches as MT  # noqa: E402
import shutil  # noqa: E402
import urllib.parse  # noqa: E402
import registry as REG  # noqa: E402
from dummy import DummyFrames  # noqa: E402
import venue_link as VL  # noqa: E402

WEB = os.path.join(HERE, "web")
SUPERFRAME_HZ = 20.0
IDLE_RADIUS_M = 0.5        # 試合開始後、この距離より動かなければ「同じ場所に停滞」とみなす（位置のゆれより十分大きく）


DUMMY_IDLE_S = 3.0        # 報告が来なくなってから、この秒数たてば「何も接続されていない」とみなしてダミーを入れられる


class DummyUnavailable(ValueError):
    """本物のデータが来ているので、ダミーは入れられない"""


def team_of(name: str) -> str:
    n = (name or "").lower()
    if "赤" in n or "red" in n:  # ja: チームの色の判定に使うデータ
        return "red"
    if "青" in n or "blue" in n:  # ja: チームの色の判定に使うデータ
        return "blue"
    return "neutral"


def ip_status(expected, info) -> str:
    """取得元 IP の予定と、実際の取得元の突き合わせ。none = 予定なし、waiting = 予定はあるがまだ報告が来ていない、
    match = 予定の IP から（だけ）来ている、mismatch = 予定と違う IP からも（または、だけ）来ている"""
    if not expected:
        return "none"
    if not info or not info.get("ip"):
        return "waiting"
    recent = [s["ip"] for s in info["sources"] if s["age"] <= REG.CONFLICT_S]
    return "match" if info["ip"] == expected and all(ip == expected for ip in recent) else "mismatch"


class Live:
    def __init__(self, cfg: dict, log_dir: str | None, mode: str, bias_file: str | None = None,
                 bias_readonly: bool = False, calib_file: str | None = None, calib_readonly: bool = False,
                 league: str | None = None, aref_status: str | None = None):
        self.aref_status = aref_status        # 橋渡しの状態ファイル（--aref-status。審判システムの生存の表示用。なければ表示しない）
        self.pub = None                      # 配信（publish.Publisher）。main() が作る。なければ /ws・/api/robots は 503
        self.cfg_base = copy.deepcopy(cfg)   # server.yaml の設定（リーグの override を当てる前）。リーグを切り替えるたびにこれに当て直す
        self.leagues = LG.load()             # リーグ（CoRE-1 / CoRE-2）ごとの違い（simulator/config/leagues.yaml）
        self.mode = mode
        self.lock = threading.Lock()
        self.events = collections.deque(maxlen=200)      # (時刻の文字列, 内容)。デバッグ画面に出す
        self.static = C.StaticCheck()
        self.points_file = None
        self.venue = VL.VenueLink()                   # 会場シミュレータ（CoRE-Venue-Sim）から届いた配置の案と、その起動（docs/VENUE_LINK.md）
        self.registry = REG.NodeRegistry()            # 報告してきたノードの取得元（IP・ポート）。リーグを切り替えても、同じ RPi なので持ち続ける
        self._conflict_noted: dict[tuple, float] = {}   # ノードごとの「別の IP からも来ている」を最後にイベントに出した時刻（出しすぎない）
        self._wall = (0, "")
        self.collector = SC.EpochCollector()          # 自己校正の観測。Server を作り直しても持ち続ける（Anchor の座標に依存しない値のため）
        self.autocal_result = None
        self.t0 = time.monotonic()
        self.bytes = 0
        self.packets = 0
        self.hist = collections.deque(maxlen=20)        # (t, 集計) 直近の履歴（レート計算用）
        self.trails = collections.defaultdict(lambda: collections.deque(maxlen=15))   # 約3秒分
        self.idle_ref = {}     # Tag ごとの停滞の基準 (x, y, 基準にした時刻)。試合中だけ使う（試合が終わると消す）
        self.out_count = collections.Counter()           # Tag ごとの出力数（累計）
        # 向き（進行方向）と速度: 出力の位置から求める（uwbsim/heading.py）。Tag ごとの推定器と、最新の値
        self.heading_est: dict[int, HeadingEstimator] = {}
        self.heading_now: dict[int, dict] = {}
        self.ip_filter = False                           # true なら、予定の IP から来た Tag の報告だけを使う（校正ページ。リーグごとに保存）
        self.ip_rejected = 0                             # IP フィルタで使わなかった報告の数
        self.dummy_since = (0.0, "")                     # ダミーを入れた時刻（サーバ起動からの秒, 時計の文字列）
        self.dummy_on = False                            # ダミー（動くロボットの偽の位置）を出しているか。何も接続されていないときだけ入れられる
        self.feed_errors = 0                             # 処理に失敗した報告の数（生ログには残っている）
        self.log = None
        self.log_name = ""
        self.markers = []                                # [(server_t, label)]
        self.marker_file = None
        self.points_file = None
        self.events_file = None
        if log_dir:
            os.makedirs(log_dir, exist_ok=True)
            self.log_name = time.strftime("raw_%Y%m%d_%H%M%S.log")
            self.log = open(os.path.join(log_dir, self.log_name), "wb")
            self.marker_file = open(os.path.join(log_dir, self.log_name + ".markers.jsonl"), "a", encoding="utf-8")
            self.points_file = open(os.path.join(log_dir, self.log_name + ".points.jsonl"), "a", encoding="utf-8")
            self.events_file = open(os.path.join(log_dir, self.log_name + ".events.jsonl"), "a", encoding="utf-8")
        # 試合の区間の記録（生ログは起動から常に取り、そのどこが試合かの索引と、試合ごとの切り出し・レポート。matches.py）。ログ再生のサーバでは何もしない
        self.matches = MT.MatchRecorder(os.path.join(log_dir, "matches") if log_dir else None, self.log.name if self.log else None,
                                        self.now, lambda: self.log.tell() if self.log else 0, self.flush_logs, lambda: self.league, self._tag_name)
        self.log_dir = log_dir
        self.config_path = None                           # 起動に使った設定ファイル（main が入れる。試合の再生のサーバを起こすのに使う）
        self.replays: list = []                           # 試合の再生のために起こしたサーバ（subprocess.Popen）
        self._disk = (0.0, None)                          # (測った時刻, 空き容量)
        # 校正・基準点補正の値の保存先（リーグごとに別のファイル。既定のリーグは今までと同じ名前: uwbsim/league.py の derived_path）
        self.calib_base, self.calib_readonly = calib_file, calib_readonly
        self.bias_base = bias_file
        self.bias_readonly = bias_readonly   # 再生のときは読み込むだけで、保存しない
        self._setup_league(LG.pick(self.leagues, league, self.cfg_base.get("league")))

    # ---- リーグ（CoRE-1 / CoRE-2）----
    def _setup_league(self, name: str, store: "C.CalibStore | None" = None):
        """リーグ name の設定で、設定・校正の保存先・測位（Server）・フィールドの形・基準点バイアスを用意する。
        起動時と switch_league・設定の読み込みから呼ぶ（lock を持っている）。store を渡すと、ファイルを読む代わりにそれを使う（設定の読み込み）"""
        self.league = name
        self.cfg = LG.apply(self.cfg_base, self.leagues, name)   # 校正で Anchor 座標を変えるので、元の設定は触らない
        self.cfg_anchors0 = copy.deepcopy(self.cfg["anchors"])      # 設定ファイルの座標（上書きを戻すときに使う）
        self.cfg_refs0 = self._cfg_refs()                           # 設定ファイルの基準点（同上）
        # 校正ページの設定。校正した Anchor 座標が保存されていれば、設定ファイルの座標の代わりに使う
        calib_file = LG.derived_path(self.calib_base, name, self.leagues)
        if store is None:
            self.store = C.CalibStore(calib_file, self.calib_readonly)
            self.store.load()
        else:
            self.store = store
        anchor_set_used = False
        if self.store.anchor_set:
            # 設定ページで台数・ID を変えている: その組にする。座標は 保存した値 → 設定ファイルの値 の順。どちらにもない id は捨てる
            base = {a["id"]: list(a["pos"]) for a in self.cfg["anchors"]}
            saved = self.store.anchors or {}
            use = [dict(id=i, pos=list(saved.get(i) or base[i])) for i in self.store.anchor_set if saved.get(i) or i in base]
            dropped = [i for i in self.store.anchor_set if not (saved.get(i) or i in base)]
            if dropped:
                self.note(f"座標が分からない Anchor は使いません: {dropped}（{calib_file}）")  # ja: 校正ページのデバッグ欄に出す文
            if len(use) >= C.ANCHOR_MIN:
                self.cfg["anchors"] = use
                anchor_set_used = True
                self.note(f"設定ページで決めた Anchor の組を使います: {calib_file}（Anchor {[a['id'] for a in use]}）")  # ja: 校正ページのデバッグ欄に出す文
            else:
                self.note(f"設定ページで決めた Anchor の組は {C.ANCHOR_MIN} 台に満たないので使いません: {calib_file}")  # ja: 校正ページのデバッグ欄に出す文
        if self.store.anchors and not anchor_set_used:
            known = {a["id"] for a in self.cfg["anchors"]}
            for a in self.cfg["anchors"]:
                if a["id"] in self.store.anchors:
                    a["pos"] = list(self.store.anchors[a["id"]])
            self.note(f"校正した Anchor 座標を使います: {calib_file}（Anchor {sorted(set(self.store.anchors) & known)}）")  # ja: 校正ページのデバッグ欄に出す文
        self.cfg_offsets0 = copy.deepcopy(self.cfg.get("range_offsets"))     # 設定ファイルの距離オフセット（戻すときに使う）
        if self.store.offsets:
            self.cfg["range_offsets"] = {int(k): float(v) for k, v in self.store.offsets.items()}
            self.note(f"自己校正で求めた距離のオフセットを使います: {calib_file}")  # ja: 校正ページのデバッグ欄に出す文
        if self.store.references:
            self._set_cfg_refs(self.store.references)
            self.note(f"校正ページで決めた基準点を使います: {calib_file}（基準点 {[r['id'] for r in self.store.references]}）")  # ja: 校正ページのデバッグ欄に出す文
        # 校正ページで入力した Tag の高さ・ロボット名（設定ファイルの値の上書き。設定にない Tag の追加も）
        self.ip_filter = bool(self.store.ip_filter)
        self.cfg_tags0 = copy.deepcopy(self.cfg["tags"])             # 設定ファイルの Tag（上書きを戻すときに使う）
        if self.store.tags:
            for tid, v in self.store.tags.items():
                self._put_cfg_tag(tid, v)
            self.note(f"校正ページで入力した Tag の高さを使います: {calib_file}（Tag {sorted(self.store.tags)}）")  # ja: 校正ページのデバッグ欄に出す文
        # 設定ページで変えた測位の設定（設定ファイルの値の上書き）。「戻す」で戻るよう、設定ファイルの値を覚えておく
        self.cfg_solver0 = {sp["key"]: copy.deepcopy(self.cfg["solver"].get(sp["key"], sp["default"])) for sp in C.SOLVER_SPECS}
        if self.store.solver:
            self.cfg["solver"].update(self.store.solver)
            self.note(f"設定ページで変えた測位の設定を使います: {calib_file}（{', '.join(sorted(self.store.solver))}）")  # ja: 校正ページのデバッグ欄に出す文
        if self.store.note:
            self.note(self.store.note)
        self.srv = Server(self.cfg)
        self.sigmap = SignalMap()               # 受信電波強度のマップ（ダッシュボードのオーバーレイ。signal_map.py）
        self._hook_srv()
        self.srv.collector = self.collector
        # フィールドの形（ゾーン・構造物。リーグごとの yaml）。ダッシュボードの図に使う（測位には使わない）。
        # 図の大きさ [m] はその形の大きさで始め、画面（POST /api/field）から変えられる（表示だけ。リーグを切り替えると戻る）
        try:
            fm = FIELD.load(self.cfg["field_file"])
            self.field_map = FIELD.to_api(fm)
            self.field = [float(v) for v in fm["size"]]
        except Exception as e:     # 読めなくても測位は動かす（図が簡素になるだけ）
            print(f"WARNING: cannot read the field shape (the field map will be plain): {e}", file=sys.stderr, flush=True)
            self.field_map = None
            self.field = [float(v) for v in self.cfg.get("field", [12.0, 8.0])]
        self.field0 = list(self.field)          # 設定ファイル（リーグの形）の大きさ。「戻す」で戻るもの
        if self.store.field:
            self.field = list(self.store.field)
            self.note(f"設定ページで決めたフィールドの大きさを使います: {self.field[0]:g} × {self.field[1]:g} m")  # ja: 校正ページのデバッグ欄に出す文
        cal = self.cfg.get("calibration", {})
        self.move_thr = cal.get("move_alert_m", 0.05)
        # 基準点補正の値の保存先
        self.bias_file = LG.derived_path(self.bias_base, name, self.leagues)
        self.bias_loaded = None              # 読み込んだ値（再生をくり返すときに入れ直す）
        self.bias_saved_at = None        # 最後に保存（または読み込み）した時刻の文字列
        self.bias_note = None            # 読み込まなかった理由など
        self._bias_saved_n = None
        bias_file = self.bias_file
        if bias_file and os.path.exists(bias_file):
            try:
                with open(bias_file, encoding="utf-8") as f:
                    state = json.load(f)
                self.bias_note = self.srv.load_bias(state)
                if self.bias_note is None:
                    self.bias_loaded = state
                    self.bias_saved_at = state.get("saved_at", "?")
                    self._bias_saved_n = self._bias_counts()
            except (OSError, ValueError, TypeError, KeyError) as e:
                self.bias_note = f"cannot read {bias_file}: {e}"
            msg = (f"Reference bias loaded: {bias_file} ({len(self.srv.bias)} pairs, saved {self.bias_saved_at})"
                   if self.bias_note is None else f"Reference bias not loaded: {self.bias_note}")
            print(msg, flush=True)

    def league_info(self) -> dict:
        return dict(id=self.league, label=LG.label(self.leagues, self.league))

    def switch_league(self, name: str) -> str:
        """リーグ（CoRE-1 / CoRE-2）を切り替える。フィールドの形・Anchor・基準点・Tag の一覧・校正・基準点バイアスが
        そのリーグのものになり、測位の状態は作り直す（Anchor の座標が変わるので、学習した値は使えない）。
        校正・基準点バイアスはリーグごとのファイルで、切り替える前のリーグの分は先に保存する。
        知らないリーグは ValueError（状態は変えない）。いまと同じリーグなら何もしない"""
        LG.entry(self.leagues, name)
        if name == self.league:
            return name
        try:
            self.save_bias()                 # いまのリーグの補正値を、いまのリーグのファイルに
        except OSError as e:
            self.note(f"基準点補正の値を保存できません: {e}")  # ja: 校正ページのデバッグ欄に出す文
        with self.lock:
            old = self.league
            self._setup_league(name)
            self._after_setup()
        self.note(f"リーグを {LG.label(self.leagues, old)} から {LG.label(self.leagues, name)} に切り替えました"  # ja: 校正ページのデバッグ欄に出す文
                  f"（フィールド {self.field[0]:g} × {self.field[1]:g} m、Anchor {len(self.cfg['anchors'])}、Tag {len(self.cfg['tags'])}。"  # ja: 校正ページのデバッグ欄に出す文
                  "測位の状態は作り直し）")
        return name

    def _after_setup(self):
        """_setup_league で測位（Server）を作り直したあとの、画面・集計の後始末。lock を持っているときに呼ぶ"""
        self.hist.clear()
        self.hist.append((self.now(), self._totals()))       # snapshot() が空の履歴を見ないように
        self.trails.clear()
        self.out_count.clear()
        self.heading_est.clear()
        self.heading_now.clear()
        self.static.cancel()
        self.collector.clear()           # 集めた観測は別の Anchor の組のものかもしれない
        self.autocal_result = None

    # ---- 設定の保存・読み出し（設定ページ）----
    # 設定ページで決めた設定（calibration.json の中身。リーグごと）を、ファイルに書き出す・読み込む、名前をつけてこの PC に残す・呼び出す。
    # 読み込むと、起動し直したのと同じ状態になる（測位の状態は作り直し。基準点バイアスは Anchor・基準点の座標が同じなら残る）
    def settings_export(self) -> dict:
        with self.lock:
            return C.make_settings_file(self.store, self.league)

    def settings_import(self, obj, what: str = "ファイル") -> dict:  # ja: 校正ページのデバッグ欄に出す文
        """obj（書き出したファイル、または calibration.json の中身）の設定を使い始める。おかしければ ValueError で、何も変えない。
        いまの設定は、読み込む前に calibration.json に残っているものを置き換える（戻したいときは、先に名前をつけて保存する）"""
        settings = C.parse_settings_file(obj, self.league)
        st = C.CalibStore(self.store.path, self.store.readonly)
        try:
            st.load_dict(settings, strict=True)
        except (TypeError, AttributeError, KeyError) as e:
            raise ValueError(f"設定ファイルの中身が正しくありません: {e}")  # ja: 校正ページに出すエラー文
        st.save()                       # 書けなければ OSError で、ここで止まる（まだ何も変えていない）
        try:
            self.save_bias()            # 学習した基準点バイアスを残す（座標が同じなら、組み直した測位が読み込む）
        except OSError as e:
            self.note(f"基準点補正の値を保存できません: {e}")  # ja: 校正ページのデバッグ欄に出す文
        with self.lock:
            self._setup_league(self.league, store=st)
            self._after_setup()
            summary = C.settings_summary(st.to_dict())
        self.note(f"設定を読み込みました（{what}）。Anchor {len(self.cfg['anchors'])} 台、Tag {len(self.cfg['tags'])}。測位の状態は作り直し")  # ja: 校正ページのデバッグ欄に出す文
        return summary

    def reload_settings(self) -> dict:
        """設定を、ディスクから読み直す: 設定ファイル（server.yaml・leagues.yaml）と、校正ページの保存（calibration*.json）。
        ファイルを手で書き換えたあと、サーバを止めずに反映するために使う。読めなければ ValueError で、いまの設定のまま（何も変えない）。
        いまのリーグのまま、測位の状態は作り直す（追跡が一瞬途切れる）。基準点バイアスは Anchor・基準点の座標が同じなら残す。
        配信するロボットの指定・試合の記録・ログは変えない"""
        try:
            cfg = self.cfg_base
            if self.config_path:
                with open(self.config_path, encoding="utf-8") as f:
                    cfg = yaml.safe_load(f)
            if not isinstance(cfg, dict):
                raise ValueError("the config file must be a mapping")
            leagues = LG.load()
            LG.entry(leagues, self.league)
        except (OSError, yaml.YAMLError, KeyError, TypeError) as e:
            raise ValueError(f"cannot read the settings: {e}")
        try:
            self.save_bias()                 # 学習した基準点バイアスを残す（座標が同じなら、組み直した測位が読み込む）
        except OSError as e:
            self.note(f"基準点補正の値を保存できません: {e}")  # ja: 校正ページのデバッグ欄に出す文
        with self.lock:
            self.cfg_base, self.leagues = copy.deepcopy(cfg), leagues
            self._setup_league(self.league)
            self._after_setup()
            res = dict(league=self.league, anchors=len(self.cfg["anchors"]), tags=len(self.cfg["tags"]))
        self.note(f"設定を読み直しました（設定ファイル・校正ファイル）。Anchor {res['anchors']} 台、Tag {res['tags']}。測位の状態は作り直し")  # ja: 校正ページのデバッグ欄に出す文
        return res

    def _preset_dir(self) -> str | None:
        """名前をつけた保存の置き場（校正ファイルと同じフォルダの presets/<リーグ>/）。校正ファイルを使わない起動では None"""
        if not self.calib_base:
            return None
        return os.path.join(os.path.dirname(os.path.abspath(self.calib_base)), "presets", self.league)

    def presets_state(self) -> dict:
        d = self._preset_dir()
        return dict(available=d is not None, writable=d is not None and not self.calib_readonly, dir=d,
                    league=self.league, items=C.list_presets(d))

    def preset_save(self, name) -> dict:
        """いまの設定に名前をつけて残す。同じ名前があれば上書き"""
        d = self._preset_dir()
        if d is None or self.calib_readonly:
            raise ValueError("この起動では保存できません（ログの再生中、または校正ファイルを使わない起動です）")  # ja: 校正ページに出すエラー文
        path = C.preset_path(d, name)
        existed = os.path.exists(path)
        with self.lock:
            obj = C.make_settings_file(self.store, self.league, C.clean_preset_name(name))
        C.write_json_atomic(path, obj)
        return dict(name=C.clean_preset_name(name), overwritten=existed)

    def preset_load(self, name) -> dict:
        d = self._preset_dir()
        path = C.preset_path(d, name) if d else None
        if not path or not os.path.isfile(path):
            raise ValueError("その名前の保存はありません")  # ja: 校正ページに出すエラー文
        try:
            with open(path, encoding="utf-8") as f:
                obj = json.load(f)
        except (OSError, ValueError) as e:
            raise ValueError(f"保存を読めません: {e}")  # ja: 校正ページに出すエラー文
        return dict(name=C.clean_preset_name(name), applied=self.settings_import(obj, f"保存「{C.clean_preset_name(name)}」"))  # ja: 校正ページのデバッグ欄に出す文

    def preset_delete(self, name) -> dict:
        d = self._preset_dir()
        path = C.preset_path(d, name) if d else None
        if not path or not os.path.isfile(path):
            raise ValueError("その名前の保存はありません")  # ja: 校正ページに出すエラー文
        if self.calib_readonly:
            raise ValueError("この起動では消せません")  # ja: 校正ページに出すエラー文
        os.remove(path)
        return dict(name=C.clean_preset_name(name))

    def now(self) -> float:
        return time.monotonic() - self.t0

    # ---- ダミー（何も接続されていないときに、画面・配信・審判システムを試すための動くロボット）----
    def _real_data_age(self, now: float) -> float | None:
        """Anchor・Tag・基準点のどこかから最後に報告が来てからの秒数。一度も来ていなければ None。lock を持っているときに呼ぶ"""
        ages = [now - ns.last_server_t for ns in self.srv.nodes.values()]
        ages += [now - st["last_t"] for st in self.srv.anchor_status.values()]
        return min(ages) if ages else None

    def _dummy_blocked(self, now: float) -> bool:
        age = self._real_data_age(now)
        return age is not None and age < DUMMY_IDLE_S

    def _dummy_clear(self):
        """ダミーの軌跡・向きを消す（切ったあとの画面に、偽の跡が残らないように）。lock を持っているときに呼ぶ"""
        self.trails.clear()
        self.heading_now.clear()

    def _dummy_active(self, now: float) -> bool:
        """ダミーを出しているか。出している途中で本物のデータが来たら、混ざらないように自動で切る。lock を持っているときに呼ぶ"""
        if self.dummy_on and self._dummy_blocked(now):
            self.dummy_on = False
            self._dummy_clear()
            self.note("Dummy data turned OFF automatically: real data started arriving")
        return self.dummy_on

    def _dummy_state(self, now: float) -> dict:
        active = self._dummy_active(now)
        blocked = (not active) and self._dummy_blocked(now)
        return dict(on=active, available=not blocked,
                    reason="Real data is arriving, so dummy data is off. Dummy data is only for when nothing is connected." if blocked else "")

    def _dummy_by_name(self, now: float) -> dict:
        """ロボット名 → ダミーの行。ダミーのロボットは、設定の Tag の名前に合わせる（RED 1 などは名前どおりの動き、チームコードなどそれ以外の名前の Tag にも別の動きを 1 つずつ）。
        使わない Tag（enabled が false）は含めない。lock を持っているときに呼ぶ"""
        names = [str(tc.get("robot", "")).upper() for tc in self._tags_on()]
        n = max(1, min(7, max(sum(x.startswith("RED") for x in names), sum(x.startswith("BLUE") for x in names))))
        by = {r["name"]: r for r in DummyFrames(n, field=tuple(self.field)).robots(now)}
        # 名前が RED n / BLUE n でない Tag（チームコードの名前など。審判システムの出撃登録に合わせた運用）にも、順に別の動きを割り当てる（赤・青が交互）
        pool = DummyFrames(7, field=tuple(self.field)).robots(now)
        pool = [r for pair in zip(pool[:7], pool[7:]) for r in pair]
        k = 0
        for nm in names:
            if nm not in by:
                by[nm] = pool[k % len(pool)]
                k += 1
        return by

    def set_dummy(self, on) -> dict:
        """ダミーを入れる・切る。何も接続されていないときだけ入れられる（DummyUnavailable）"""
        if not isinstance(on, bool):
            raise ValueError("on must be true or false")
        with self.lock:
            now = self.now()
            if on and not self.dummy_on:
                if self._dummy_blocked(now):
                    raise DummyUnavailable(self._dummy_state(now)["reason"])
                self.dummy_on = True
                self.dummy_since = (now, self._wall_clock())
                self.note("Dummy data ON (from the dashboard): the robots on screen and in the distribution are made up")
            elif not on and self.dummy_on:
                self.dummy_on = False
                self._dummy_clear()
                self.note("Dummy data OFF")
            return self._dummy_state(now)

    # ---- 基準点の設定（複数）----
    def _cfg_refs(self) -> list:
        """設定の基準点の一覧 [{id, pos}]（references がなければ reference 1 つ）"""
        return [dict(id=int(r["id"]), pos=[float(v) for v in r["pos"]], **({"ip": r["ip"]} if r.get("ip") else {}))
                for r in (self.cfg.get("references") or [self.cfg["reference"]])]

    def _set_cfg_refs(self, refs: list):
        self.cfg["references"] = [dict(id=int(r["id"]), pos=[float(v) for v in r["pos"]], **({"ip": r["ip"]} if r.get("ip") else {}))
                                  for r in refs]
        self.cfg["reference"] = dict(self.cfg["references"][0])        # 互換: 最初の基準点

    def _wall_clock(self) -> str:
        sec = int(time.time())
        if self._wall[0] != sec:
            self._wall = (sec, time.strftime("%H:%M:%S"))
        return self._wall[1]

    def reset_tags(self, ids) -> list:
        """選んだ Tag の測位をやり直す（推定をやり直し、軌跡・向き・速さ・停滞の記録も捨てる）。ほかの Tag・校正には触らない。
        やり直した Tag の ID を返す。設定にない Tag の ID があれば ValueError（何もしない）。受信がまだ来ていない Tag は、何も変わらない"""
        ids = [int(i) for i in ids]
        with self.lock:
            known = {t["id"] for t in self._tags_on()}
            bad = [i for i in ids if i not in known]
            if bad:
                raise ValueError(f"unknown tag: {bad}")
            for tid in ids:
                self.srv.reset_tag(tid)
                self.trails.pop(tid, None)
                self.out_count.pop(tid, None)
                self.heading_est.pop(tid, None)
                self.heading_now.pop(tid, None)
                self.idle_ref.pop(tid, None)
        if ids:
            self.note("Reset positioning of tag(s): " + ", ".join(str(i) for i in sorted(ids)))
        return sorted(ids)

    def _tags_on(self) -> list:
        """実際に使う Tag（enabled が false でないもの）。測位・画面・配信はこれだけを出す。lock を持っているときに呼ぶ"""
        return [t for t in self.cfg["tags"] if t.get("enabled", True)]

    def _expected_ip(self, key) -> str | None:
        """ノード key = (node_type, node_id) の、取得元 IP の予定（事前に登録した値。なければ None）。lock を持っているときに呼ぶ"""
        if key[0] == P.NODE_REF:
            return next((r.get("ip") for r in self._cfg_refs() if r["id"] == key[1]), None)
        return next((t.get("ip") for t in self.cfg["tags"] if t["id"] == key[1]), None)

    def _tag_name(self, tid: int) -> str:
        for t in self.cfg["tags"]:
            if t["id"] == tid and t.get("robot"):
                return str(t["robot"])
        return f"T{tid}"

    def match_tick(self):
        """1 秒ごとに呼ぶ: ログの位置を控え、審判システムの試合の状態で試合の区間を自動で始める・終える"""
        with self.lock:
            self.matches.tick()
            self.matches.auto(ARS.read(self.aref_status))

    def disk_state(self) -> dict | None:
        """ログの置き場の空き容量（10 秒に 1 回だけ測る）"""
        if not self.log_dir:
            return None
        now = time.monotonic()
        if now - self._disk[0] > 10.0 or self._disk[1] is None:
            try:
                du = shutil.disk_usage(self.log_dir)
                log_bytes = os.path.getsize(self.log.name) if self.log else 0
                self._disk = (now, dict(free_gb=round(du.free / 1e9, 1), log_mb=round(log_bytes / 1e6, 1)))
            except OSError:
                self._disk = (now, None)
        return self._disk[1]

    # ---- 試合の区間（matches.py）----
    def match_start(self, label: str = ""):
        with self.lock:
            if not self.matches.enabled:
                raise ValueError("matches are not recorded here (no log directory, or a replay)")
            if self.matches.active is not None:
                raise ValueError("a match is already being recorded")
            return self.matches.start("manual", label)

    def match_stop(self):
        with self.lock:
            m = self.matches.stop("stopped by hand")
        if m is None:
            raise ValueError("no match is being recorded")
        return m

    def match_replay(self, mid: str, host_ok: bool = True) -> dict:
        """試合の区間だけを、別のサーバ（ログ再生。ダッシュボードつき）で再生する。起こしたサーバの port を返す。
        いまの校正の値で測位し直すので、当時と少し違うことがある。同時に 2 つまで（古いものから止める）"""
        with self.lock:
            m = self.matches.get(mid)
            path = self.matches.ensure_cut(mid) if m else None
        if m is None:
            raise KeyError(mid)
        if not path:
            raise ValueError("the raw log of this match is gone")
        if not self.config_path:
            raise ValueError("this server cannot start a replay")
        self.replays = [p for p in self.replays if p.poll() is None]
        while len(self.replays) >= 2:
            self.replays.pop(0).terminate()
        with socket.socket() as sk:
            sk.bind(("127.0.0.1", 0))
            port = sk.getsockname()[1]
        cmd = [sys.executable, os.path.join(HERE, "live_server.py"), "--config", self.config_path, "--league", str(m.get("league") or self.league),
               "--replay", path, "--loop", "--no-pub", "--http-port", str(port)]
        if self.calib_base:
            cmd += ["--calib-file", self.calib_base]
        if self.bias_base:
            cmd += ["--bias-file", self.bias_base]
        proc = subprocess.Popen(cmd, cwd=HERE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        self.replays.append(proc)
        for _ in range(100):                                  # 待ち受けが始まるまで（最大 10 秒）
            if proc.poll() is not None:
                raise ValueError("the replay server exited on startup")
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                return dict(port=port, id=mid)
            except OSError:
                time.sleep(0.1)
        raise ValueError("the replay server did not start in time")

    # ---- 電波強度のマップの保存（logs/signal/<リーグ>/<名前>.json）----
    def _signal_dir(self) -> str | None:
        return os.path.join(self.log_dir, "signal", str(self.league)) if self.log_dir else None

    def signal_saved_list(self) -> list:
        d = self._signal_dir()
        try:
            return sorted(f[:-5] for f in os.listdir(d) if f.endswith(".json")) if d else []
        except OSError:
            return []

    def signal_save(self, name: str) -> str:
        d = self._signal_dir()
        if not d:
            raise ValueError("cannot save here (no log directory, or a replay)")
        name = C.clean_preset_name(name)
        os.makedirs(d, exist_ok=True)
        self.sigmap.set_field(self.field)
        with open(os.path.join(d, name + ".json"), "w", encoding="utf-8") as f:
            json.dump(self.sigmap.dump(), f)
        return name

    def signal_saved_load(self, name: str):
        d = self._signal_dir()
        if not d:
            raise OSError("no saved maps here")
        with open(os.path.join(d, C.clean_preset_name(name) + ".json"), encoding="utf-8") as f:
            return SignalMap.from_dump(json.load(f))

    def _hook_srv(self):
        self.srv.rx_hook = self._on_rx

    def _on_rx(self, key, ev):
        """Tag が Anchor の電波を受けた（受信電力 rx_pwr）。そのときの Tag の位置（直近の出力）のマスへ積む。位置が古い・まだないときは使わない"""
        if key[0] != P.NODE_TAG or ev.frame is None:
            return
        out = self.srv.outputs.get(key[1])
        if not out or ev.server_t - out[-1][3] > 1.0:
            return
        if self.matches.active is not None:
            self.matches.on_rx(ev.frame.anchor_id, ev.rx_pwr)
        self.sigmap.set_field(self.field)
        self.sigmap.add(ev.frame.anchor_id, out[-1][1], out[-1][2], ev.rx_pwr)

    def _track_source(self, data: bytes, t: float, addr):
        """報告の送り元ノードと取得元（IP）を台帳に記録する。新しいノード・取得元の変化はイベントに出す（lock を持っているときに呼ぶ）"""
        key = P.peek_node(data)
        if key is None:
            self.registry.bad(addr)
            return
        r = self.registry.seen(key, addr, t, self._wall_clock())
        name = f"{'基準点ノード' if key[0] == P.NODE_REF else 'Tag'} {key[1]}"  # ja: 校正ページのデバッグ欄に出す文
        ip = f"{addr[0]}:{addr[1]}" if addr else "取得元なし（再生）"  # ja: 校正ページのデバッグ欄に出す文
        if r == "new":
            known = (key[0] == P.NODE_REF and key[1] in self.srv.refs) or (key[0] == P.NODE_TAG and key[1] in self.srv.tag_z)
            self.note(f"{name} が最初の報告を送ってきました（{ip}）" + ("" if known else  # ja: 校正ページのデバッグ欄に出す文
                      "。設定にないノードです" + ("（校正ページの Tag タブで高さを入れると測位が始まります）" if key[0] == P.NODE_TAG else "")))  # ja: 校正ページのデバッグ欄に出す文
        elif r is not None:
            kind, old, new = r
            if kind == "moved":
                self.note(f"{name} の取得元が {old} から {new} に変わりました")  # ja: 校正ページのデバッグ欄に出す文
            elif t - self._conflict_noted.get(key, -1e9) > 60.0:
                self._conflict_noted[key] = t
                self.note(f"{name} が {old} と {new} の両方から報告されています（同じ id を 2 台が使っていませんか？）")  # ja: 校正ページのデバッグ欄に出す文
        exp = self._expected_ip(key)
        if exp and addr and addr[0] != exp and t - self._conflict_noted.get((key, "ip"), -1e9) > 60.0:      # 事前に登録した IP と違う
            self._conflict_noted[(key, "ip")] = t
            self.note(f"{name} が予定と違う IP（{addr[0]}）から報告しています（予定 {exp}）。別の RPi が同じ id を使っていませんか？")  # ja: 校正ページのデバッグ欄に出す文

    def feed(self, data: bytes, server_t: float | None = None, addr=None):
        """UDP の報告を 1 つ入れる。addr = 送り元の (ip, port)（再生など、なければ None）"""
        t = self.now() if server_t is None else server_t
        with self.lock:
            if self.log:        # 生ログは最初に書く（測位の計算で例外が出ても、IP フィルタで弾いた報告でも、受信は全部残す）
                self.log.write(P.LOG_REC.pack(t, len(data)))
                self.log.write(data)
            self._track_source(data, t, addr)
            if self.ip_filter and addr is not None:        # 予定の IP から来た Tag の報告だけを使う（台帳には記録する。IP の予定がない Tag は追跡しない）
                key = P.peek_node(data)
                if key is not None and key[0] == P.NODE_TAG and self._expected_ip(key) != addr[0]:
                    self.ip_rejected += 1
                    return
            before = {k: len(v) for k, v in self.srv.outputs.items()}
            self.srv.feed(t, data)
            for k, v in self.srv.outputs.items():
                self.out_count[k] += len(v) - before.get(k, 0)
                for o in v[before.get(k, 0):]:       # 新しい出力ごとに、向き・速度を更新
                    if self.matches.active is not None:
                        self.matches.on_output(k, o[3], o[1], o[2])
                    est = self.heading_est.get(k)
                    if est is None:
                        est = self.heading_est[k] = HeadingEstimator()
                    self.heading_now[k] = est.update(o[0], o[1], o[2])
            self.packets += 1
            self.bytes += len(data)
            a = self.static.active
            if a is not None:        # 静止点の測定中: 測定する Tag の新しい出力を渡す
                r = self.static.feed(a["tag"], self.srv.outputs.get(a["tag"], [])[before.get(a["tag"], 0):], t)
                if r is not None:
                    self._static_done(r)
            # 出力の履歴が増え続けないようにする
            for o in self.srv.outputs.values():
                if len(o) > 400:
                    del o[:-200]

    # ---- 状態のスナップショット ----
    def _totals(self):
        s = self.srv
        return dict(
            anchors={a: st["count"] for a, st in s.anchor_status.items()},
            nodes={k: (ns.reports, ns.records) for k, ns in s.nodes.items()},
            tags=dict(self.out_count),
            tag_last={t: (o[-1] if o else None) for t, o in s.outputs.items()},
            packets=self.packets, bytes=self.bytes,
            ok=s.counters["ok"], reject=s.counters["reject"],
        )

    def sample(self):
        """0.2秒ごとに呼ぶ。レート計算用に累計値を記録する"""
        with self.lock:
            self.hist.append((self.now(), self._totals()))
            r = self.static.tick(self.now())      # Tag の出力が止まっていても、時間が来たら測定を終える
            if r is not None:
                self._static_done(r)

    def note(self, text: str):
        """デバッグ画面に出すイベント（校正の操作など）を記録する"""
        self.events.append((time.strftime("%H:%M:%S"), text))
        print(text, flush=True)
        if self.events_file:
            try:
                self.events_file.write(json.dumps({"t": self.now(), "clock": time.strftime("%Y-%m-%d %H:%M:%S"), "text": text},
                                                  ensure_ascii=False) + "\n")
                self.events_file.flush()
            except (OSError, ValueError):
                pass

    def flush_logs(self, sync: bool = False):
        """ログを OS に書き出す（sync=True なら、ディスクまで。電源が落ちても残る）。例外は出さない"""
        for f in (self.log, self.marker_file, self.points_file, self.events_file):
            if f is None:
                continue
            try:
                f.flush()
                if sync:
                    os.fsync(f.fileno())
            except (OSError, ValueError) as e:
                print(f"ERROR: cannot flush the log: {e}", file=sys.stderr, flush=True)

    def write_session(self, args=None):
        """ログと同じ名前の .session.json に、どの設定で取ったログかを残す（あとで再生・解析するため）"""
        if not self.log_name:
            return
        try:
            rev = subprocess.run(["git", "-C", HERE, "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                                 timeout=3).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            rev = ""
        info = {"log": self.log_name, "started": time.strftime("%Y-%m-%d %H:%M:%S"), "league": self.league, "mode": self.mode,
                "git": rev, "argv": sys.argv[1:], "calib_file": self.calib_base or ""}
        try:
            with open(os.path.join(os.path.dirname(self.log.name), self.log_name + ".session.json"), "w", encoding="utf-8") as f:
                json.dump(info, f, ensure_ascii=False, indent=1)
        except OSError as e:
            print(f"ERROR: cannot write the session file: {e}", file=sys.stderr, flush=True)

    def _rates(self, now):
        """(今の集計, 約2秒前の集計, レートを出す関数 rate(今, 前))。lock を持っているときに呼ぶ"""
        tot = self._totals()
        if not self.hist:                # sample() がまだ呼ばれていない（起動直後）
            self.hist.append((now, tot))
        ref_t, ref = self.hist[0]
        for t, h in self.hist:
            if now - t >= 2.0:
                ref_t, ref = t, h
        dt = max(now - ref_t, 1e-3)

        def rate(cur, old):
            return (cur - old) / dt if now - ref_t > 0.2 else 0.0
        return tot, ref, rate

    def robots_state(self) -> dict:
        """配信（server/publish.py）の元になる、全ロボットの最小の状態。snapshot() と違い、軌跡などの
        画面用の副作用がなく、軽い。位置は最後の出力（output_lag_s だけ遅れている）"""
        with self.lock:
            now = self.now()
            tot, ref, rate = self._rates(now)
            s = self.srv
            fresh = sum(1 for a in self.cfg["anchors"]
                        if (st := s.anchor_status.get(a["id"])) and now - st["last_t"] < 1.0)
            rn = [s.nodes.get((P.NODE_REF, r["id"])) for r in self._cfg_refs()]
            robots = []
            dummy = self._dummy_by_name(now) if self._dummy_active(now) else None
            for tc in self._tags_on():
                tid = tc["id"]
                ns = s.nodes.get((P.NODE_TAG, tid))
                last = tot["tag_last"].get(tid)
                row = dict(id=tid, robot=tc.get("robot", ""), team=team_of(tc.get("robot", "")), x=None, y=None,
                           sigma=None, age=None, status="NO DATA",
                           rate=round(rate(tot["tags"].get(tid, 0), ref["tags"].get(tid, 0)), 1))
                d = dummy.get(str(tc.get("robot", "")).upper()) if dummy is not None else None
                if d is not None:
                    row.update(x=d["x"], y=d["y"], sigma=d["sigma_m"], age=d["age_ms"] / 1000, status="TRACKING", rate=d["rate_hz"],
                               motion=dict(vx=d["vx"], vy=d["vy"], speed_mps=d["speed_mps"], heading_deg=d["heading_deg"],
                                           heading_sigma_deg=d["heading_sigma_deg"], quality=d["heading_quality"]))
                elif last is not None:
                    row.update(x=round(last[1], 3), y=round(last[2], 3), age=round(now - last[3], 2))
                    row["status"] = "TRACKING" if row["age"] < 1.0 else "STALE"
                    if tid in self.heading_now:
                        row["motion"] = dict(self.heading_now[tid])
                    ekf = ns.ekf if ns else None
                    if ekf is not None and ekf.P is not None:
                        row["sigma"] = round(math.sqrt(max(ekf.P[0, 0] + ekf.P[1, 1], 0.0)), 3)
                elif ns is not None:
                    row["status"] = "ACQUIRING"
                robots.append(row)
            if dummy is not None:       # ダミーの間は、Anchor・基準点も揃っているものとして出す（品質が degraded にならないように。mode は DUMMY）
                fresh = len(self.cfg["anchors"])
            return dict(mode="DUMMY" if dummy is not None else self.mode, field=list(self.field), robots=robots,
                        system=dict(anchors_fresh=fresh, anchors_total=len(self.cfg["anchors"]),
                                    reference_online=True if dummy is not None else any(n is not None and now - n.last_server_t < 1.0 for n in rn),
                                    output_lag_s=float(self.srv.s.get("output_lag_s", 0.0))))

    def snapshot(self) -> dict:
        with self.lock:
            now = self.now()
            tot, ref, rate = self._rates(now)
            s = self.srv
            # Anchor
            moves = {k: v for k, v in s.twr.move_check(self.move_thr).items() if k[0] in s.anc and k[1] in s.anc}
            anchors = []
            for a in self.cfg["anchors"]:
                aid = a["id"]
                st = s.anchor_status.get(aid)
                moved = [k for k, v in moves.items() if v["moved"] and aid in k]
                anchors.append(dict(
                    id=aid, pos=a["pos"][:2], z=float(a["pos"][2]) if len(a["pos"]) > 2 else 0.0,   # z は 3D 表示用
                    rate=round(rate(tot["anchors"].get(aid, 0), ref["anchors"].get(aid, 0)), 1),
                    age=round(now - st["last_t"], 2) if st else None,
                    master=bool(st and st.get("flags", 0) & OBS.FLAG_MASTER and now - st["last_t"] < 1),
                    sync_lost=bool(st and st.get("flags", 0) & OBS.FLAG_SYNC_LOST),
                    cfg_ok=bool(st is None or st.get("cfg_ver") == self.cfg["cfg_ver"]),
                    n_rx=st.get("n_rx") if st else None,
                    moved=len(moved) >= 2,      # 2ペア以上で変化 → その Anchor が動いた
                    seen=st is not None,
                ))
            # Tag
            tags = []
            dummy = self._dummy_by_name(now) if self._dummy_active(now) else None
            for tc in self._tags_on():
                tid = tc["id"]
                ns = s.nodes.get((P.NODE_TAG, tid))
                last = tot["tag_last"].get(tid)
                x = y = sig = None
                status = "NO DATA"
                age = None
                d = dummy.get(str(tc.get("robot", "")).upper()) if dummy is not None else None
                if d is not None:
                    x, y, sig, age, status = d["x"], d["y"], d["sigma_m"], d["age_ms"] / 1000, "TRACKING"
                    self.trails[tid].append((round(x, 3), round(y, 3)))
                    self.heading_now[tid] = dict(heading_deg=d["heading_deg"], speed_mps=d["speed_mps"])
                elif last is not None:
                    age = now - last[3]
                    x, y = last[1], last[2]
                    status = "TRACKING" if age < 1.0 else "STALE"
                    if age < 1.0:
                        self.trails[tid].append((round(x, 3), round(y, 3)))
                    ekf = ns.ekf if ns else None
                    if ekf is not None and ekf.P is not None:
                        sig = math.sqrt(max(ekf.P[0, 0] + ekf.P[1, 1], 0.0))
                elif ns is not None:
                    status = "ACQUIRING"
                # 試合開始後の停滞時間: 基準の位置から IDLE_RADIUS_M 以上動いたら基準を取り直す。試合中でなければ 0
                idle_s = 0.0
                if self.matches.active is None or x is None or status != "TRACKING":
                    if self.matches.active is None:
                        self.idle_ref.pop(tid, None)
                else:
                    ref0 = self.idle_ref.get(tid)
                    if ref0 is None or math.hypot(x - ref0[0], y - ref0[1]) > IDLE_RADIUS_M:
                        ref0 = self.idle_ref[tid] = (x, y, now)
                    idle_s = now - ref0[2]
                tags.append(dict(
                    id=tid, robot=tc.get("robot", ""), team=team_of(tc.get("robot", "")),
                    z=float(tc.get("antenna_z", 0.0)),       # 3D 表示用。測った値ではなく、設定した Tag のアンテナ高さ
                    x=None if x is None else round(x, 3), y=None if y is None else round(y, 3),
                    sigma=None if sig is None else round(sig, 3),
                    rate=d["rate_hz"] if d is not None else round(rate(tot["tags"].get(tid, 0), ref["tags"].get(tid, 0)), 1),
                    age=None if age is None else round(age, 2), status=status,
                    trail=list(self.trails[tid]) if status == "TRACKING" else [],
                    idle_s=round(idle_s, 1),
                    dist=PUB._wanted(dict(id=tid, robot=tc.get("robot", "")), self.pub.only if self.pub else None),     # 配信の対象か（配信するロボットを指定しているとき、それ以外は False）
                    heading=(self.heading_now.get(tid) or {}).get("heading_deg") if status == "TRACKING" else None,
                    speed=(self.heading_now.get(tid) or {}).get("speed_mps") if status == "TRACKING" else None,
                ))
            # 受信ノード（Tag・基準点の RPi）
            nodes = []
            for k, ns in sorted(s.nodes.items()):
                old = ref["nodes"].get(k, (0, 0))
                total = ns.reports + ns.udp_lost
                src = self.registry.info(k, now)
                exp = self._expected_ip(k)
                nodes.append(dict(
                    type="ref" if k[0] == P.NODE_REF else "tag", id=k[1],
                    ip=src["ip"] if src else None,         # 報告の取得元（UDP の送り元）。再生のときは None
                    expected_ip=exp, ip_status=ip_status(exp, src),   # 取得元 IP の予定と、実際の取得元の照合（予定がなければ none）
                    report_hz=round(rate(ns.reports, old[0]), 1),
                    records_hz=round(rate(ns.records, old[1]), 1),
                    udp_loss=round(100.0 * ns.udp_lost / total, 2) if total else 0.0,
                    nlos=round(100.0 * ns.nlos_records / ns.records, 1) if ns.records else 0.0,
                    age=round(now - ns.last_server_t, 2),
                ))
            refs = []
            for rc in self._cfg_refs():
                rn = s.nodes.get((P.NODE_REF, rc["id"]))
                refs.append(dict(id=rc["id"], pos=rc["pos"], online=bool(rn and now - rn.last_server_t < 1.0)))
            ref_cfg = refs[0]
            pairs = [dict(i=k[0], j=k[1], baseline=round(v["baseline"], 4), current=round(v["current"], 4),
                          delta=round(v["delta"], 4), moved=v["moved"]) for k, v in sorted(moves.items())]
            return dict(
                api_version=1,
                mode="DUMMY" if dummy is not None else self.mode, t=round(now, 2), clock=time.strftime("%H:%M:%S"),
                ip_filter=self.ip_filter, ip_rejected=self.ip_rejected,      # IP フィルタ（予定の IP から来た Tag の報告だけを使う）の設定と、使わなかった報告の数
                dist_filter=bool(self.pub and self.pub.only is not None),    # 配信するロボットを指定しているか（True のとき tags[].dist が対象かどうか）
                dummy=self._dummy_state(now),                                # ダミー（動くロボットの偽の位置）の状態。何も接続されていないときだけ入れられる
                aref=ARS.read(self.aref_status),                            # 審判システムが生きているか（橋渡しの状態ファイル。aref_status.py）
                pub_udp=[f"{h}:{p}" for h, p in (self.pub.udp_targets if self.pub else [])],   # 位置を UDP で渡している宛先（デスクトップアプリが、つないだサーバが橋渡しへ送っているか確かめる）
                league=self.league_info(),                                   # いまのリーグ（CoRE-1 / CoRE-2）
                leagues=[dict(id=i, label=LG.label(self.leagues, i)) for i in LG.ids(self.leagues)],   # 切り替えの候補
                field=list(self.field),                                      # 図の大きさ [m]
                field_map=self.field_map,                                    # ゾーン・構造物（図用）
                anchors=anchors, tags=tags, nodes=nodes, pairs=pairs,
                reference=dict(id=ref_cfg["id"], pos=ref_cfg["pos"][:2],
                               online=any(x["online"] for x in refs),      # 基準点が複数なら、どれかがオンライン
                               refs=[dict(id=x["id"], pos=x["pos"][:2], z=float(x["pos"][2]) if len(x["pos"]) > 2 else 0.0, online=x["online"]) for x in refs],
                               correction=bool(s.ref_corr),
                               bias_pairs=sum(1 for b in s.bias.values() if b[1] >= self.srv.s["bias_min_samples"]),
                               bias=[dict(i=k[0], j=k[1], m=round(b[0], 4), n=b[1]) for k, b in sorted(s.bias.items())],
                               saved_at=self.bias_saved_at, note=self.bias_note),
                traffic=dict(pps=round(rate(tot["packets"], ref["packets"]), 1),
                             kbps=round(rate(tot["bytes"], ref["bytes"]) / 1000, 1)),
                solver=dict(ok_hz=round(rate(tot["ok"], ref["ok"]), 1),
                            reject_hz=round(rate(tot["reject"], ref["reject"]), 1)),
                log=self.log_name,
                match=self.matches.state(), disk=self.disk_state(),
                markers=[dict(t=round(t, 1), label=l, ago=round(now - t, 1)) for t, l in self.markers[-5:]],
            )

    # ---- Tag の台帳と高さ ----
    def _put_cfg_tag(self, tid: int, v: dict):
        """設定の Tag の一覧に、id = tid の Tag の robot・antenna_z（と、書いてあれば取得元 IP の予定 ip）を入れる（なければ追加）"""
        for t in self.cfg["tags"]:
            if t["id"] == tid:
                t["robot"], t["antenna_z"] = v["robot"], v["antenna_z"]
                if "ip" in v:                      # 書いたときだけ（None なら予定を消す）
                    if v["ip"]:
                        t["ip"] = v["ip"]
                    else:
                        t.pop("ip", None)
                if "enabled" in v:                 # 使わない Tag だけ enabled: false を持つ（使うなら書かない）
                    if v["enabled"] is False:
                        t["enabled"] = False
                    else:
                        t.pop("enabled", None)
                return
        self.cfg["tags"].append(dict(id=tid, robot=v["robot"], antenna_z=v["antenna_z"], **({"ip": v["ip"]} if v.get("ip") else {}),
                                     **({"enabled": False} if v.get("enabled") is False else {})))
        self.cfg["tags"].sort(key=lambda t: t["id"])

    def tags_state(self) -> dict:
        """Tag・基準点ノードの台帳（校正ページの Tag タブ）。設定にある Tag と、報告してきた Tag（設定になければ未登録）の両方を出す"""
        with self.lock:
            now = self.now()
            tot, ref, rate = self._rates(now)
            s = self.srv
            cfg_tags = {t["id"]: t for t in self.cfg["tags"]}
            z0 = {t["id"]: t["antenna_z"] for t in self.cfg_tags0}
            ip0 = {t["id"]: t.get("ip") for t in self.cfg_tags0}
            seen_tags = {k[1] for k in self.registry.nodes if k[0] == P.NODE_TAG}
            dummy = self._dummy_by_name(now) if self._dummy_active(now) else None
            n_dummy = int(max(0.0, now - self.dummy_since[0]) * 20) if dummy is not None else 0

            def node_row(key):
                ns = s.nodes.get(key)
                info = self.registry.info(key, now)
                row = dict(ip=None, port=None, first_seen=None, age=None, reports=0, sources=[], multi_source=False,
                           report_hz=0.0, udp_loss=0.0, nlos=0.0)
                if info:
                    row.update({k: info[k] for k in ("ip", "port", "first_seen", "reports", "sources", "multi_source")})
                    row["age"] = round(info["age"], 2)
                if ns is not None:
                    old = ref["nodes"].get(key, (0, 0))
                    total = ns.reports + ns.udp_lost
                    row.update(report_hz=round(rate(ns.reports, old[0]), 1),
                               udp_loss=round(100.0 * ns.udp_lost / total, 2) if total else 0.0,
                               nlos=round(100.0 * ns.nlos_records / ns.records, 1) if ns.records else 0.0)
                    if not info:                 # 台帳より前から報告が来ているノード（通常はない）
                        row["age"] = round(now - ns.last_server_t, 2)
                return row, ns

            tags = []
            for tid in sorted(set(cfg_tags) | seen_tags):
                row, ns = node_row((P.NODE_TAG, tid))
                tc = cfg_tags.get(tid)
                row.update(id=tid, registered=tc is not None, robot=(tc or {}).get("robot", ""),
                           team=team_of((tc or {}).get("robot", "")) if tc else "neutral",
                           z=float(tc["antenna_z"]) if tc else None,
                           z_config=z0.get(tid),                     # 設定ファイル（server.yaml・リーグ）の高さ。なければ None
                           z_source="none" if tc is None else "entered" if tid in self.store.tags else "config",
                           expected_ip=(tc or {}).get("ip"),          # 取得元 IP の予定（事前に登録した値。なければ None）
                           ip_config=ip0.get(tid),                   # 設定ファイルの予定
                           ip_status=ip_status((tc or {}).get("ip"), self.registry.info((P.NODE_TAG, tid), now)),
                           enabled=(tc or {}).get("enabled", True),    # false = 登録は残すが、実際には使わない（測位・画面・配信から外す）
                           x=None, y=None, sigma=None)
                d = dummy.get(str(row["robot"]).upper()) if dummy is not None and tc is not None and row["enabled"] else None
                if d is not None:        # ダミーの Tag: 偽の取得元・報告・位置。IP は予定の IP（なければ既定 10.42.1.<id>）、高さは設定の高さ
                    ip = tc.get("ip") or f"10.42.1.{tid}"
                    row.update(ip=ip, port=40000 + tid, first_seen=self.dummy_since[1], age=0.05, reports=n_dummy,
                               sources=[dict(ip=ip, port=40000 + tid, reports=n_dummy, first_seen=self.dummy_since[1], age=0.05)],
                               multi_source=False, report_hz=20.0, udp_loss=0.0, nlos=0.0, status="TRACKING",
                               x=d["x"], y=d["y"], sigma=d["sigma_m"], ip_status="match" if tc.get("ip") else "none")
                    tags.append(row)
                    continue
                if tc is None:
                    row["status"] = "UNREGISTERED"         # 高さが分からないので、位置は出さない
                elif not row["enabled"]:
                    row["status"] = "DISABLED"             # 使わない設定
                elif self.ip_filter and row["reports"] and row["ip"] and row["ip"] != tc.get("ip"):
                    row["status"] = "IP BLOCKED"           # 予定の IP からではない報告は使わない設定（IP の予定がなければ、追跡しない）
                else:
                    last = tot["tag_last"].get(tid)
                    row["status"] = "NO DATA"
                    if last is not None:
                        row.update(x=round(last[1], 3), y=round(last[2], 3))
                        row["status"] = "TRACKING" if now - last[3] < 1.0 else "STALE"
                        ekf = ns.ekf if ns else None
                        if ekf is not None and ekf.P is not None:
                            row["sigma"] = round(math.sqrt(max(ekf.P[0, 0] + ekf.P[1, 1], 0.0)), 3)
                    elif ns is not None:
                        row["status"] = "ACQUIRING"
                tags.append(row)
            refs = []
            cfg_refs = {r["id"]: r.get("ip") for r in self._cfg_refs()}
            for rid in sorted(set(cfg_refs) | {k[1] for k in self.registry.nodes if k[0] == P.NODE_REF}):
                row, ns = node_row((P.NODE_REF, rid))
                row.update(id=rid, registered=rid in cfg_refs, online=bool(ns and now - ns.last_server_t < 1.0),
                           expected_ip=cfg_refs.get(rid), ip_status=ip_status(cfg_refs.get(rid), self.registry.info((P.NODE_REF, rid), now)))
                if dummy is not None and rid in cfg_refs:
                    ip = cfg_refs[rid] or f"10.42.1.{rid}"
                    row.update(ip=ip, port=40000 + rid, first_seen=self.dummy_since[1], age=0.05, reports=n_dummy, sources=[],
                               multi_source=False, report_hz=20.0, udp_loss=0.0, online=True, ip_status="match" if cfg_refs[rid] else "none")
                refs.append(row)
            return dict(mode="DUMMY" if dummy is not None else self.mode, t=round(now, 2), league=self.league_info(), tags=tags, refs=refs,
                        ip_filter=self.ip_filter, ip_rejected=self.ip_rejected,
                        dummy=dummy is not None,       # ダミーの間は、Tag の取得元・報告・位置が偽（IP・高さの予定は本物の設定）
                        bad_sources=self.registry.bad_sources(), persistent=bool(self.store.path and not self.store.readonly),
                        z_max=C.TAG_Z_MAX)

    def set_tags(self, values: list) -> dict:
        """Tag の高さ（antenna_z [m]）・ロボット名を入れる（校正ページの Tag タブから）。[{id, antenna_z, robot?}]。
        設定にない Tag（報告は来ている）も、これで登録すれば測位が始まる。robot を書かなければ、いまの名前のまま。
        ip は取得元 IP の予定（報告が来る前に登録しておける。空なら予定を消す。書かなければ、いまのまま）。別の Tag と同じ IP は不可。
        高さが変わった Tag は推定器を作り直す（追従が一瞬途切れる）。calibration.json に保存して、次の起動でも使う（リーグごと）。
        おかしな値は ValueError（何も変えない）"""
        new = C.clean_tags(values)
        keep_name = {int(v["id"]) for v in values if "robot" not in v}
        keep_ip = {int(v["id"]) for v in values if "ip" not in v}
        keep_en = {int(v["id"]) for v in values if "enabled" not in v}
        with self.lock:
            cur = {t["id"]: t for t in self.cfg["tags"]}
            for tid, v in new.items():
                if tid in keep_name:
                    v["robot"] = cur[tid].get("robot", "") if tid in cur else ""
                if tid in keep_ip:
                    v["ip"] = cur[tid].get("ip") if tid in cur else None
                if tid in keep_en:
                    v["enabled"] = cur[tid].get("enabled", True) if tid in cur else True
            # 別の Tag と同じ IP は不可（今ある Tag の予定の IP と突き合わせる。何も変える前に調べる）
            ips = {t["id"]: t.get("ip") for t in self.cfg["tags"]}
            ips.update({tid: v.get("ip") for tid, v in new.items()})
            seen_ip = {}
            for tid, ip in sorted(ips.items()):
                if ip:
                    if ip in seen_ip:
                        raise ValueError(f"Tag {seen_ip[ip]} と Tag {tid} が同じ IP（{ip}）です。1 台の RPi は 1 つの Tag です")  # ja: 校正ページに出すエラー文
                    seen_ip[ip] = tid
            for tid, v in new.items():
                self.store.tags[tid] = {k: x for k, x in v.items() if not (k == "ip" and not x) and not (k == "enabled" and x)}   # 保存には、IP の予定があるときと、使わないときだけ入れる
                self._put_cfg_tag(tid, v)
                self.srv.set_tag(tid, v["antenna_z"] if v.get("enabled", True) else None)       # 使わない Tag は推定器を持たない
                if not v.get("enabled", True):
                    self.trails.pop(tid, None)
                    self.out_count.pop(tid, None)
                    self.heading_est.pop(tid, None)
                    self.heading_now.pop(tid, None)
            self.store.save()
        self.note("Tag の高さ・取得元 IP の予定を入力しました: " + ", ".join(  # ja: 校正ページのデバッグ欄に出す文
            f"Tag {i} = {v['antenna_z']:.3f} m" + (f"（{v['robot']}）" if v["robot"] else "") + (f"、IP {v['ip']}" if v.get("ip") else "") + ("、使わない" if v.get("enabled") is False else "")  # ja: 校正ページのデバッグ欄に出す文
            for i, v in sorted(new.items())))
        return {str(i): dict(self.store.tags[i], ip=self.store.tags[i].get("ip"), enabled=self.store.tags[i].get("enabled", True)) for i in sorted(new)}

    def set_ip_filter(self, on) -> bool:
        """true なら、予定の IP から来た Tag の報告だけを使う（予定の IP がない Tag は追跡しない。基準点は対象外）。
        取得元がない（ログの再生）ときは何もしない。calibration.json に保存して次の起動でも使う（リーグごと）"""
        if not isinstance(on, bool):
            raise ValueError("on は true か false にしてください")  # ja: 校正ページに出すエラー文
        with self.lock:
            self.ip_filter = on
            self.store.ip_filter = on
            self.store.save()
        self.note("IP フィルタを " + ("ON" if on else "OFF") + " にしました（" + ("予定の IP から来た Tag の報告だけを使います" if on else "どの IP からの報告も使います") + "）")  # ja: 校正ページのデバッグ欄に出す文
        return on

    def adopt_ips(self, kind="tag", ids=None) -> dict:
        """いま報告が来ている取得元の IP を、予定の IP として保存する（事前登録の近道。RPi をつないだあとに「いまの取得元を予定にする」）。
        kind = "tag" か "ref"、ids = 対象の id（None なら、設定にあって報告が来ているものすべて）。報告が来ていない・設定にない（未登録の）ノードは飛ばす。
        1 つも対象がなければ ValueError。{id: ip} を返す"""
        if kind not in ("tag", "ref"):
            raise ValueError("kind は tag か ref にしてください")  # ja: 校正ページに出すエラー文
        if ids is not None and (not isinstance(ids, list) or any(isinstance(i, bool) or not isinstance(i, int) for i in ids)):
            raise ValueError("ids は id の配列にしてください")  # ja: 校正ページに出すエラー文
        with self.lock:
            now = self.now()
            typ = P.NODE_TAG if kind == "tag" else P.NODE_REF
            cfg = {t["id"]: t for t in self.cfg["tags"]} if kind == "tag" else {r["id"]: r for r in self._cfg_refs()}
            found = {}
            for i in (sorted(cfg) if ids is None else ids):
                info = self.registry.info((typ, i), now) if i in cfg else None
                if info and info["ip"]:
                    found[i] = info["ip"]
        if not found:
            raise ValueError("取得元が分かる（報告が来ている）登録済みのノードがありません")  # ja: 校正ページに出すエラー文
        if kind == "tag":
            self.set_tags([dict(id=i, antenna_z=cfg[i]["antenna_z"], ip=ip) for i, ip in found.items()])
        else:
            values = [dict(r, ip=found[r["id"]]) if r["id"] in found else dict(r) for r in cfg.values()]
            self.calib_set_references(values)
        return {str(i): ip for i, ip in found.items()}

    def tags_revert(self, ids=None):
        """入力した Tag の高さを戻す。ids = 戻す Tag の id（None ならすべて）。設定ファイルにある Tag は設定の高さ・名前に、
        設定になかった Tag は登録が消える（報告が来ていれば、また未登録として台帳に出る）"""
        if ids is not None and (not isinstance(ids, list) or any(isinstance(i, bool) or not isinstance(i, int) for i in ids)):
            raise ValueError("ids は Tag の id の配列にしてください")  # ja: 校正ページに出すエラー文
        with self.lock:
            targets = [i for i in (sorted(self.store.tags) if ids is None else ids) if i in self.store.tags]
            orig = {t["id"]: t for t in self.cfg_tags0}
            for tid in targets:
                del self.store.tags[tid]
                if tid in orig:
                    on = orig[tid].get("enabled", True)
                    self._put_cfg_tag(tid, dict(robot=orig[tid].get("robot", ""), antenna_z=orig[tid]["antenna_z"], ip=orig[tid].get("ip"), enabled=on))
                    self.srv.set_tag(tid, orig[tid]["antenna_z"] if on else None)
                else:
                    self.cfg["tags"] = [t for t in self.cfg["tags"] if t["id"] != tid]
                    self.srv.set_tag(tid, None)
                    self.trails.pop(tid, None)
                    self.out_count.pop(tid, None)
                    self.heading_est.pop(tid, None)
                    self.heading_now.pop(tid, None)
            if targets:
                self.store.save()
        if targets:
            self.note("入力した Tag の高さを戻しました: " + ", ".join(f"Tag {i}" for i in targets))  # ja: 校正ページのデバッグ欄に出す文

    def add_marker(self, label: str):
        with self.lock:
            return self._marker(label)

    def _marker(self, label: str):
        """add_marker の本体（lock を持っているときに呼ぶ）"""
        label = "".join(c for c in str(label).strip()[:32] if c.isprintable()) or "MARK"
        t = self.now()
        self.markers.append((t, label))
        if self.marker_file:
            self.marker_file.write(json.dumps({"t": round(t, 3), "label": label}) + "\n")
            self.marker_file.flush()
        return t, label

    def set_field(self, w, h) -> list:
        """図の大きさ [m] を変える。0.1〜100 m の範囲でなければ ValueError（元のまま）"""
        try:
            w, h = float(w), float(h)
        except (TypeError, ValueError):
            raise ValueError("field must be numbers") from None
        if not (0.1 <= w <= 100 and 0.1 <= h <= 100):      # nan もここで弾く
            raise ValueError("field must be 0.1 to 100 m")
        with self.lock:
            self.field = [round(w, 3), round(h, 3)]
            return list(self.field)

    def reset_baseline(self):
        with self.lock:
            self.srv.twr.reset_baseline()

    # ---- 基準点補正の値 ----
    def _bias_counts(self):
        return tuple(sorted((k, b[1]) for k, b in self.srv.bias.items()))

    def save_bias(self, force: bool = False) -> bool:
        """補正値が変わっていればファイルに保存する（書きかけのファイルを残さないよう、一時ファイル → 名前の変更）。
        force なら、変わっていなくても保存する"""
        if not self.bias_file or self.bias_readonly:
            return False
        with self.lock:
            n = self._bias_counts()
            if not n or (n == self._bias_saved_n and not force):
                return False
            state = self.srv.bias_state()
            state["saved_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        d = os.path.dirname(os.path.abspath(self.bias_file))
        os.makedirs(d, exist_ok=True)
        tmp = self.bias_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=1)
        os.replace(tmp, self.bias_file)
        self._bias_saved_n = n
        self.bias_saved_at = state["saved_at"]
        return True

    def reset_bias(self, ref_id: int | None = None):
        """基準点バイアスを消す。ref_id を指定すれば、その基準点の分だけ"""
        with self.lock:
            if ref_id is not None and int(ref_id) not in self.srv.refs:
                raise ValueError(f"基準点 {ref_id} は設定にありません")  # ja: 校正ページに出すエラー文
            self.srv.reset_bias(ref_id)
            self._bias_saved_n = None
            self.bias_saved_at = None
            self.bias_note = None
            empty = not self.srv.bias
        if self.bias_file and not self.bias_readonly and os.path.exists(self.bias_file):
            os.remove(self.bias_file)              # 残りがあれば、次の保存（5 秒以内）で書き直される
        self.note("基準点バイアスを消しました" if ref_id is None else f"基準点 {int(ref_id)} のバイアスを消しました")  # ja: 校正ページのデバッグ欄に出す文
        if not empty:
            self.save_bias(force=True)

    # ---- 校正ページ -----------------------------------------------------------
    def _twr_inputs(self):
        """DS-TWR の測定値と Anchor 座標のコピー（lock を持っているときに呼ぶ。計算は lock の外でする）"""
        s = self.srv
        return {k: list(v) for k, v in s.twr.samples.items()}, {i: v.copy() for i, v in s.anc.items()}

    def _calib_limits(self):
        cal = self.cfg.get("calibration", {})
        return (int(cal.get("antenna_min_samples", C.ANTENNA_SAMPLES)), int(cal.get("min_samples", 50)),
                float(cal.get("prior_pos_sigma_m", 0.15)), float(cal.get("prior_delay_sigma_m", 0.05)))

    def calib_state(self) -> dict:
        """校正ページの状態。重い計算（最小二乗）は lock の外でする"""
        with self.lock:
            now = self.now()
            s = self.srv
            samples, anc = self._twr_inputs()
            cur = dict(self.store.antenna_current)
            min_bias = s.s["bias_min_samples"]
            refs = []
            for rc in self._cfg_refs():
                rn = s.nodes.get((P.NODE_REF, rc["id"]))
                tab = s.bias_by_ref.get(rc["id"], {})
                refs.append(dict(id=rc["id"], pos=rc["pos"], ip=rc.get("ip"), online=bool(rn and now - rn.last_server_t < 1.0),
                                 pairs=len(tab), ready=sum(1 for b in tab.values() if b[1] >= min_bias),
                                 reports=rn.reports if rn else 0))
            bias = []
            for k, b in sorted(s.bias.items()):
                by = {rid: dict(m=t[k][0], n=t[k][1], ready=t[k][1] >= min_bias) for rid, t in s.bias_by_ref.items() if k in t}
                good = [v["m"] for v in by.values() if v["ready"]]
                bias.append(dict(i=k[0], j=k[1], m=b[0], n=b[1], ready=b[1] >= min_bias, by_ref=by,
                                 spread=(max(good) - min(good)) if len(good) >= 2 else None))
            reference = dict(id=refs[0]["id"], pos=refs[0]["pos"], online=any(x["online"] for x in refs), refs=refs,
                             correction=bool(s.ref_corr), min_samples=min_bias, saved_at=self.bias_saved_at,
                             note=self.bias_note, persistent=bool(self.bias_file and not self.bias_readonly),
                             override=self.store.references is not None, bias=bias)
            static = self.static.status(now)
            points = list(self.store.points)
            tags = [dict(id=t["id"], robot=t.get("robot", ""), z=t.get("antenna_z", 0.0), enabled=t.get("enabled", True)) for t in self.cfg["tags"]]
            anchors = [dict(id=a["id"], pos=list(a["pos"])) for a in self.cfg["anchors"]]
            override = dict(active=self.store.anchors is not None, saved_at=self.store.saved_at,
                            persistent=bool(self.store.path and not self.store.readonly))
            lag = float(s.s.get("output_lag_s", 0.0))
            setup = self._setup_state()
            autocal = dict(epochs=len(self.collector.epochs), min_epochs=self.AUTOCAL_MIN_EPOCHS,
                           nodes={f"{'ref' if k[0] == P.NODE_REF else 'tag'}{k[1]}": sum(1 for e in self.collector.epochs if e["node"] == k)
                                  for k in sorted({e["node"] for e in self.collector.epochs})},
                           twr_pairs=sum(1 for k in s.twr.pair_distances(min_samples=self._calib_limits()[1]) if k[0] in s.anc and k[1] in s.anc),
                           link_correction=bool(s.link_corr), result=self.autocal_result,
                           offsets={str(k): v for k, v in sorted((self.cfg.get("range_offsets") or {}).items())})
        n_ant, n_pos, ps, ds = self._calib_limits()
        rows = C.pair_stats(samples, anc)
        return dict(mode=self.mode, t=round(now, 2), field=list(self.field), anchors=anchors, tags=tags,
                    limits=dict(antenna=n_ant, positions=n_pos), pairs=rows,
                    antenna=C.solve_antenna(rows, anc, cur, n_ant),
                    positions=C.solve_positions(rows, anc, n_pos, ps, ds),
                    override=override, reference=reference, static=static, points=points, output_lag_s=lag,
                    autocal=autocal, setup=setup, venue=dict(self.venue.state(), league=self.league))

    def debug_state(self) -> dict:
        """デバッグ画面用の内部状態"""
        with self.lock:
            s = self.srv
            now = self.now()
            nodes = [dict(type="ref" if k[0] == P.NODE_REF else "tag", id=k[1], reports=ns.reports, records=ns.records,
                          udp_lost=ns.udp_lost, nlos_records=ns.nlos_records, age=round(now - ns.last_server_t, 2),
                          alphas=len(ns.alpha)) for k, ns in sorted(s.nodes.items())]
            anchors = [dict(id=i, count=st["count"], sync_lost=st["sync_lost"], cfg_mismatch=st["cfg_mismatch"],
                            flags=st.get("flags", 0), cfg_ver=st.get("cfg_ver"), n_rx=st.get("n_rx"),
                            age=round(now - st["last_t"], 2) if "last_t" in st else None)
                       for i, st in sorted(s.anchor_status.items())]
            tags = []
            for tc in self.cfg["tags"]:
                ns = s.nodes.get((P.NODE_TAG, tc["id"]))
                ekf = ns.ekf if ns else None
                if ekf is None:
                    continue
                tags.append(dict(id=tc["id"], robot=tc.get("robot", ""), z=ekf.z, tracking=ekf.x is not None,
                                 n_upd=ekf.n_upd, rejects=ekf.rejects, init_buf=len(ekf.init_buf),
                                 x=None if ekf.x is None else round(float(ekf.x[0]), 3),
                                 y=None if ekf.x is None else round(float(ekf.x[1]), 3),
                                 sigma=None if ekf.x is None or ekf.P is None else
                                 round(math.sqrt(max(float(ekf.P[0, 0] + ekf.P[1, 1]), 0.0)), 3)))
            links = []
            for (i, j), (med, n) in sorted(s.twr._median.items()):
                if i not in s.anc or j not in s.anc:
                    continue         # 設定にない Anchor（組を減らしたあとも電波は届く）は出さない
                D = float(np.linalg.norm(s.anc[i] - s.anc[j]))
                links.append(dict(i=i, j=j, median=med, n=n, design=D, excess=None if D is None else med - D))
            conf = dict(cfg_ver=self.cfg["cfg_ver"], league=self.league, anchors=copy.deepcopy(self.cfg["anchors"]),
                        reference=copy.deepcopy(self.cfg["reference"]), references=self._cfg_refs(), solver=copy.deepcopy(self.cfg["solver"]),
                        calibration=copy.deepcopy(self.cfg.get("calibration", {})), tags=copy.deepcopy(self.cfg["tags"]))
            return dict(mode=self.mode, t=round(now, 1), clock=time.strftime("%H:%M:%S"), counters=dict(s.counters),
                        nodes=nodes, anchors=anchors, tags=tags, links=links, config=conf,
                        files=dict(log=self.log_name, bias=self.bias_file or None, bias_readonly=self.bias_readonly,
                                   calib=self.store.path, calib_readonly=self.store.readonly),
                        override=self.store.anchors is not None, packets=self.packets, bytes=self.bytes,
                        events=[dict(t=t, text=x) for t, x in list(self.events)[-100:]])

    def _rebuild_solver(self, keep_bias: bool = False) -> bool:
        """Anchor 座標・測位の設定を変えたあとの作り直し（lock を持っているときに呼ぶ）。
        測位の状態・DS-TWR は捨てる。基準点バイアスは、Anchor 座標を変えたときは捨てる（古い座標で学習した値は使えない）が、
        測位の設定だけを変えたとき（keep_bias）は残す。残せたら True（Anchor・基準点・距離オフセット・リンク補正の有無が
        学習したときと違えば load_bias が断るので、そのときは捨てて False）"""
        state = self.srv.bias_state() if keep_bias else None
        self.srv = Server(self.cfg)
        self._hook_srv()
        self.srv.collector = self.collector
        self.hist.clear()
        self.hist.append((self.now(), self._totals()))       # snapshot() が空の履歴を見ないように
        self.trails.clear()
        self.out_count.clear()
        self.heading_est.clear()
        self.heading_now.clear()
        self.static.cancel()
        if state is not None and self.srv.load_bias(state) is None:
            return True            # 基準点バイアスは残した（保存した値・保存した時刻の表示もそのまま）
        self.bias_loaded = None
        self.bias_saved_at = None
        self.bias_note = None
        self._bias_saved_n = None
        return False

    def _after_rebuild(self):
        if self.bias_file and not self.bias_readonly and os.path.exists(self.bias_file):
            os.remove(self.bias_file)

    def calib_reset_samples(self):
        """アンテナ遅延・座標の校正に使う DS-TWR の測定値を捨てて、数え直す（測位に使う直近の値は残す）"""
        with self.lock:
            self.srv.twr.samples.clear()
        self.note("校正用の DS-TWR の標本を捨てました")  # ja: 校正ページのデバッグ欄に出す文

    def calib_apply_positions(self) -> dict:
        """いまの DS-TWR から求めた Anchor 座標を使い始める。設定ファイルは書き換えず、calibration.json に保存して
        次の起動でも使う。測位の状態と基準点バイアスは作り直し（学習し直し）"""
        with self.lock:
            samples, anc = self._twr_inputs()
        _, n_pos, ps, ds = self._calib_limits()
        sol = C.solve_positions(C.pair_stats(samples, anc), anc, n_pos, ps, ds)
        if not sol["ok"]:
            raise ValueError(sol["reason"])
        new = C.clean_positions({a["id"]: a["solved"] for a in sol["anchors"] if a["solved"]}, set(anc))
        self._use_anchor_positions(new)
        self.note("校正した Anchor 座標を使い始めました（測位の状態と基準点バイアスは作り直し）: " +  # ja: 校正ページのデバッグ欄に出す文
                  ", ".join(f"A{i} ({p[0]:.3f}, {p[1]:.3f})" for i, p in sorted(new.items())))
        return {str(i): p for i, p in new.items()}

    def calib_set_positions(self, values) -> dict:
        """Anchor 座標を手で指定する（校正ページの地図・表から）。{id: [x, y, z]}。書かなかった Anchor は動かさない。
        測定した座標を使い始めるときと同じく、測位の状態と基準点バイアスは作り直し、calibration.json に保存する"""
        with self.lock:
            known = {a["id"] for a in self.cfg["anchors"]}
            merged = {a["id"]: list(a["pos"]) for a in self.cfg["anchors"]}
        new = C.clean_positions(values, known)
        merged.update(new)
        ids = sorted(merged)
        for k, i in enumerate(ids):
            for j in ids[k + 1:]:
                d = math.dist(merged[i], merged[j])
                if d < 0.05:
                    raise ValueError(f"A{i} と A{j} が近すぎます（{d * 100:.1f} cm）。同じ場所には置けません")  # ja: 校正ページに出すエラー文
        self._use_anchor_positions(new)
        self.note("Anchor 座標を指定しました（測位の状態と基準点バイアスは作り直し）: " +  # ja: 校正ページのデバッグ欄に出す文
                  ", ".join(f"A{i} ({p[0]:.3f}, {p[1]:.3f}, {p[2]:.3f})" for i, p in sorted(new.items())))
        return {str(i): p for i, p in sorted(merged.items())}

    def _use_anchor_positions(self, new: dict):
        """{id: [x, y, z]} を使い始める（設定ファイルは書き換えず calibration.json に保存。測位は作り直し）"""
        with self.lock:
            for a in self.cfg["anchors"]:
                if a["id"] in new:
                    a["pos"] = list(new[a["id"]])
            self._rebuild_solver()
            self.store.anchors = {a["id"]: list(a["pos"]) for a in self.cfg["anchors"]}
            self.store.save()
        self._after_rebuild()

    def calib_set_anchors(self, values) -> list:
        """Anchor の組をまるごと置き換える（台数・ID・座標。設定ページから）。追加・削除・移動のどれでもよい。
        測位の状態と基準点バイアスは作り直し、設定ファイルは書き換えず calibration.json に保存して次の起動でも使う"""
        new = C.clean_anchor_set(values)
        ids = [a["id"] for a in new]
        with self.lock:
            if set(ids) != {a["id"] for a in self.cfg["anchors"]}:
                self.collector.clear()            # 集めた観測は、別の組の Anchor のもの
                self.autocal_result = None
            self.cfg["anchors"] = [dict(id=a["id"], pos=list(a["pos"])) for a in new]
            self._rebuild_solver()
            # 設定ファイルと同じ id の並びなら、組の上書きは要らない（座標の上書きだけ）
            self.store.anchor_set = None if set(ids) == {a["id"] for a in self.cfg_anchors0} else ids
            self.store.anchors = {a["id"]: list(a["pos"]) for a in self.cfg["anchors"]}
            self.store.save()
        self._after_rebuild()
        self.note(f"Anchor の組を {len(new)} 台にしました（測位の状態と基準点バイアスは作り直し）: " +  # ja: 校正ページのデバッグ欄に出す文
                  ", ".join(f"A{a['id']} ({a['pos'][0]:.3f}, {a['pos'][1]:.3f}, {a['pos'][2]:.3f})" for a in new))
        return [dict(id=a["id"], pos=list(a["pos"])) for a in new]

    @staticmethod
    def _solver_cast(sp: dict, v):
        if sp["kind"] == "bool":
            return bool(v)
        return int(round(float(v))) if sp["kind"] == "int" else float(v)

    def _solver_rows(self) -> list:
        """設定ページの「測位の設定」（lock を持っているときに呼ぶ）。value はいまの値、default は設定ファイルの値"""
        rows = []
        for sp in C.SOLVER_SPECS:
            raw = self.cfg["solver"].get(sp["key"], sp["default"])
            d_raw = self.cfg_solver0[sp["key"]]
            rows.append(dict(sp, value=self._solver_cast(sp, raw), default=self._solver_cast(sp, d_raw), changed=bool(raw != d_raw)))
        return rows

    # 測位を作り直さずに、動いている推定器へそのまま渡せる設定（推定器が使うたびに読む値。ロボットの加速度の想定・TDoA の雑音・NLOS・外れ値のゲート）。
    # 変えても追跡・推定・向き・軌跡・基準点バイアスは保たれる。出力の周期・なめらかさ・Anchor の外に許す幅・補正のスイッチは、推定器が起動時に
    # 持つ値（または基準点バイアスの意味が変わる値）なので、今までどおり作り直す
    HOT_SOLVER_KEYS = frozenset(["accel_sigma", "max_speed_mps", "meas_sigma_m", "nlos_sigma_scale", "nlos_db_threshold", "gate_chi2"])

    def calib_set_solver(self, values) -> list:
        """測位の設定を変える（設定ページから。一部だけでよい）。測位の状態は作り直すが、学習した基準点バイアスは残す。
        設定ファイルは書き換えず calibration.json に保存して次の起動でも使う。設定ファイルの値と同じにした項目は上書きから外す"""
        new = C.clean_solver(values)
        if not new:
            raise ValueError("変える設定がありません")  # ja: 校正ページに出すエラー文
        with self.lock:
            for k, v in new.items():
                self.cfg["solver"][k] = v
                if v == self.cfg_solver0[k]:
                    self.store.solver.pop(k, None)
                else:
                    self.store.solver[k] = v
            hot = set(new) <= self.HOT_SOLVER_KEYS     # 動いている推定器がそのまま使う設定だけなら、測位の状態を作り直さない（self.cfg["solver"] を推定器も読んでいる）
            kept = True if hot else self._rebuild_solver(keep_bias=True)
            self.store.save()
            rows = self._solver_rows()
        if not kept:
            self._after_rebuild()
        self.note("測位の設定を変えました（" + ("測位の状態はそのまま" if hot else "測位の状態は作り直し、" + ("基準点バイアスは残しました" if kept else "基準点バイアスは使えなくなったので消しました")) +  # ja: 校正ページのデバッグ欄に出す文
                  "）: " + ", ".join(f"{k}={v:g}" if not isinstance(v, bool) else f"{k}={'ON' if v else 'OFF'}" for k, v in new.items()))
        return rows

    def calib_revert_solver(self, keys=None) -> list:
        """測位の設定を設定ファイルの値に戻す（keys を省くと全部）。測位の状態は作り直し、基準点バイアスは残す"""
        if keys is None:
            keys = [sp["key"] for sp in C.SOLVER_SPECS]
        elif not isinstance(keys, list) or any(k not in C.SOLVER_SPEC_BY_KEY for k in keys):
            raise ValueError("keys は設定名の配列にしてください")  # ja: 校正ページに出すエラー文
        with self.lock:
            for k in keys:
                self.cfg["solver"][k] = copy.deepcopy(self.cfg_solver0[k])
                self.store.solver.pop(k, None)
            hot = bool(keys) and set(keys) <= self.HOT_SOLVER_KEYS
            kept = True if hot else self._rebuild_solver(keep_bias=True)
            self.store.save()
            rows = self._solver_rows()
        if not kept:
            self._after_rebuild()
        self.note("測位の設定を設定ファイルの値に戻しました" + ("（測位の状態はそのまま）" if hot else "") + ": " + (", ".join(keys) if keys else "なし"))  # ja: 校正ページのデバッグ欄に出す文
        return rows

    def calib_set_field(self, w, h) -> list:
        """フィールドの図の大きさを変えて保存する（設定ページから。図だけ。測位には使わない）"""
        size = C.clean_field([w, h])
        with self.lock:
            self.field = size
            self.store.field = None if size == self.field0 else list(size)
            self.store.save()
        self.note(f"フィールドの大きさを {size[0]:g} × {size[1]:g} m にしました")  # ja: 校正ページのデバッグ欄に出す文
        return list(size)

    def calib_revert_field(self) -> list:
        with self.lock:
            self.field = list(self.field0)
            self.store.field = None
            self.store.save()
        self.note("フィールドの大きさを設定ファイルの値に戻しました")  # ja: 校正ページのデバッグ欄に出す文
        return list(self.field)

    def _setup_state(self) -> dict:
        """設定ページの「いま変えられるもの」（lock を持っているときに呼ぶ。形は docs/SETUP_API.md）"""
        cur = [dict(id=a["id"], pos=list(a["pos"])) for a in self.cfg["anchors"]]
        cfg0 = [dict(id=a["id"], pos=list(a["pos"])) for a in self.cfg_anchors0]

        def key(rows):
            return sorted((r["id"], tuple(round(float(v), 4) for v in r["pos"])) for r in rows)
        return dict(
            anchors=cur, anchors_config=cfg0, anchors_overridden=key(cur) != key(cfg0),
            anchor_limits=dict(min=C.ANCHOR_MIN, max=C.ANCHOR_MAX, min_gap_m=C.ANCHOR_MIN_GAP_M, id_max=C.ANCHOR_ID_MAX,
                               z_max=C.ANCHOR_Z_MAX),
            field=list(self.field), field_config=list(self.field0), field_overridden=list(self.field) != list(self.field0),
            solver=self._solver_rows(), solver_groups=copy.deepcopy(C.SOLVER_GROUPS))

    def calib_revert_positions(self):
        """校正した Anchor 座標をやめて、設定ファイルの座標に戻す"""
        with self.lock:
            if {a["id"] for a in self.cfg["anchors"]} != {a["id"] for a in self.cfg_anchors0}:
                self.collector.clear()            # 集めた観測は、別の組の Anchor のもの
                self.autocal_result = None
            self.cfg["anchors"] = copy.deepcopy(self.cfg_anchors0)
            if self.cfg_offsets0 is None:
                self.cfg.pop("range_offsets", None)
            else:
                self.cfg["range_offsets"] = copy.deepcopy(self.cfg_offsets0)
            self._rebuild_solver()
            self.store.anchors = None
            self.store.anchor_set = None
            self.store.offsets = None
            self.store.save()
        self._after_rebuild()
        self.note("Anchor の組・座標（と自己校正の距離オフセット）を設定ファイルの値に戻しました（測位の状態と基準点バイアスは作り直し）")  # ja: 校正ページのデバッグ欄に出す文

    # ---- 自動校正（測量なし。simulator/uwbsim/selfcal.py）----
    AUTOCAL_MIN_EPOCHS = 150

    def autocal_run(self, use_rough: bool = True) -> dict:
        """集めた観測（Tag・基準点を動かして貯めた TDoA）と Anchor 間の DS-TWR から、Anchor の座標と距離のオフセットを計算して、
        結果を提案として持つ（使い始めるのは autocal_apply）。数秒かかることがあるので、lock を持たずに計算する。
        use_rough: 設定の座標に向き・反転・原点を合わせる（なければ、約束の向き: A0 が原点・A1 が +x・四隅の外側 anchor_margin_m）"""
        with self.lock:
            epochs = self.collector.snapshot()
            n_pos = self._calib_limits()[1]
            anchors = [dict(id=a["id"], pos=list(a["pos"])) for a in self.cfg["anchors"]]
            ids = {a["id"] for a in anchors}
            twr = {k: v[0] for k, v in self.srv.twr.pair_distances(min_samples=n_pos).items() if k[0] in ids and k[1] in ids}
            margin = float(self.cfg.get("calibration", {}).get("anchor_margin_m", 0.3))
            sol = self.cfg["solver"]
        z = {a["id"]: float(a["pos"][2]) for a in anchors}
        rough = {a["id"]: a["pos"] for a in anchors} if use_rough else None
        res = SC.calibrate(twr, epochs, z, rough=rough, margin_m=margin, sigma_tdoa=float(sol.get("meas_sigma_m", 0.08)))
        out = dict(ok=bool(res["ok"]), reason=res.get("reason", ""), stage=res.get("stage", ""), use_rough=bool(use_rough),
                   at=time.strftime("%H:%M:%S"), n_epochs=len(epochs), n_twr_pairs=len(twr), anchors=[])
        q = res.get("quality") or dict(verdict="poor", reasons=[res.get("reason") or "計算できませんでした"])  # ja: 校正ページに出すエラー文
        out.update(verdict=q["verdict"], reasons=q["reasons"], coverage=q.get("coverage"),
                   rms_tdoa_mm=None if q.get("rms_tdoa") is None else q["rms_tdoa"] * 1000,
                   consistency_mm=None if res.get("consistency_m") is None else res["consistency_m"] * 1000,
                   applied=False)
        if res["ok"]:
            sig = q.get("sigma") or {}
            for a in anchors:
                p = res["pos"].get(a["id"])
                out["anchors"].append(dict(
                    id=a["id"], config=a["pos"], solved=None if p is None else [round(p[0], 4), round(p[1], 4), a["pos"][2]],
                    move_mm=None if p is None else float(np.hypot(p[0] - a["pos"][0], p[1] - a["pos"][1])) * 1000,
                    sigma_cm=None if a["id"] not in sig else float(sig[a["id"]]) * 100,
                    offset_mm=res["offsets"].get(a["id"], 0.0) * 1000))
        with self.lock:
            self.autocal_result = out
        self.note(f"自動校正を計算しました: {out['stage']}、判定 {out['verdict']}、エポック {len(epochs)} 個、Anchor 間距離 {len(twr)} ペア")  # ja: 校正ページのデバッグ欄に出す文
        return out

    def autocal_apply(self, force: bool = False) -> dict:
        """autocal_run の結果の座標・距離オフセットを使い始める（設定ファイルは書き換えず calibration.json に保存して次の起動でも使う）。
        判定が poor のときは force でないと使わない。測位の状態と基準点バイアスは作り直し（学習し直し）"""
        with self.lock:
            r = self.autocal_result
        if r is None or not r["ok"]:
            raise ValueError("先に「計算する」を実行してください")  # ja: 校正ページに出すエラー文
        if r.get("applied"):
            raise ValueError("この結果はすでに使っています")  # ja: 校正ページに出すエラー文
        if r["verdict"] == "poor" and not force:
            raise ValueError("判定が poor です（" + " / ".join(r["reasons"]) + "）。それでも使うときは force を指定してください")  # ja: 校正ページに出すエラー文
        new = C.clean_positions({a["id"]: a["solved"] for a in r["anchors"] if a["solved"]}, {a["id"] for a in self.cfg["anchors"]})
        offs = {a["id"]: round(a["offset_mm"] / 1000, 5) for a in r["anchors"] if a["solved"]}
        with self.lock:
            for a in self.cfg["anchors"]:
                if a["id"] in new:
                    a["pos"] = list(new[a["id"]])
            self.cfg["range_offsets"] = dict(offs)
            self._rebuild_solver()
            self.store.anchors = {a["id"]: list(a["pos"]) for a in self.cfg["anchors"]}
            self.store.offsets = dict(offs)
            self.store.save()
            self.autocal_result = dict(r, applied=True)
        self._after_rebuild()
        self.note("自動校正の結果を使い始めました（測位の状態と基準点バイアスは作り直し）: " +  # ja: 校正ページのデバッグ欄に出す文
                  ", ".join(f"A{i} ({p[0]:.3f}, {p[1]:.3f})" for i, p in sorted(new.items())) +
                  "。距離のオフセット [mm]: " + ", ".join(f"A{i} {v * 1000:+.0f}" for i, v in sorted(offs.items())))  # ja: 校正ページのデバッグ欄に出す文
        return dict(positions={str(i): p for i, p in new.items()}, offsets={str(i): v for i, v in offs.items()})

    def autocal_clear(self):
        """集めた観測を捨てて、数え直す（Anchor を置き直したあとなど）"""
        with self.lock:
            self.collector.clear()
            self.autocal_result = None
        self.note("自動校正用の観測を捨てました")  # ja: 校正ページのデバッグ欄に出す文

    def calib_set_references(self, values) -> list:
        """基準点の一覧（[{id, pos, ip?}]）を入れ替える。ip（取得元 IP の予定）を書かなければ、いまのまま。位置が変わった（または新しい）基準点の学習済みバイアスは捨て、
        同じものは残す。測位は作り直さない。設定ファイルは書き換えず、calibration.json に保存して次の起動でも使う"""
        new = C.clean_references(values)
        with self.lock:
            cur_ip = {r["id"]: r.get("ip") for r in self._cfg_refs()}
            for r in new:                              # ip を書かなかった基準点は、取得元 IP の予定をそのまま残す
                if "ip" not in r and cur_ip.get(r["id"]):
                    r["ip"] = cur_ip[r["id"]]
            self._set_cfg_refs(new)
            self.srv.set_references(new)
            self.static.cancel()
            self.store.references = self._cfg_refs()
            self.store.save()
            self._bias_saved_n = None
            empty = not self.srv.bias
        if empty and self.bias_file and not self.bias_readonly and os.path.exists(self.bias_file):
            os.remove(self.bias_file)
        self.note("基準点を変更しました: " + ", ".join(f"{r['id']} ({r['pos'][0]:.3f}, {r['pos'][1]:.3f}, {r['pos'][2]:.3f})" for r in new))  # ja: 校正ページのデバッグ欄に出す文
        return new

    def calib_revert_references(self):
        """校正ページで決めた基準点をやめて、設定ファイルの基準点に戻す"""
        with self.lock:
            self._set_cfg_refs(self.cfg_refs0)
            self.srv.set_references(self.cfg_refs0)
            self.store.references = None
            self.store.save()
            self._bias_saved_n = None
        self.note("基準点を設定ファイルの値に戻しました")  # ja: 校正ページのデバッグ欄に出す文

    def set_antenna_current(self, values: dict):
        """今のアンテナ遅延の設定値（Tab5 のコンソールで入れた値）を覚える"""
        new = C.clean_antenna(values)
        with self.lock:
            self.store.antenna_current.update(new)
            self.store.save()
        self.note("今のアンテナ遅延の設定値を保存しました: " + ", ".join(f"A{i}={v}" for i, v in sorted(new.items())))  # ja: 校正ページのデバッグ欄に出す文

    def set_points(self, values: list):
        new = C.clean_points(values)
        with self.lock:
            self.store.points = new
            self.store.save()

    def set_ref_correction(self, on: bool):
        """基準点補正の ON / OFF（比べるための一時的な切り替え。保存せず、起動し直すと設定どおりに戻る）"""
        with self.lock:
            self.srv.ref_corr = bool(on)
            self.cfg["solver"]["reference_correction"] = bool(on)
        self.note(f"基準点補正を {'ON' if on else 'OFF'} にしました")  # ja: 校正ページのデバッグ欄に出す文

    # ---- 静止点の精度 ----
    def static_start(self, tag, label, x, y, duration_s=30.0, settle_s=3.0) -> str:
        with self.lock:
            tag = int(tag)
            if not any(t["id"] == tag for t in self.cfg["tags"]):
                raise ValueError(f"Tag {tag} は設定にありません")  # ja: 校正ページに出すエラー文
            s = self.srv
            meta = dict(ref_corr=bool(s.ref_corr), link_corr=bool(s.link_corr),
                        bias_pairs=sum(1 for b in s.bias.values() if b[1] >= s.s["bias_min_samples"]),
                        lag=float(s.s.get("output_lag_s", 0.0)))
            label = self.static.start(self.now(), tag, label, x, y, duration_s, settle_s, meta)
            self._marker(label)            # ログの区切りも入れる（fieldtest/evaluate_points.py でも同じ点を評価できる）
        self.note(f"静止点の測定を開始 {label}: Tag {tag}、位置 ({float(x):.3f}, {float(y):.3f}) m、{float(duration_s):g} 秒")  # ja: 校正ページのデバッグ欄に出す文
        return label

    def static_cancel(self):
        with self.lock:
            a = self.static.active
            self.static.cancel()
            if a is not None:
                self._marker("MOVE")
        if a is not None:
            self.note(f"静止点の測定を中止 {a['label']}")  # ja: 校正ページのデバッグ欄に出す文

    def static_clear(self):
        with self.lock:
            self.static.clear()

    def _static_done(self, r: dict):
        """測定が終わったとき（lock を持っているときに呼ぶ）。持ち上げる前提で MOVE の区切りを入れて、結果を保存する"""
        self._marker("MOVE")
        if self.points_file:
            self.points_file.write(json.dumps({k: v for k, v in r.items() if k != "scatter"}) + "\n")
            self.points_file.flush()
        self.events.append((time.strftime("%H:%M:%S"),
                            f"静止点の測定が終わりました {r['label']}: " + (f"RMS {r['rms'] * 1000:.0f} mm、偏り {r['bias'] * 1000:.0f} mm、"  # ja: 校正ページのデバッグ欄に出す文
                                                                 f"{r['n']} 回" if r["ok"] else r["reason"])))  # ja: 校正ページのデバッグ欄に出す文


# ---------------------------------------------------------------------------
def udp_loop(live: Live, host: str, port: int):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
    s.bind((host, port))
    print(f"Listening on UDP {host}:{port}", flush=True)
    while True:
        data, addr = s.recvfrom(65535)
        try:
            live.feed(data, addr=addr)
        except Exception:        # 1 つの報告の処理に失敗しても、受信は止めない（生ログには書いてある）
            live.feed_errors += 1
            if live.feed_errors <= 5 or live.feed_errors % 1000 == 0:
                print(f"ERROR: failed to process a report (#{live.feed_errors}); the packet is in the raw log, receiving continues",
                      file=sys.stderr, flush=True)
                traceback.print_exc()


def replay_loop(live: Live, path: str, speed: float, loop: bool, start: float = 0.0):
    log = P.read_log(path)
    if start > 0 and log:
        t_first = log[0][0]
        log = [(t, b) for t, b in log if t >= t_first + start]   # 途中から（それより前は使わない）
    if not log:
        print("ERROR: nothing to replay (the log is empty)", flush=True)
        return
    print(f"Replay: {path} ({len(log)} packets, speed x{speed:g}, from {start:g} s)", flush=True)
    while True:
        t_log0 = log[0][0]
        t_wall0 = live.now()
        for t, b in log:
            target = t_wall0 + (t - t_log0) / speed
            d = target - live.now()
            if d > 0:
                time.sleep(d)
            live.feed(b)
        if not loop:
            print("Replay finished", flush=True)
            return
        with live.lock:      # 最初から再生し直すときは、状態をリセットする
            live.srv = Server(live.cfg)
            live._hook_srv()
            live.srv.collector = live.collector
            if live.bias_loaded is not None:
                live.srv.load_bias(live.bias_loaded)
            live.hist.clear()
            live.trails.clear()
            live.out_count.clear()
            live.heading_est.clear()
            live.heading_now.clear()


def calib_action(live: Live, name: str, body: dict) -> dict:
    """POST /api/calib/<name> の本体（HTTP なしでテストできるようにここに置く）。
    値がおかしければ ValueError、知らない操作なら KeyError"""
    if name == "reset_samples":
        live.calib_reset_samples()
        return {}
    if name == "apply_positions":
        return dict(positions=live.calib_apply_positions())
    if name == "set_positions":
        return dict(positions=live.calib_set_positions(body.get("values")))
    if name == "revert_positions":
        live.calib_revert_positions()
        return {}
    if name == "set_anchors":
        return dict(anchors=live.calib_set_anchors(body.get("anchors")))
    if name == "set_solver":
        return dict(solver=live.calib_set_solver(body.get("values")))
    if name == "revert_solver":
        return dict(solver=live.calib_revert_solver(body.get("keys")))
    if name == "field":
        return dict(field=live.calib_set_field(body.get("w"), body.get("h")))
    if name == "revert_field":
        return dict(field=live.calib_revert_field())
    if name == "settings_import":
        return dict(applied=live.settings_import(body.get("data")))
    if name == "preset_save":
        return live.preset_save(body.get("name"))
    if name == "preset_load":
        return live.preset_load(body.get("name"))
    if name == "preset_delete":
        return live.preset_delete(body.get("name"))
    if name == "autocal_run":
        return dict(result=live.autocal_run(bool(body.get("use_rough", True))))
    if name == "autocal_apply":
        return live.autocal_apply(bool(body.get("force", False)))
    if name == "autocal_clear":
        live.autocal_clear()
        return {}
    if name == "antenna_current":
        live.set_antenna_current(body.get("values"))
        return {}
    if name == "reference_correction":
        live.set_ref_correction(bool(body.get("on")))
        return {}
    if name == "reset_bias":
        live.reset_bias(body.get("id"))
        return {}
    if name == "references":
        return dict(references=live.calib_set_references(body.get("values")))
    if name == "revert_references":
        live.calib_revert_references()
        return {}
    if name == "save_bias":
        return dict(saved=live.save_bias(force=True))
    if name == "points":
        live.set_points(body.get("points"))
        return {}
    if name == "tags":
        return dict(tags=live.set_tags(body.get("values")))
    if name == "tags_revert":
        live.tags_revert(body.get("ids"))
        return {}
    if name == "ip_filter":
        return dict(ip_filter=live.set_ip_filter(body.get("on")))
    if name == "adopt_ips":
        return dict(adopted=live.adopt_ips(body.get("kind", "tag"), body.get("ids")))
    if name == "static_start":
        return dict(label=live.static_start(body.get("tag"), body.get("label", "P"), body.get("x"), body.get("y"),
                                            body.get("duration", 30.0), body.get("settle", 3.0)))
    if name == "static_cancel":
        live.static_cancel()
        return {}
    if name == "static_clear":
        live.static_clear()
        return {}
    raise KeyError(name)


def make_handler(live: Live):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json_body(self) -> dict:
            """校正 API の本体を読む。別のサイトのページからの POST（フォームなど）を断るため、application/json だけ受け付ける
            （ブラウザは別のサイトからこの型を送るとき事前確認をするが、このサーバは応えないので届かない）"""
            if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
                raise ValueError("Content-Type must be application/json")
            n = int(self.headers.get("Content-Length") or 0)
            if n > 1048576:
                raise ValueError("request body is too large")
            obj = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(obj, dict):
                raise ValueError("request body must be a JSON object")
            return obj

        def _send(self, code, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _venue(self, method: str):
            """/api/venue/*（会場シミュレータとの連携）。POST は application/json だけ（校正 API と同じ）"""
            try:
                body = self._json_body() if method == "POST" else None
            except (ValueError, TypeError) as e:
                return self._send(400, json.dumps({"ok": False, "error": str(e)}).encode(), "application/json")
            code, out = VL.handle(live, method, self.path.split("?")[0], body, self.client_address[0], self.server.server_address[1])
            return self._send(code, json.dumps(out).encode(), "application/json")

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                with open(os.path.join(WEB, "index.html"), "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if self.path in ("/calibration", "/calibration/", "/setup", "/setup/"):     # 設定ページ（/setup が今の名前。/calibration は今までの名前）
                with open(os.path.join(WEB, "calibration.html"), "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if self.path == "/field3d.json":      # フィールド CAD の部品（3D 表示用。simulator/tools/step_boxes.py で作る）
                # CAD があるのはリーグによる（CoRE-2 だけ）。ないリーグは 404 で、ダッシュボードは field.yaml 系の箱で描く
                name = LG.field3d_file(live.leagues, live.league)
                p = os.path.join(WEB, name) if name else ""
                if p and os.path.isfile(p):
                    with open(p, "rb") as f:
                        return self._send(200, f.read(), "application/json")
                return self._send(404, b'{"ok":false,"error":"no field CAD parts for this league"}', "application/json")
            if self.path == "/api/team-alliances":     # チームコード → 同盟と赤/青サイド（web/teams/alliances.json。試合ごとにサイドが変わるので人が書き換える。なければ 404）
                p = os.path.join(WEB, "teams", "alliances.json")
                if os.path.isfile(p):
                    with open(p, "rb") as f:
                        return self._send(200, f.read(), "application/json")
                return self._send(404, b'{"ok":false,"error":"no alliances file"}', "application/json")
            if self.path.startswith("/team-logo/"):     # チームのロゴ（web/teams/<チームコード>.png。ロボット名のチームコードと同じ名前。なければ 404 で、画面はロゴなしで描く）
                m = re.fullmatch(r"/team-logo/([A-Za-z0-9_-]{1,24})\.png", self.path)
                p = os.path.join(WEB, "teams", m.group(1).upper() + ".png") if m else ""
                if p and os.path.isfile(p):
                    with open(p, "rb") as f:
                        return self._send(200, f.read(), "image/png")
                return self._send(404, b'{"ok":false,"error":"no logo for this team"}', "application/json")
            if self.path == "/core-logo.png":     # CoRE のロゴ（公式サイトの横長ロゴ。ダッシュボード・校正ページのヘッダー）
                with open(os.path.join(WEB, "core-logo.png"), "rb") as f:
                    return self._send(200, f.read(), "image/png")
            if self.path == "/api/calib":
                return self._send(200, json.dumps(live.calib_state()).encode(), "application/json")
            if self.path == "/api/presets":      # 名前をつけた設定の保存の一覧
                return self._send(200, json.dumps(live.presets_state()).encode(), "application/json")
            if self.path == "/api/settings/export":    # 設定ページの設定を 1 つのファイルにして渡す（ブラウザが保存する）
                body = json.dumps(live.settings_export(), indent=1, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Disposition",
                                 f'attachment; filename="uwb-settings_{live.league}_{time.strftime("%Y%m%d-%H%M%S")}.json"')
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path.startswith("/api/venue/"):    # 会場シミュレータとの連携（docs/VENUE_LINK.md）
                return self._venue("GET")
            if self.path == "/api/debug":
                return self._send(200, json.dumps(live.debug_state()).encode(), "application/json")
            if self.path.split("?")[0] in ("/api/signal", "/api/signal.csv", "/api/signal/saved"):   # 受信電波強度のマップ
                route = self.path.split("?")[0]
                q = self.path.partition("?")[2]
                a = dict(kv.split("=", 1) for kv in q.split("&") if "=" in kv)
                if route == "/api/signal/saved":
                    return self._send(200, json.dumps(dict(saved=live.signal_saved_list())).encode(), "application/json")
                try:
                    aid = int(a["anchor"]) if a.get("anchor") not in (None, "", "all") else None
                    smap = live.signal_saved_load(urllib.parse.unquote(a["saved"])) if a.get("saved") else live.sigmap
                except ValueError as e:
                    return self._send(400, json.dumps({"ok": False, "error": str(e)}).encode(), "application/json")
                except OSError:
                    return self._send(404, b'{"ok":false,"error":"no such saved map"}', "application/json")
                if smap is live.sigmap:
                    live.sigmap.set_field(live.field)
                e = smap.export(aid)
                if route == "/api/signal.csv":      # x, y（マスの中心 [m]）, dBm。測ったマスだけ
                    rows = ["x_m,y_m,dbm"] + [f"{(ix + .5) * e['cell']:.3f},{(iy + .5) * e['cell']:.3f},{v}"
                                              for iy, row in enumerate(e["cells"]) for ix, v in enumerate(row) if v is not None]
                    return self._send(200, ("\n".join(rows) + "\n").encode(), "text/csv")
                e["weak"] = smap.weak_cells(aid)       # -90 dBm より弱いマスの数
                e["weak_below_dbm"] = -90
                return self._send(200, json.dumps(e).encode(), "application/json")
            if self.path.startswith("/api/matches"):           # 試合の区間（一覧・レポート・切り出したログ）
                parts = self.path.split("?")[0].strip("/").split("/")       # ["api", "matches", id, file]
                if len(parts) == 2:
                    with live.lock:
                        return self._send(200, json.dumps(dict(matches=live.matches.list(), state=live.matches.state())).encode(), "application/json")
                if len(parts) == 4:
                    mid, fname = parts[2], parts[3]
                    with live.lock:
                        rpt = live.matches.report(mid) if fname.startswith("report") else None
                        raw = live.matches.ensure_cut(mid) if fname == "raw.log" else None
                    if fname.startswith("report"):
                        if rpt is None:
                            return self._send(404, b'{"ok":false,"error":"no report"}', "application/json")
                        if fname == "report.json":
                            return self._send(200, json.dumps(rpt).encode(), "application/json")
                        if fname == "report.csv":
                            return self._send(200, MT.report_csv(rpt).encode(), "text/csv")
                        if fname == "report.html":
                            return self._send(200, MT.report_html(rpt).encode(), "text/html; charset=utf-8")
                    if fname == "raw.log" and raw:
                        with open(raw, "rb") as f:
                            return self._send(200, f.read(), "application/octet-stream")
                return self._send(404, b'{"ok":false,"error":"not found"}', "application/json")
            if self.path == "/api/tags":         # Tag・基準点ノードの台帳（取得元の IP・高さ・状態）
                return self._send(200, json.dumps(live.tags_state()).encode(), "application/json")
            if self.path.startswith("/fonts/"):
                p = os.path.join(WEB, self.path.lstrip("/"))
                if os.path.isfile(p) and os.path.realpath(p).startswith(os.path.realpath(WEB)):
                    with open(p, "rb") as f:
                        return self._send(200, f.read(), "font/ttf")
            if self.path == "/api/state":
                return self._send(200, json.dumps(live.snapshot()).encode(), "application/json")
            if self.path == "/api/robots":       # 配信フレーム（docs/API.md）。配信の周期を待たず、今の値を返す
                if live.pub is None:
                    return self._send(503, b'{"ok":false,"error":"distribution is off"}', "application/json")
                return self._send(200, live.pub.data or b"{}", "application/json")
            if self.path == "/api/distribution/robots":     # いまの指定（null は全ロボット）
                if live.pub is None:
                    return self._send(503, b'{"ok":false,"error":"distribution is off"}', "application/json")
                return self._send(200, json.dumps({"robots": live.pub.only_list()}).encode(), "application/json")
            if self.path == "/ws":               # WebSocket: 配信フレームを新しく出るたびに送る
                if live.pub is None:
                    return self._send(503, b"distribution is off", "text/plain")
                return PUB.serve_ws(self, live.pub)
            if self.path == "/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    while True:
                        self.wfile.write(b"data: " + json.dumps(live.snapshot()).encode() + b"\n\n")
                        self.wfile.flush()
                        time.sleep(0.2)
                except (BrokenPipeError, ConnectionResetError):
                    return
            self._send(404, b"not found", "text/plain")

        def do_POST(self):
            if self.path.startswith("/api/calib/"):
                try:
                    out = calib_action(live, self.path[len("/api/calib/"):], self._json_body())
                except KeyError:
                    return self._send(404, '{"ok":false,"error":"unknown action"}'.encode(), "application/json")
                except (ValueError, TypeError, AttributeError, OSError) as e:
                    return self._send(400, json.dumps({"ok": False, "error": str(e)}).encode(), "application/json")
                return self._send(200, json.dumps(dict(ok=True, **out)).encode(), "application/json")
            if self.path.startswith("/api/venue/"):
                return self._venue("POST")
            if self.path == "/api/league":        # {"league": "core-1"}。リーグ（CoRE-1 / CoRE-2）を切り替える
                try:
                    name = live.switch_league(self._json_body().get("league"))
                except (ValueError, TypeError, AttributeError, OSError) as e:
                    return self._send(400, json.dumps({"ok": False, "error": str(e)}).encode(), "application/json")
                return self._send(200, json.dumps({"ok": True, "league": name}).encode(), "application/json")
            if self.path == "/api/distribution/robots":     # {"robots": ["RKGR", "TKG", 3]} か {"robots": null}。配信するロボットを指定する（null は全ロボット）
                if live.pub is None:
                    return self._send(503, b'{"ok":false,"error":"distribution is off"}', "application/json")
                try:
                    live.pub.set_only(self._json_body().get("robots"))
                except (ValueError, TypeError, AttributeError) as e:
                    return self._send(400, json.dumps({"ok": False, "error": str(e)}).encode(), "application/json")
                live.note("Distribution: " + ("all robots" if live.pub.only is None else "only " + ", ".join(live.pub.only_list())))
                return self._send(200, json.dumps({"ok": True, "robots": live.pub.only_list()}).encode(), "application/json")
            if self.path == "/api/settings/reload":     # 設定ファイル・校正ファイルをディスクから読み直す（サーバを止めない）
                try:
                    res = live.reload_settings()
                except (ValueError, OSError) as e:
                    return self._send(400, json.dumps({"ok": False, "error": str(e)}).encode(), "application/json")
                return self._send(200, json.dumps(dict(ok=True, **res)).encode(), "application/json")
            if self.path == "/api/tags/reset":     # {"tags": [1, 2]}。選んだ Tag の測位をやり直す（ほかの Tag・校正はそのまま）
                try:
                    ids = self._json_body().get("tags")
                    if not isinstance(ids, list):
                        raise ValueError("tags must be a list of tag IDs")
                    done = live.reset_tags(ids)
                except (ValueError, TypeError, AttributeError) as e:
                    return self._send(400, json.dumps({"ok": False, "error": str(e)}).encode(), "application/json")
                return self._send(200, json.dumps({"ok": True, "reset": done}).encode(), "application/json")
            if self.path == "/api/dummy":          # {"on": true}。ダミー（動くロボットの偽の位置）を入れる・切る
                try:
                    st = live.set_dummy(self._json_body().get("on"))
                except DummyUnavailable as e:
                    return self._send(409, json.dumps({"ok": False, "error": str(e)}).encode(), "application/json")
                except (ValueError, TypeError, AttributeError) as e:
                    return self._send(400, json.dumps({"ok": False, "error": str(e)}).encode(), "application/json")
                return self._send(200, json.dumps({"ok": True, "dummy": st}).encode(), "application/json")
            if self.path in ("/api/match/start", "/api/match/stop"):       # 試合の区間を手で区切る
                try:
                    m = live.match_start(str(self._json_body().get("label", ""))) if self.path.endswith("start") else live.match_stop()
                except (ValueError, TypeError, AttributeError) as e:
                    return self._send(409, json.dumps({"ok": False, "error": str(e)}).encode(), "application/json")
                return self._send(200, json.dumps({"ok": True, "id": m["id"]}).encode(), "application/json")
            if self.path == "/api/matches/replay":             # {"id": "m_..."}。その試合だけを別のサーバで再生する
                try:
                    r = live.match_replay(str(self._json_body().get("id", "")))
                except KeyError:
                    return self._send(404, b'{"ok":false,"error":"unknown match"}', "application/json")
                except (ValueError, OSError, TypeError, AttributeError) as e:
                    return self._send(409, json.dumps({"ok": False, "error": str(e)}).encode(), "application/json")
                return self._send(200, json.dumps(dict(ok=True, **r)).encode(), "application/json")
            if self.path in ("/api/signal/reset", "/api/signal/save"):      # 電波強度のマップを消す（Anchor を動かした後など）・名前をつけて保存
                try:
                    body = self._json_body()
                    if self.path.endswith("reset"):
                        live.sigmap.reset()
                        return self._send(200, b'{"ok":true}', "application/json")
                    name = live.signal_save(str(body.get("name", "")))
                except (ValueError, TypeError, AttributeError, OSError) as e:
                    return self._send(400, json.dumps({"ok": False, "error": str(e)}).encode(), "application/json")
                return self._send(200, json.dumps({"ok": True, "name": name}).encode(), "application/json")
            if self.path == "/api/reset_baseline":
                live.reset_baseline()
                return self._send(200, b'{"ok":true}', "application/json")
            if self.path == "/api/reset_bias":
                live.reset_bias()
                return self._send(200, b'{"ok":true}', "application/json")
            if self.path == "/api/marker":
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    body = json.loads(self.rfile.read(n) or b"{}")
                except ValueError:
                    body = {}
                t, label = live.add_marker(body.get("label", "MARK"))
                return self._send(200, json.dumps({"ok": True, "t": t, "label": label}).encode(), "application/json")
            if self.path == "/api/field":
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    body = json.loads(self.rfile.read(n) or b"{}")
                    field = live.set_field(body.get("w"), body.get("h"))
                except (ValueError, AttributeError) as e:
                    return self._send(400, json.dumps({"ok": False, "error": str(e)}).encode(), "application/json")
                return self._send(200, json.dumps({"ok": True, "field": field}).encode(), "application/json")
            self._send(404, b"not found", "text/plain")

    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(HERE, "..", "simulator", "config", "server.yaml"))
    ap.add_argument("--league", default=None, metavar="core-1|core-2",
                    help="league at start-up (field shape, anchors, tag list; default: 'league' in server.yaml, else core-2). It can also be switched on the dashboard")
    ap.add_argument("--udp-host", default="0.0.0.0")
    ap.add_argument("--udp-port", type=int, default=47100)
    ap.add_argument("--http-host", default="0.0.0.0")
    ap.add_argument("--http-port", type=int, default=8080)
    ap.add_argument("--log-dir", default=os.path.join(HERE, "logs"), help="where to save the raw log (empty string: do not save)")
    ap.add_argument("--replay", help="replay a saved log in real time instead of listening on UDP")
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--loop", action="store_true")
    ap.add_argument("--start", type=float, default=0.0, help="replay: start this many seconds into the log")
    ap.add_argument("--pub-udp", action="append", default=None, metavar="HOST:PORT",
                    help="UDP destination (JSON) for the positions of all robots; may be given several times. "
                         "Broadcast (e.g. 192.168.0.255:47101) and multicast (e.g. 239.255.47.101:47101) are fine. "
                         "Can also be set in distribution.udp of the config. "
                         "WebSocket (/ws) and HTTP (/api/robots) work without this option")
    ap.add_argument("--aref-status", default=None, metavar="PATH",
                    help="JSON file the referee-system bridge writes (aref_bridge.py --status-file PATH); shows on the dashboard whether the referee system is alive")
    ap.add_argument("--pub-robots", default=None, metavar="LIST",
                    help="distribute only these robots (comma-separated robot names, team codes or tag IDs, e.g. RKGR,FLBR,3). "
                         "Default: distribution.robots of the config, else all robots. Can be changed while running: POST /api/distribution/robots")
    ap.add_argument("--pub-hz", type=float, default=None, help="publishing rate [Hz] (default: distribution.hz of the config, else 5)")
    ap.add_argument("--no-pub", action="store_true", help="do not publish (/ws and /api/robots then answer 503)")
    ap.add_argument("--bias-file", default=None,
                    help="where to save the reference bias (default: <log-dir>/bias.json; empty string: do not save; not used in replay)")
    ap.add_argument("--calib-file", default=None,
                    help="where to save the calibration page settings (current antenna delays, calibrated anchor positions, check points) "
                         "(default: <log-dir>/calibration.json; empty string: do not save; in replay it is read only if given)")
    args = ap.parse_args()

    with open(args.config, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    mode = f"REPLAY x{args.speed:g}" if args.replay else "LIVE"
    bias_file = args.bias_file
    if bias_file is None:
        bias_file = os.path.join(args.log_dir, "bias.json") if args.log_dir else ""
    calib_file = args.calib_file
    if calib_file is None:
        calib_file = os.path.join(args.log_dir, "calibration.json") if args.log_dir else ""
    if args.replay:
        # 再生: --bias-file / --calib-file を指定したときだけ読み込む（保存はしない）
        live = Live(cfg, None, mode, bias_file=args.bias_file or None, bias_readonly=True,
                    calib_file=args.calib_file or None, calib_readonly=True, league=args.league,
                    aref_status=args.aref_status)
    else:
        live = Live(cfg, args.log_dir or None, mode, bias_file=bias_file or None, calib_file=calib_file or None,
                    league=args.league, aref_status=args.aref_status)
    live.config_path = os.path.abspath(args.config)
    live.write_session(args)
    if args.replay:
        threading.Thread(target=replay_loop, args=(live, args.replay, args.speed, args.loop, args.start),
                         daemon=True).start()
    else:
        threading.Thread(target=udp_loop, args=(live, args.udp_host, args.udp_port), daemon=True).start()
    def sampler():
        k = 0
        while True:
            live.sample()
            k += 1
            if k % 5 == 0:
                live.match_tick()
            live.flush_logs(sync=(k % 25 == 0))      # 0.2 秒ごとに OS へ、5 秒ごとにディスクまで（落ちても取りこぼすのは数秒）
            if k % 25 == 0:          # 5 秒ごとに、補正値が変わっていれば保存する
                try:
                    live.save_bias()
                except OSError as e:
                    print(f"ERROR: cannot save the reference bias: {e}", flush=True)
            time.sleep(0.2)

    threading.Thread(target=sampler, daemon=True).start()
    if not args.no_pub:
        dist = dict(cfg.get("distribution") or {})
        if args.pub_hz:
            dist["hz"] = args.pub_hz
        if args.pub_robots is not None:
            dist["robots"] = args.pub_robots
        targets = [PUB.parse_target(s) for s in (args.pub_udp if args.pub_udp is not None else dist.get("udp") or [])]
        live.pub = PUB.Publisher(live.robots_state, dist, targets)
        live.pub.start()
        print(f"Publishing: {dist.get('hz', PUB.DEFAULTS['hz']):g} Hz  WebSocket ws://localhost:{args.http_port}/ws  "
              f"HTTP /api/robots  UDP {[f'{h}:{p}' for h, p in targets] or 'none'}  robots {live.pub.only_list() or 'all'}", flush=True)
    httpd =ThreadingHTTPServer((args.http_host, args.http_port), make_handler(live))
    httpd.daemon_threads = True
    print(f"Dashboard: http://localhost:{args.http_port}/   Calibration page: http://localhost:{args.http_port}/calibration", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        with live.lock:
            live.matches.stop("server stopped")
        for p in live.replays:
            if p.poll() is None:
                p.terminate()
        live.flush_logs(sync=True)
        if live.log:
            live.log.close()
        if live.marker_file:
            live.marker_file.close()
        if live.points_file:
            live.points_file.close()
        if live.events_file:
            live.events_file.close()


if __name__ == "__main__":
    main()
