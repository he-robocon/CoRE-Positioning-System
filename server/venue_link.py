"""会場シミュレータ（CoRE-Venue-Sim）との連携（形は docs/VENUE_LINK.md）。

会場シミュレータは、Anchor の置き方を 3D で考えるソフト。測位サーバとは別のプロセスで動き、次の 3 つでつながる:
  1. サーバの今の設定（リーグ・Anchor・基準点・Tag の高さ）を、会場シミュレータが読む   GET  /api/venue/scenario
  2. 会場シミュレータで考えた配置を、「案」としてサーバに送る                          POST /api/venue/propose
     案は**測位に使わない**。設定ページの Anchor の画面に出て、編集欄に読み込み、差を見て、人が「適用」を押して初めて変わる
     （適用すると測位をやり直して基準点バイアスを消すので、会場シミュレータの側から直接は変えさせない）
  3. 設定ページ・ダッシュボードから、会場シミュレータを起動する                        POST /api/venue/open（この PC からだけ）
ライブの位置の重ね表示は、会場シミュレータが配信 API（GET /api/robots）を読むだけで、サーバ側に足すものはない。

このモジュールは live_server.py の外に置き、HTTP なしでテストできるようにしている（handle() が経路の本体）。
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import threading
import time
import urllib.request

import calibration as C

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.normpath(os.path.join(HERE, ".."))
VENUE_PORT = 8765               # 会場シミュレータの既定のポート（使われていれば次のポートを使うので、数個ぶん探す）
VENUE_PORTS = 8
SCHEMA = 1
LOOPBACK = ("127.0.0.1", "::1", "::ffff:127.0.0.1")


def _f(v, what: str) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{what}が数ではありません") from None  # ja: 会場シミュレータの画面に出す文
    if not math.isfinite(x):
        raise ValueError(f"{what}が数ではありません")  # ja: 会場シミュレータの画面に出す文
    return x


def scenario_from_live(live) -> dict:
    """サーバのいまの設定を、会場シミュレータのシナリオの形にする。
    scenario は会場シミュレータがそのまま読み込める部分（league・anchors・reference・tag_z）。
    障害物・人・探索の条件はサーバが知らないので入れない（会場シミュレータ側の値を残す）。
    基準点は会場シミュレータが 1 つだけ持つので、先頭の基準点を reference に、全部は references に入れる"""
    with live.lock:
        anchors = [dict(id=int(a["id"]), x=float(a["pos"][0]), y=float(a["pos"][1]), z=float(a["pos"][2]))
                   for a in sorted(live.cfg["anchors"], key=lambda a: a["id"])]
        refs = [dict(id=r["id"], x=r["pos"][0], y=r["pos"][1], z=r["pos"][2]) for r in live._cfg_refs()]
        tags = [dict(id=t["id"], robot=t.get("robot", ""), antenna_z=float(t.get("antenna_z", 0.0)), enabled=bool(t.get("enabled", True)))
                for t in live.cfg["tags"]]
        league = live.league
        label = live.league_info()["label"]
        field = [float(v) for v in live.field]
        mode = live.mode
    sc = dict(league=league, anchors=anchors, reference=dict(refs[0]) if refs else None)
    zs = [t["antenna_z"] for t in tags if t["enabled"] and t["antenna_z"] > 0]
    if zs:
        sc["tag_z"] = min(zs)            # 一番低い Tag で見る（低いほど遮られやすい）
    return dict(ok=True, schema=SCHEMA, mode=mode, league=league, league_label=label, field=field,
                scenario=sc, references=refs, tags=tags)


def clean_proposal(body: dict, league_ids: list[str]) -> dict:
    """会場シミュレータから届いた案を検査して、保存する形にする。おかしければ ValueError（日本語の文。会場シミュレータの画面に出る）。
    body: {league, anchors: [{x, y, z, id?}], reference?: {x, y, z} | null, note?}
    id のない Anchor には、使われていない一番小さい id（0〜）を割り当てる。Anchor の台数・座標の検査は設定ページの「適用」と同じ"""
    league = body.get("league")
    if league not in league_ids:
        raise ValueError(f"知らないリーグです: {league}")  # ja: 会場シミュレータの画面に出す文
    raw = body.get("anchors")
    if not isinstance(raw, list) or not raw:
        raise ValueError("Anchor の案がありません")  # ja: 会場シミュレータの画面に出す文
    used = set()
    for a in raw:
        i = a.get("id") if isinstance(a, dict) else None
        if isinstance(i, int) and not isinstance(i, bool) and 0 <= i <= C.ANCHOR_ID_MAX and i not in used:
            used.add(i)
    free = (i for i in range(C.ANCHOR_ID_MAX + 1) if i not in used)
    seen, rows = set(), []
    for a in raw:
        if not isinstance(a, dict):
            raise ValueError("Anchor は {x, y, z} の形にしてください")  # ja: 会場シミュレータの画面に出す文
        i = a.get("id")
        if not (isinstance(i, int) and not isinstance(i, bool) and 0 <= i <= C.ANCHOR_ID_MAX and i not in seen):
            i = next(free, None)             # 足りなければ None のまま clean_anchor_set が台数・id のエラーにする
            if i is None:
                raise ValueError(f"Anchor は {C.ANCHOR_MIN}〜{C.ANCHOR_MAX} 台にしてください（{len(raw)} 台が指定されました）")  # ja: 会場シミュレータの画面に出す文
        seen.add(i)
        rows.append(dict(id=i, pos=[_f(a.get("x"), "Anchor の x "), _f(a.get("y"), "Anchor の y "), _f(a.get("z"), "Anchor の z ")]))  # ja: 会場シミュレータの画面に出す文
    anchors = C.clean_anchor_set(rows)
    ref = body.get("reference")
    if ref is not None:
        if not isinstance(ref, dict):
            raise ValueError("基準点は {x, y, z} の形にしてください")  # ja: 会場シミュレータの画面に出す文
        ref = [round(_f(ref.get(k), f"基準点の {k} "), 4) for k in ("x", "y", "z")]  # ja: 会場シミュレータの画面に出す文
        if any(abs(v) > 1000 for v in ref):
            raise ValueError("基準点の位置が範囲外です")  # ja: 会場シミュレータの画面に出す文
    note = body.get("note")
    return dict(league=league, anchors=anchors, reference=ref, note=str(note)[:200] if note else "",
                source=str(body.get("source") or "venue-sim")[:40], at=round(time.time(), 1))


class VenueLink:
    """会場シミュレータから届いた案（メモリ上だけ）と、会場シミュレータの起動"""

    def __init__(self):
        self.lock = threading.Lock()
        self.proposal: dict | None = None
        self.proc: subprocess.Popen | None = None

    # ---- 案 ----
    def propose(self, body: dict, league_ids: list[str]) -> dict:
        p = clean_proposal(body, league_ids)
        with self.lock:
            self.proposal = p
        return p

    def clear(self):
        with self.lock:
            self.proposal = None

    def state(self) -> dict:
        """GET /api/calib の venue（設定ページが毎秒読む。軽いものだけ）"""
        with self.lock:
            return dict(proposal=json.loads(json.dumps(self.proposal)) if self.proposal else None)

    # ---- 起動 ----
    @staticmethod
    def find() -> str | None:
        """会場シミュレータのフォルダ。環境変数 CORE_VENUE_SIM、なければこのリポジトリの隣の CoRE-Venue-Sim"""
        for c in (os.environ.get("CORE_VENUE_SIM"), os.path.join(REPO_ROOT, "..", "CoRE-Venue-Sim")):
            if c and os.path.isfile(os.path.join(c, "venue_sim.py")):
                return os.path.realpath(c)
        return None

    @staticmethod
    def running_url(ports=None) -> str | None:
        """すでに動いている会場シミュレータの URL（なければ None）。決まった数個のポートを 127.0.0.1 で探す"""
        for p in (ports or range(VENUE_PORT, VENUE_PORT + VENUE_PORTS)):
            url = f"http://127.0.0.1:{p}/"
            try:
                with urllib.request.urlopen(url + "api/status", timeout=0.3) as r:
                    j = json.load(r)
            except Exception:
                continue
            if isinstance(j, dict) and j.get("app") == "core-venue-sim":
                return url
        return None

    def status(self) -> dict:
        path = self.find()
        url = self.running_url() if path else None
        return dict(ok=True, found=bool(path), path=path, running=bool(url), url=url)

    def open(self, server_url: str) -> dict:
        """会場シミュレータを起動する（専用のウィンドウ。すでに動いていれば起動しない）。
        --server で、いま動いているこのサーバにつなぎ、--pull で、開いたときにサーバの設定を読み込ませる"""
        path = self.find()
        if not path:
            raise ValueError("会場シミュレータ（CoRE-Venue-Sim）が見つかりません。このリポジトリの隣に置くか、環境変数 CORE_VENUE_SIM でフォルダを指定してください")  # ja: 設定ページに出す文
        url = self.running_url()
        if url:
            return dict(ok=True, started=False, already=True, url=url)
        log_dir = os.path.join(HERE, "logs")
        os.makedirs(log_dir, exist_ok=True)
        log = open(os.path.join(log_dir, "venue_sim.log"), "ab")
        try:
            proc = subprocess.Popen([sys.executable, os.path.join(path, "venue_sim.py"), "--server", server_url, "--pull", "--repo", REPO_ROOT],
                                    cwd=path, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        finally:
            log.close()
        with self.lock:
            self.proc = proc
        return dict(ok=True, started=True, already=False, pid=proc.pid)


def handle(live, method: str, path: str, body: dict | None, client_ip: str, server_port: int) -> tuple[int, dict]:
    """/api/venue/* の本体。(HTTP の状態, JSON) を返す。経路でなければ (404, ...)"""
    v = live.venue
    try:
        if method == "GET" and path == "/api/venue/scenario":
            return 200, scenario_from_live(live)
        if method == "GET" and path == "/api/venue/status":
            return 200, dict(v.status(), proposal=v.state()["proposal"])
        if method == "POST" and path == "/api/venue/propose":
            from uwbsim import league as LG          # live_server.py が simulator/ を import できるようにしてある
            return 200, dict(ok=True, proposal=v.propose(body or {}, LG.ids(live.leagues)))
        if method == "POST" and path == "/api/venue/clear":
            v.clear()
            return 200, dict(ok=True)
        if method == "POST" and path == "/api/venue/open":
            if client_ip not in LOOPBACK:        # 別の PC から、この PC のウィンドウを開かせない
                return 403, dict(ok=False, error="この PC の画面からだけ開けます")  # ja: 設定ページに出す文
            return 200, v.open(f"http://127.0.0.1:{server_port}")
    except ValueError as e:
        return 400, dict(ok=False, error=str(e))
    return 404, dict(ok=False, error="not found")
