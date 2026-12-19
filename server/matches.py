"""試合の区間の記録（常時ログの索引）・切り出し・試合レポート。

生ログ（server/logs/raw_*.log）は起動したときから常に取り続ける（ここは変えない）。ここでは、そのログの中の「試合のところ」に印をつける:
  - 審判システムの試合の状態（橋渡しの状態ファイルの phase）が Setting・Ready・Running・Paused に入ったら始まり、Finished・Standby で終わる（自動）
  - 審判システムがつながっていないときは、ダッシュボードの START / STOP で手で区切る（手動）
試合ごとに `logs/matches/<ID>/` を作り、match.json（区間）・raw.log（そこだけ切り出したもの。そのまま `live_server.py --replay` で再生できる）・
report.json / report.csv（走行距離・最高速度・追跡が切れた時間・Anchor ごとの受信電力）を置く。
レポートは試合中に集計する（あとで測位をやり直さない）。再生は、いまの校正の値で測位し直すので、当時と少し違うことがある。

時刻 t は、生ログの時刻と同じ（サーバ起動からの秒。live_server.py の Live.now()）。生ログのファイルの位置（offset）も控え、切り出しはそこから読む。
"""
from __future__ import annotations

import collections
import csv
import io
import json
import math
import os
import struct
import time

LOG_REC = struct.Struct("<dH")                       # uwbsim/protocol.py の LOG_REC と同じ（サーバ受信時刻, 長さ）
ACTIVE_PHASES = frozenset({"Setting", "Ready", "Running", "Paused"})     # 試合中とみなす審判システムの状態（橋渡しの既定と同じ）
PRE_ROLL_S = 5.0                                     # 切り出しの前に足す秒数（Tag の位置がもう追跡できている状態から再生が始まるように）
LOST_AFTER_S = 15.0                                  # 審判システムの状態がわからなくなって、この秒数たったら自動の試合を閉じる
GAP_S = 0.5                                          # 位置の出力がこれ以上途切れたら「追跡が切れた」
MAX_STEP_M = 2.0                                     # 1 出力で動けるのはこれまで（これを超える跳びは距離に足さない）
MAX_SPEED_MPS = 8.0                                  # これを超える速さは外れ値として最高速度に使わない


def cut_log(src: str, offset0: int, offset1: int | None, t0: float, t1: float | None, dst: str) -> int:
    """生ログ src の offset0〜offset1（なければ末尾まで）から、t0 以上（t1 以下）の記録だけを dst に書く。書いた記録の数を返す"""
    n = 0
    with open(src, "rb") as f, open(dst, "wb") as out:
        f.seek(offset0)
        left = None if offset1 is None else max(0, offset1 - offset0)
        while left is None or left >= LOG_REC.size:
            head = f.read(LOG_REC.size)
            if len(head) < LOG_REC.size:
                break
            t, ln = LOG_REC.unpack(head)
            body = f.read(ln)
            if len(body) < ln:
                break                                # 書きかけの最後の記録
            if left is not None:
                left -= LOG_REC.size + ln
            if t < t0:
                continue
            if t1 is not None and t > t1:
                break
            out.write(head)
            out.write(body)
            n += 1
    return n


class _TagAcc:
    def __init__(self, name: str):
        self.name = name
        self.samples = 0
        self.first_t = self.last_t = None
        self.track_s = 0.0
        self.gap_s = 0.0
        self.gaps = 0
        self.dist_m = 0.0
        self.max_speed = 0.0
        self.last_xy = None

    def add(self, t: float, x: float, y: float):
        self.samples += 1
        if self.last_t is not None:
            dt = t - self.last_t
            if dt > GAP_S:
                self.gap_s += dt
                self.gaps += 1
            elif dt > 1e-3:
                self.track_s += dt
                step = math.hypot(x - self.last_xy[0], y - self.last_xy[1])
                if step <= MAX_STEP_M:
                    self.dist_m += step
                    if dt >= 0.04:                   # 短すぎる間隔の割り算は雑音が大きい
                        v = step / dt
                        if v <= MAX_SPEED_MPS:
                            self.max_speed = max(self.max_speed, v)
        else:
            self.first_t = t
        self.last_t, self.last_xy = t, (x, y)


class MatchRecorder:
    """試合の区間の記録。root が None なら何もしない（ログ再生のサーバ）。Live の lock を持っているときに呼ぶ"""

    def __init__(self, root: str | None, log_path: str | None, now, offset, flush, league, tag_name):
        """now() = いまの t / offset() = 生ログの書き込み位置 / flush() = 生ログを OS に書き出す / league() = いまのリーグ / tag_name(id) = ロボット名"""
        self.root, self.log_path = root, log_path
        self.now, self.offset, self.flush, self.league, self.tag_name = now, offset, flush, league, tag_name
        self.active: dict | None = None
        self._tags: dict[int, _TagAcc] = {}
        self._anchors: dict[int, dict] = {}
        self._offsets = collections.deque(maxlen=64)      # (t, offset) を 1 秒ごと。前の秒数ぶんのログの位置を知るため
        self._unknown_since: float | None = None
        self._last_phase = None
        self.enabled = bool(root and log_path)
        if self.enabled:
            os.makedirs(root, exist_ok=True)
            self._mark_interrupted()

    # ---- 開始・終了 ----
    def _mark_interrupted(self):
        """前のサーバが落ちて、閉じていない試合を「中断」にする（切り出しは、あとでログの末尾まで）"""
        for m in self._read_all():
            if m.get("status") == "open":
                m["status"] = "interrupted"
                self._write_meta(m)

    def tick(self):
        """1 秒ごとに呼ぶ。ログの位置を控える"""
        if self.enabled:
            self._offsets.append((self.now(), self.offset()))

    def _offset_before(self, t: float) -> int:
        """t より前（PRE_ROLL_S 秒前）の、ログの位置。なければ 0"""
        best = 0
        for ts, off in self._offsets:
            if ts <= t:
                best = off
        return best

    def start(self, source: str, label: str = "", phase: str | None = None) -> dict | None:
        if not self.enabled or self.active is not None:
            return None
        t = self.now()
        wall = time.time()
        mid = time.strftime("m_%Y%m%d_%H%M%S", time.localtime(wall))
        n = 2
        while os.path.exists(os.path.join(self.root, mid)):
            mid = time.strftime("m_%Y%m%d_%H%M%S", time.localtime(wall)) + f"_{n}"
            n += 1
        label = "".join(c for c in str(label).strip()[:40] if c.isprintable())
        self.active = dict(id=mid, status="open", source=source, label=label, league=self.league(), log=os.path.basename(self.log_path),
                           t_start=round(t, 3), t_end=None, wall_start=round(wall, 3), wall_end=None,
                           offset_pre=self._offset_before(t - PRE_ROLL_S), offset_end=None,
                           phases=[[round(t, 3), phase]] if phase else [])
        self._tags, self._anchors, self._unknown_since = {}, {}, None
        self._write_meta(self.active)
        return self.active

    def stop(self, reason: str = "") -> dict | None:
        m = self.active
        if m is None:
            return None
        t = self.now()
        self.flush()
        m.update(status="done", t_end=round(t, 3), wall_end=round(time.time(), 3), offset_end=self.offset(), reason=reason)
        self.active = None
        report = self._build_report(m)
        d = os.path.join(self.root, m["id"])
        try:
            with open(os.path.join(d, "report.json"), "w", encoding="utf-8") as f:
                json.dump(report, f, ensure_ascii=False, indent=1)
            with open(os.path.join(d, "report.csv"), "w", encoding="utf-8", newline="") as f:
                f.write(report_csv(report))
        except OSError:
            pass
        self._write_meta(m)
        try:
            self.ensure_cut(m["id"])
        except OSError:
            pass
        return m

    def label_active(self, label: str):
        if self.active is not None:
            self.active["label"] = "".join(c for c in str(label).strip()[:40] if c.isprintable())
            self._write_meta(self.active)

    # ---- 審判システムの状態で自動 ----
    def auto(self, aref: dict):
        """ARS.read() の結果から、自動で始める・終わらせる。手動の試合は閉じない"""
        if not self.enabled or not aref.get("enabled"):
            return
        phase = aref.get("phase") if aref.get("bridge") == "running" else None
        if phase != self._last_phase:
            self._last_phase = phase
            if self.active is not None and phase:
                self.active["phases"].append([round(self.now(), 3), phase])
        in_match = phase in ACTIVE_PHASES
        if self.active is None:
            if in_match:
                self.start("auto", phase=phase)
            return
        if self.active["source"] != "auto":
            return
        if phase is None:
            t = self.now()
            self._unknown_since = t if self._unknown_since is None else self._unknown_since
            if t - self._unknown_since > LOST_AFTER_S:
                self.stop("referee state lost")
        else:
            self._unknown_since = None
            if not in_match:
                self.stop(f"phase {phase}")

    # ---- 試合中の集計 ----
    def on_output(self, tag: int, t: float, x: float, y: float):
        if self.active is None:
            return
        acc = self._tags.get(tag)
        if acc is None:
            acc = self._tags[tag] = _TagAcc(self.tag_name(tag))
        acc.add(t, x, y)

    def on_rx(self, anchor: int, rx_pwr: float):
        if self.active is None or not math.isfinite(rx_pwr):
            return
        a = self._anchors.setdefault(anchor, dict(n=0, sum=0.0, min=0.0))
        a["min"] = rx_pwr if a["n"] == 0 else min(a["min"], rx_pwr)
        a["n"] += 1
        a["sum"] += rx_pwr

    def _build_report(self, m: dict) -> dict:
        dur = (m["t_end"] or self.now()) - m["t_start"]
        tags = []
        for tid, a in sorted(self._tags.items()):
            tags.append(dict(tag=tid, name=a.name, samples=a.samples, track_s=round(a.track_s, 1), gap_s=round(a.gap_s, 1), gaps=a.gaps,
                             tracked_pct=round(100.0 * a.track_s / dur, 1) if dur > 0 else 0.0,
                             distance_m=round(a.dist_m, 2), max_speed_mps=round(a.max_speed, 2)))
        anchors = [dict(anchor=k, rx_count=a["n"], rx_mean_dbm=round(a["sum"] / a["n"], 1) if a["n"] else None,
                        rx_min_dbm=round(a["min"], 1) if a["n"] else None) for k, a in sorted(self._anchors.items())]
        return dict(id=m["id"], league=m["league"], source=m["source"], label=m.get("label", ""),
                    start=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(m["wall_start"])), duration_s=round(dur, 1),
                    ended_by=m.get("reason", ""), phases=m.get("phases", []), tags=tags, anchors=anchors)

    def live_report(self) -> dict | None:
        """いま試合中なら、ここまでの集計"""
        return None if self.active is None else self._build_report(self.active)

    # ---- 一覧・切り出し ----
    def _meta_path(self, mid: str) -> str:
        return os.path.join(self.root, mid, "match.json")

    def _write_meta(self, m: dict):
        d = os.path.join(self.root, m["id"])
        try:
            os.makedirs(d, exist_ok=True)
            tmp = os.path.join(d, "match.json.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(m, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self._meta_path(m["id"]))
        except OSError:
            pass

    def _read_all(self) -> list[dict]:
        out = []
        try:
            names = sorted(os.listdir(self.root))
        except OSError:
            return out
        for n in names:
            try:
                with open(self._meta_path(n), encoding="utf-8") as f:
                    out.append(json.load(f))
            except (OSError, ValueError):
                continue
        return out

    def list(self, limit: int = 30) -> list[dict]:
        """新しい順。いま試合中のものは、手元の状態を使う"""
        if not self.enabled:
            return []
        rows = []
        for m in self._read_all():
            if self.active is not None and m["id"] == self.active["id"]:
                m = self.active
            end = m.get("t_end")
            rows.append(dict(id=m["id"], status=m.get("status"), source=m.get("source"), label=m.get("label", ""), league=m.get("league"),
                             start=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(m["wall_start"])),
                             duration_s=None if (end is None and m is not self.active) else round((end if end is not None else self.now()) - m["t_start"], 1),
                             has_report=os.path.isfile(os.path.join(self.root, m["id"], "report.json"))))
        rows.sort(key=lambda r: r["id"], reverse=True)
        return rows[:limit]

    def get(self, mid: str) -> dict | None:
        if not self.enabled or not mid or "/" in mid or mid.startswith("."):
            return None
        if self.active is not None and mid == self.active["id"]:
            return self.active
        try:
            with open(self._meta_path(mid), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def ensure_cut(self, mid: str) -> str | None:
        """試合の区間だけの生ログ（raw.log）を作って、そのパスを返す（あれば作らない。試合中なら、ここまでを毎回作り直す）"""
        m = self.get(mid)
        if m is None:
            return None
        dst = os.path.join(self.root, mid, "raw.log")
        live = self.active is not None and mid == self.active["id"]
        if os.path.isfile(dst) and not live:
            return dst
        src = os.path.join(os.path.dirname(self.log_path), m["log"])
        if not os.path.isfile(src):
            return None
        if live:
            self.flush()
        end_off = self.offset() if live else m.get("offset_end")
        t_end = None if (live or m.get("t_end") is None or m.get("status") == "interrupted") else m["t_end"] + 1.0
        n = cut_log(src, m.get("offset_pre", 0), end_off, m["t_start"] - PRE_ROLL_S, t_end, dst)
        return dst if n else None

    def report(self, mid: str) -> dict | None:
        m = self.get(mid)
        if m is None:
            return None
        if self.active is not None and mid == self.active["id"]:
            return self.live_report()
        try:
            with open(os.path.join(self.root, mid, "report.json"), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def state(self) -> dict:
        a = self.active
        return dict(enabled=self.enabled, active=None if a is None else dict(id=a["id"], source=a["source"], label=a.get("label", ""),
                                                                              elapsed_s=round(self.now() - a["t_start"], 1)))


def report_csv(r: dict) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(["match", "league", "start", "duration_s", "tag", "name", "samples", "tracked_s", "gap_s", "gaps", "tracked_pct", "distance_m", "max_speed_mps"])
    for t in r.get("tags", []):
        w.writerow([r["id"], r["league"], r["start"], r["duration_s"], t["tag"], t["name"], t["samples"], t["track_s"], t["gap_s"], t["gaps"],
                    t["tracked_pct"], t["distance_m"], t["max_speed_mps"]])
    return out.getvalue()


def report_html(r: dict) -> str:
    """試合レポートの簡単な HTML（ダッシュボードの REPORT から開く）。画面の文字は英語"""
    from html import escape as e

    def rows(items, cols):
        return "".join("<tr>" + "".join(f"<td>{e(str(i.get(c, '')))}</td>" for c in cols) + "</tr>" for i in items)
    tcols = ["name", "tag", "tracked_pct", "track_s", "gap_s", "gaps", "distance_m", "max_speed_mps", "samples"]
    acols = ["anchor", "rx_count", "rx_mean_dbm", "rx_min_dbm"]
    th = lambda cs: "<tr>" + "".join(f"<th>{e(c)}</th>" for c in cs) + "</tr>"           # noqa: E731
    return (f"<!doctype html><meta charset=utf-8><title>Match {e(r['id'])}</title>"
            "<style>body{font:14px sans-serif;background:#0B0F17;color:#F2F5F9;margin:24px}table{border-collapse:collapse;margin:8px 0 24px}"
            "td,th{border:1px solid #2A3342;padding:4px 10px;text-align:right}th{background:#161D29}h1{font-size:20px}h2{font-size:15px;color:#8D99AB}</style>"
            f"<h1>Match {e(r['id'])} {e(r.get('label', ''))}</h1>"
            f"<p>{e(r['league'])} · start {e(r['start'])} · {r['duration_s']} s · source {e(r['source'])} · ended by {e(r.get('ended_by') or 'still running')}</p>"
            f"<h2>ROBOTS</h2><table>{th(tcols)}{rows(r['tags'], tcols)}</table>"
            f"<h2>ANCHORS (power received by the Tags)</h2><table>{th(acols)}{rows(r['anchors'], acols)}</table>"
            f"<p><a href='report.csv' style='color:#F28C28'>CSV</a></p>")
