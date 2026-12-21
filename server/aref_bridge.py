#!/usr/bin/env python3
"""審判システム（CoRE_AutoRefereeSystem）への橋渡し。測位サーバの配信 API（UDP）を受けて、
審判系ブローカーの MQTT へ、ロボットの位置を送る別プロセス（審判システムは変えない）。

  python3 aref_bridge.py --udp 47101 --mqtt 192.168.3.100            # 審判 PC のブローカー（既定ポート 1883）へ
  python3 aref_bridge.py --udp 47101 --dry-run                       # 送る内容を標準出力に出すだけ（ブローカー不要）
  python3 aref_bridge.py --dummy --mqtt 192.168.3.100                # 測位サーバなしで、動くダミーのロボットの位置を送る（審判側の試験用）

測位サーバは --pub-udp 127.0.0.1:47101 で起動しておく（形式は docs/API.md）。

送り先（--publish）:
  views（既定）: 操縦者画面が読む `position/red`・`position/blue`・`position/all`（retain 付き、QoS 0。形は審判システムの README「4.11」の PositionViewMessage）へ直接出す。
                 赤は ID が Red…、青は Blue… の位置だけ（相手の位置が自分の同盟のトピックに入らない）。審判システムに振り分けの処理がなくても画面に出る。
                 審判システムの集計サーバが `position/raw` から同じトピックへ出す処理を持っているときは、二重になるので --publish raw にする。
  raw        : `position/raw` だけへ出す（審判システムの集計サーバが振り分ける前提）。

出撃したロボットの位置だけを送る（既定。--select sortie）:
  審判システムの `game/playerView`（試合の状態。審判システムが 1 秒に 1 回以上出している）を**読むだけ**で、出撃枠（robotStatus の allianceId と teamName）を知り、
  その枠に入っているロボットの位置だけを送る。出撃していないロボットの位置は送らない。出撃の情報がまだ・途切れているときは何も送らない。
  どの Tag がどの枠かは、Tag のロボット名（校正ページの Tag タブ）とチームコード（teamName）が同じかで決める（--match team）。
  CoRE-1 で同じチームが複数台出るときは、ロボット名を `TKG/Attacker`（チームコード/ノード種別）にする。
  審判システムの設定・コードを変えずに済む。出撃を変えても（teamsetting の登録し直し）、次の playerView から自動で追従する。
  --select all で、出撃に関係なく全ロボットを送る（試験用）。

試合の状態で送る・送らない（既定。--phases Setting,Ready,Running,Paused）:
  同じ `game/playerView` の gamePhase を読んで、**セッティング開始（Setting）から送り始め、試合終了（Finished）で送るのをやめる**。
  Standby（セッティングの前）・Finished（試合終了）・状態がわからないとき（gamePhase がない・playerView が 5 秒途切れた）は送らない。
  審判システムの状態は Standby → Setting → Ready → Running → Finished → （次のラウンドの）Standby と進むので、ラウンドごとに Setting で再開し、Finished で止まる。
  一時停止は isPaused（状態は Running のまま）なので、止めずに送る。
  views（既定）では、送らない状態になった最初のフレームで、出していた position/red・blue・all を 1 回だけ空にする（retain された最後の位置が残らないように。そのあとは何も出さない）。
  raw（position/raw）は retain がなく、審判システムが 3 秒で表示から外すので、止めるだけ。
  --phases any で状態を見ずに送る（リハーサル用）。--select all・--dry-run は playerView を読まないので、状態では絞らない。

審判システムと独立して動くための約束（これを守るように作ってある。test_aref_bridge.py が確かめる）:
  - 審判システムへ出すのは位置のトピック（views: position/red・blue・all、raw: position/raw）だけ。QoS 0。retain は views のときだけ（操縦者画面が後から開いても最新が見える）。
    購読するのは `game/playerView` の 1 つだけで、読んだ内容を審判システムに返すことはない（--select all なら購読もしない）
  - 別プロセス。審判システムが止まっていても、遅くても、つながらなくても、測位サーバには何も起きない
    （測位サーバは UDP を投げるだけで、この橋渡しが居なくても同じに動く）
  - つながらない間に溜めない。送れない分は捨てて、つながったら最新の位置から送る
  - 新しいフレームが来なくなったら送るのもやめる（raw: 審判システムは 3 秒更新がない ID を表示から外す。views: 画面は updatedAt が 5 秒古くなると「途絶」を出す）
  - 向き（theta）は送らない。配信 API の向きは「動きの向き」で、機体の向きではないので
審判システムの仕様: CoRE_AutoRefereeSystem の README「4.11 位置情報」。依存は標準ライブラリだけ
（MQTT は、QoS 0 の送信だけを自前で実装している）。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import select
import signal
import socket
import struct
import sys
import threading
import time
from datetime import datetime, timezone

from dummy import DummyFrames  # ダミーの部品（測位サーバのダッシュボードのダミーと同じもの）

POSITION_RAW_TOPIC = "position/raw"
POSITION_RED_TOPIC, POSITION_BLUE_TOPIC, POSITION_ALL_TOPIC = "position/red", "position/blue", "position/all"
PLAYER_VIEW_TOPIC = "game/playerView"      # 出撃枠を読むトピック（読むだけ）
# 審判システムの AllianceID のうち、ロボットと陣地に使うもの（packages の allianceID.ts）
ALLIANCE_IDS = frozenset([f"Red{i}" for i in range(1, 8)] + [f"Blue{i}" for i in range(1, 8)] + ["RedBase", "BlueBase"])
SEND_QUALITIES = {"ok": 0, "degraded": 1}          # 数字が小さいほど良い。lost・acquiring は送らない
# 審判システムの試合の状態（game/playerView の gamePhase）。Standby → Setting → Ready → Running → Finished（→ 次のラウンドの Standby）と進む。
# 一時停止は isPaused で表され、状態は Running のまま。Paused は審判システムの README の表にだけあって列挙にはないが、あっても送り続けるために入れてある
GAME_PHASES = ("Standby", "Setting", "Ready", "Running", "Paused", "Finished")
DEFAULT_SEND_PHASES = frozenset({"Setting", "Ready", "Running", "Paused"})     # セッティング開始から試合終了まで。Standby（セッティングの前）と Finished（試合終了）は送らない


def log(msg: str):
    print(f"[aref-bridge {time.strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------------------
# 変換: 配信 API のフレーム → position/raw
# ---------------------------------------------------------------------------
_NAME_RE = re.compile(r"^\s*(red|blue)\s*(\d+|base)\s*$", re.IGNORECASE)


def alliance_id(name) -> str | None:
    """ロボット名（"RED 1"）→ 審判システムの AllianceID（"Red1"）。対応がなければ None"""
    if not isinstance(name, str):
        return None
    m = _NAME_RE.match(name)
    if not m:
        return None
    aid = m.group(1).capitalize() + ("Base" if m.group(2).lower() == "base" else str(int(m.group(2))))
    return aid if aid in ALLIANCE_IDS else None


def sortie_slots(player_view: dict) -> dict[str, tuple[str, str]]:
    """game/playerView → 出撃枠 {AllianceID: (チームコード, ノード種別)}。ロボットと陣地の枠だけ"""
    out: dict[str, tuple[str, str]] = {}
    for r in (player_view or {}).get("robotStatus", []) or []:
        if not isinstance(r, dict):
            continue
        aid = r.get("allianceId")
        if aid in ALLIANCE_IDS:
            out[aid] = (str(r.get("teamName") or ""), str(r.get("NodeType") or ""))
    return out


def team_slot(name, slots: dict[str, tuple[str, str]]) -> str | None:
    """ロボット名 → 出撃枠。名前がチームコードと同じ枠（大文字小文字・前後の空白は無視）。
    `チームコード/ノード種別` の形なら種別も合わせる。チームコードだけで 2 つ以上の枠に当たるときは決められないので None。陣地（RedBase など）は対象外"""
    if not isinstance(name, str) or not name.strip():
        return None
    key = name.strip().lower()
    team, _, kind = key.partition("/")
    team, kind = team.strip(), kind.strip()
    hits = [aid for aid, (t, k) in slots.items()
            if not aid.endswith("Base") and t and t.lower() == team and (not kind or k.lower() == kind)]      # 陣地の枠は同盟のチームコードが入っていて紛らわしいので、チームコードでは決めない
    return hits[0] if len(hits) == 1 else None


def to_positions(frame: dict, id_map: dict | None = None, send_degraded: bool = True,
                 slots: dict | None = None, match: str = "slot", slot_fallback: bool = False) -> list[dict]:
    """フレームから、審判システムへ送る位置 [{"id","x","y"}] を作る。
    送るのは追跡中（ok、設定により degraded も）のロボットだけ。lost（古い位置）・acquiring（位置がまだ）は送らない。
    同じ AllianceID に 2 台以上が当たったら、品質が良く（同じなら新しい）ほうを 1 つだけ送る。
    slots（出撃枠）を渡したときは、出撃している枠の位置だけを送る（None なら絞らない）。
    枠の決め方: id_map（Tag の ID → AllianceID）が最優先。なければ match が "team" ならロボット名とチームコード、"slot" ならロボット名 `RED 1` → `Red1`。
    slot_fallback: team で決まらなかったときに、ロボット名 `RED 1` → `Red1` でも決める（ダミーのフレーム用。ダミーの Tag は RED 1 などの名前のこともあるため）"""
    id_map = id_map or {}
    best: dict[str, tuple] = {}
    for r in frame.get("robots", []):
        rank = SEND_QUALITIES.get(r.get("quality"))
        if rank is None or (rank > 0 and not send_degraded):
            continue
        x, y = r.get("x"), r.get("y")
        if not (isinstance(x, (int, float)) and isinstance(y, (int, float)) and math.isfinite(x) and math.isfinite(y)):
            continue
        aid = id_map.get(r.get("id"))
        if aid is None:
            aid = team_slot(r.get("name"), slots) if (slots is not None and match == "team") else alliance_id(r.get("name"))
            if aid is None and slot_fallback:
                aid = alliance_id(r.get("name"))
        if aid is None or (slots is not None and aid not in slots):
            continue
        age = r.get("age_ms")
        key = (rank, age if isinstance(age, (int, float)) else math.inf)
        if aid not in best or key < best[aid][0]:
            best[aid] = (key, {"id": aid, "x": round(float(x), 3), "y": round(float(y), 3)})
    return [v[1] for v in best.values()]


def sortie_tag_ids(frame: dict, id_map: dict | None, slots: dict, match: str = "slot", slot_fallback: bool = False) -> list:
    return sorted(sortie_tag_map(frame, id_map, slots, match, slot_fallback))


def sortie_tag_map(frame: dict, id_map: dict | None, slots: dict, match: str = "slot", slot_fallback: bool = False) -> dict:
    """出撃している枠に当たる Tag の ID の一覧（測位サーバの画面で、出撃中のロボットだけを出すため）。
    to_positions と同じ枠の決め方だが、追跡の品質・位置の有無では絞らない（追跡が途切れた出撃ロボットも画面から消さない）"""
    id_map = id_map or {}
    ids = {}
    for r in frame.get("robots", []):
        aid = id_map.get(r.get("id"))
        if aid is None:
            aid = team_slot(r.get("name"), slots) if match == "team" else alliance_id(r.get("name"))
            if aid is None and slot_fallback:
                aid = alliance_id(r.get("name"))
        if aid is not None and aid in slots and isinstance(r.get("id"), int):
            ids[r["id"]] = aid
    return ids        # {Tag の ID: AllianceID}（画面でロボットの HP を Tag に結びつけるため）


def parse_phases(s: str) -> frozenset | None:
    """--phases の値（`Setting,Ready,Running` のような , 区切り）→ 送る状態の集合。`any` なら None（状態では絞らない）。不正なら ValueError"""
    if s.strip() == "any":
        return None
    names = [x.strip() for x in s.split(",")]
    if any(x not in GAME_PHASES for x in names):
        raise ValueError(f"--phases must be a comma-separated list of {', '.join(GAME_PHASES)} (case-sensitive), or 'any': {s!r}")
    return frozenset(names)


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and abs(v) < 1e9 else None      # 未使用枠の Number.MAX_VALUE などは無効


def game_summary(pv: dict) -> dict:
    """game/playerView → 画面用の試合の情報（読むだけ）。teams: {red|blue: {vp 勝ち点, rp 資源ポイント}} / robots: {AllianceID: {hp, max_hp, alive}} / remaining_s: 残り時間"""
    teams = {}
    for t in pv.get("teamStatus", []) or []:
        if isinstance(t, dict) and str(t.get("allianceId", "")).lower() in ("red", "blue"):
            teams[str(t["allianceId"]).lower()] = dict(name=str(t.get("allianceName") or ""), vp=_num(t.get("victoryPoints")), rp=_num(t.get("resourcePoints")))
    robots = {}
    for r in pv.get("robotStatus", []) or []:
        if isinstance(r, dict) and r.get("allianceId") in ALLIANCE_IDS:
            robots[r["allianceId"]] = dict(hp=_num(r.get("currentHp")), max_hp=_num(r.get("maxHp")), alive=r.get("isAlive") if isinstance(r.get("isAlive"), bool) else None)
    return dict(teams=teams, robots=robots, remaining_s=_num(pv.get("remainingTime")), paused=bool(pv.get("isPaused")))


class SortieTracker:
    """game/playerView から、いま出撃している枠と、試合の状態（gamePhase）を覚える。playerView が `stale_s` 秒来なければ「わからない」（None）に戻す
    （審判システムが止まった・つながっていないときに、古い出撃・古い状態で送り続けない）"""

    def __init__(self, stale_s: float = 5.0, clock=time.monotonic):
        self.stale_s, self.clock = stale_s, clock
        self._slots: dict | None = None
        self._phase: str | None = None
        self._game: dict | None = None
        self._at = -math.inf
        self.updates = 0

    def on_message(self, topic: str, payload: bytes):
        try:
            pv = json.loads(payload)
        except ValueError:
            return
        if not isinstance(pv, dict) or not isinstance(pv.get("robotStatus"), list):
            return
        gp = pv.get("gamePhase")
        self._slots, self._at = sortie_slots(pv), self.clock()
        self._game = game_summary(pv)
        self._phase = gp if isinstance(gp, str) and gp else None          # 空（審判システムの GamePhase.None）も、ないのも「わからない」
        self.updates += 1

    def slots(self) -> dict | None:
        """出撃枠 {AllianceID: (チームコード, 種別)}。まだ・途切れているなら None"""
        return self._slots if self.clock() - self._at <= self.stale_s else None

    def game(self) -> dict | None:
        """画面に出す試合の情報（得点・HP・残り時間）。まだ・途切れているなら None"""
        return self._game if self.clock() - self._at <= self.stale_s else None

    def phase(self) -> str | None:
        """試合の状態（Standby / Setting / Ready / Running / Finished）。まだ・途切れている・playerView に gamePhase がないなら None"""
        return self._phase if self.clock() - self._at <= self.stale_s else None

    def age(self) -> float | None:
        """最後に playerView を受けてからの秒数。まだ 1 度も受けていなければ None"""
        return None if self.updates == 0 else self.clock() - self._at

    def alive(self) -> bool:
        """審判システムが生きているか = playerView が `stale_s` 秒以内に来ている（審判システムは 1 秒に 1 回以上出している）"""
        a = self.age()
        return a is not None and a <= self.stale_s


def iso_time(t: float) -> str:
    ms = int(round(t * 1000))
    return datetime.fromtimestamp(ms // 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") + f".{ms % 1000:03d}Z"


def build_payload(positions: list[dict], t: float) -> bytes:
    """position/raw の中身（JSON）。t はフレームの時刻（Unix 秒）"""
    return json.dumps({"positions": positions, "timestamp": iso_time(t)}, separators=(",", ":")).encode()


def build_views(positions: list[dict], t: float, field: tuple[float, float]) -> dict[str, bytes]:
    """position/red・blue・all の中身（審判システムの PositionViewMessage。README「4.11」）。
    赤は ID が Red…、青は Blue… の位置だけ（操縦者画面は自分の同盟のトピックだけを読むので、相手の位置はそこに入らない）。updatedAt は受信側の「途絶」の判定に使われる"""
    def msg(ps):
        return json.dumps({"field": {"width": field[0], "height": field[1]}, "positions": ps, "updatedAt": iso_time(t)},
                          separators=(",", ":")).encode()
    return {POSITION_RED_TOPIC: msg([p for p in positions if p["id"].startswith("Red")]),
            POSITION_BLUE_TOPIC: msg([p for p in positions if p["id"].startswith("Blue")]),
            POSITION_ALL_TOPIC: msg(positions)}


# ---------------------------------------------------------------------------
# UDP のフレームの組み立て（大きいと part / parts に分かれて届く。docs/API.md）
# ---------------------------------------------------------------------------
class FrameAssembler:
    def __init__(self):
        self.pending: dict[int, dict[int, dict]] = {}

    def feed(self, datagram: bytes) -> dict | None:
        """1 つのデータグラム → 1 つにそろったフレーム（dict）、まだ・壊れていれば None"""
        try:
            f = json.loads(datagram)
        except ValueError:
            return None
        if not isinstance(f, dict):
            return None
        if "parts" not in f:
            return f if isinstance(f.get("robots"), list) else None
        seq, part, parts = f.get("seq"), f.get("part"), f.get("parts")
        if not all(isinstance(v, int) for v in (seq, part, parts)) or not isinstance(f.get("robots"), list) or not 0 <= part < parts:
            return None
        got = self.pending.setdefault(seq, {})
        got[part] = f
        for old in [k for k in self.pending if k < seq - 5]:      # 欠けたまま溜めない
            del self.pending[old]
        if len(got) < parts:
            return None
        whole = {k: v for k, v in f.items() if k not in ("part", "parts", "robots")}
        whole["robots"] = [r for k in sorted(got) for r in got[k]["robots"]]
        del self.pending[seq]
        return whole


# ---------------------------------------------------------------------------
# MQTT 3.1.1 の送信だけ（QoS 0）
# ---------------------------------------------------------------------------
def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b, n = n % 128, n // 128
        out.append(b | 0x80 if n else b)
        if not n:
            return bytes(out)


def _utf8(b: bytes) -> bytes:
    return struct.pack("!H", len(b)) + b


def mqtt_connect(client_id: bytes, keepalive: int) -> bytes:
    body = _utf8(b"MQTT") + bytes([4, 0x02]) + struct.pack("!H", keepalive) + _utf8(client_id)   # clean session。認証・will なし
    return bytes([0x10]) + _varint(len(body)) + body


def mqtt_publish(topic: str, payload: bytes, retain: bool = False) -> bytes:
    body = _utf8(topic.encode()) + payload                    # QoS 0 なので packet id なし
    return bytes([0x31 if retain else 0x30]) + _varint(len(body)) + body          # DUP 0・QoS 0


def mqtt_subscribe(packet_id: int, topic: str) -> bytes:
    body = struct.pack("!H", packet_id) + _utf8(topic.encode()) + b"\x00"      # 要求する QoS は 0（相手が QoS 1 で出していても、こちらへは 0 で届く）
    return bytes([0x82]) + _varint(len(body)) + body


def mqtt_parse(buf: bytearray):
    """バッファの先頭から完全なパケットを 1 つ取り出す。(種類, フラグ, 中身) か、まだ足りなければ None。壊れていたら ValueError"""
    if len(buf) < 2:
        return None
    n, mul, k = 0, 1, 1
    while True:
        if k >= len(buf):
            return None
        b = buf[k]
        n += (b & 127) * mul
        mul *= 128
        k += 1
        if not b & 128:
            break
        if k > 4:
            raise ValueError("bad remaining length")
    if len(buf) < k + n:
        return None
    pkt = (buf[0] >> 4, buf[0] & 15, bytes(buf[k:k + n]))
    del buf[:k + n]
    return pkt


def mqtt_pingreq() -> bytes:
    return b"\xc0\x00"


def mqtt_disconnect() -> bytes:
    return b"\xe0\x00"


class MqttPublisher:
    """審判系ブローカーへ送る MQTT クライアント。購読は subscribe で頼んだトピックだけ（頼まなければ何も購読しない）。
    つながらない・送れないときは、送る分を捨てる（溜めない）。つなぎ直しは間隔を空けて試す。
    ブローカーが返してくるもののうち、購読したトピックの PUBLISH は on_message に渡し、それ以外（PINGRESP など）は読み捨てる"""

    def __init__(self, host: str, port: int = 1883, client_id: str = "core-uwb-bridge", keepalive: int = 30,
                 connect_timeout: float = 2.0, send_timeout: float = 1.0, backoff=(1.0, 2.0, 5.0), clock=time.monotonic,
                 subscribe: list[str] | None = None, on_message=None):
        self.host, self.port = host, port
        self.subscribe_topics = list(subscribe or [])
        self.on_message = on_message
        self._rx = bytearray()
        self.client_id = client_id.encode()
        self.keepalive = keepalive
        self.connect_timeout, self.send_timeout = connect_timeout, send_timeout
        self.backoff = backoff
        self.clock = clock
        self.sock: socket.socket | None = None
        self.sent = self.dropped = self.connects = self.connect_failures = 0
        self._fails_in_row = 0
        self._next_try = 0.0
        self._last_send = 0.0

    @property
    def connected(self) -> bool:
        return self.sock is not None

    def _connect(self) -> bool:
        s = None
        try:
            s = socket.create_connection((self.host, self.port), timeout=self.connect_timeout)
            s.settimeout(self.connect_timeout)
            s.sendall(mqtt_connect(self.client_id, self.keepalive))
            ack = b""
            while len(ack) < 4:
                c = s.recv(4 - len(ack))
                if not c:
                    raise ConnectionError("closed")
                ack += c
            if ack[0] != 0x20 or ack[3] != 0:
                raise ConnectionError(f"CONNACK refused (code {ack[3]})")
            s.settimeout(self.send_timeout)
            for i, t in enumerate(self.subscribe_topics, 1):
                s.sendall(mqtt_subscribe(i, t))
        except OSError as e:
            if s:
                s.close()
            self.connect_failures += 1
            self._fails_in_row += 1
            self._next_try = self.clock() + self.backoff[min(self._fails_in_row - 1, len(self.backoff) - 1)]
            if self._fails_in_row == 1:
                log(f"cannot connect to MQTT broker {self.host}:{self.port} ({e}); dropping positions, retrying")
            return False
        self.sock = s
        self._rx.clear()
        self.connects += 1
        self._fails_in_row = 0
        self._last_send = self.clock()
        log(f"connected to MQTT broker {self.host}:{self.port}")
        return True

    def _drop_connection(self, why: str):
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None
        log(f"MQTT connection lost ({why})")

    def _drain(self):
        """ブローカーから届いているものを読む。購読したトピックの PUBLISH は on_message へ、ほかは捨てる。閉じられていたら ConnectionError"""
        while self.sock and select.select([self.sock], [], [], 0)[0]:
            d = self.sock.recv(65536)
            if not d:
                raise ConnectionError("closed by broker")
            self._rx += d
            while True:
                try:
                    pkt = mqtt_parse(self._rx)
                except ValueError as e:
                    raise ConnectionError(str(e))
                if pkt is None:
                    break
                self._handle(*pkt)

    def _handle(self, ptype: int, flags: int, body: bytes):
        if ptype != 3 or self.on_message is None or len(body) < 2:        # PUBLISH 以外（SUBACK・PINGRESP）は読み捨てる
            return
        tl = int.from_bytes(body[:2], "big")
        topic = body[2:2 + tl].decode("utf-8", "replace")
        pos = 2 + tl + (2 if (flags >> 1) & 3 else 0)                      # QoS 1・2 なら packet id が付く（QoS 0 で頼んだので通常は付かない）
        if topic in self.subscribe_topics:
            try:
                self.on_message(topic, body[pos:])
            except Exception as e:                                          # 受け取った中身が変でも、橋渡しは止めない
                log(f"ignored a bad {topic} message ({type(e).__name__}: {e})")

    def _send(self, data: bytes) -> bool:
        try:
            self._drain()
            self.sock.sendall(data)
            self._last_send = self.clock()
            return True
        except OSError as e:
            self._drop_connection(str(e) or type(e).__name__)
            self._next_try = self.clock()          # 切れたあとの最初のつなぎ直しは待たない
            return False

    def publish(self, topic: str, payload: bytes, retain: bool = False) -> bool:
        """送れたら True。つながっていない・送れなかったら捨てて False（あとから送り直さない）"""
        if self.sock is None and self.clock() >= self._next_try:
            self._connect()
        if self.sock is not None and self._send(mqtt_publish(topic, payload, retain)):
            self.sent += 1
            return True
        if self.sock is None and self.clock() >= self._next_try:        # 切れた直後なら、すぐ 1 回つなぎ直す
            if self._connect() and self._send(mqtt_publish(topic, payload, retain)):
                self.sent += 1
                return True
        self.dropped += 1
        return False

    def tick(self):
        """送るものがない間も、接続を保つ（keepalive の半分の間隔で PINGREQ）。購読していれば、届いたものを読む。
        購読しているときは、送るものがなくてもつなぐ（出撃の情報を待つため）"""
        if self.sock is None and self.subscribe_topics and self.clock() >= self._next_try:
            self._connect()
        if self.sock:
            try:
                self._drain()
            except OSError as e:
                self._drop_connection(str(e) or type(e).__name__)
                self._next_try = self.clock()
                return
        if self.sock and self.clock() - self._last_send > self.keepalive / 2:
            self._send(mqtt_pingreq())

    def close(self):
        if self.sock:
            try:
                self.sock.sendall(mqtt_disconnect())
            except OSError:
                pass
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None


# ---------------------------------------------------------------------------
# 橋渡し本体
# ---------------------------------------------------------------------------
def open_udp_listener(target: str) -> socket.socket:
    """target は port か ip:port。port だけなら 127.0.0.1 で待つ。マルチキャスト（224〜239.x.x.x）なら参加する"""
    ip, _, port = target.rpartition(":")
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    multicast = bool(ip) and 224 <= int(ip.split(".")[0]) <= 239
    s.bind(("" if multicast else (ip or "127.0.0.1"), int(port)))
    if multicast:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, struct.pack("4s4s", socket.inet_aton(ip), socket.inet_aton("0.0.0.0")))
    s.setblocking(False)
    return s


STATUS_SCHEMA = 1


def build_status(sortie: SortieTracker | None, pub, broker: str, now: float | None = None, sending: dict | None = None) -> dict:
    """橋渡しの状態（測位サーバの画面に出す）。referee: alive（playerView が来ている）/ down（来ない）/ unknown（読んでいない = --select all・--dry-run）。
    ブローカーにつながっていないときは playerView が来ないので down になるが、broker_connected で原因を区別できる"""
    age = sortie.age() if sortie is not None else None
    if sortie is None:
        referee = "unknown"
    else:
        referee = "alive" if sortie.alive() else "down"
    return dict(schema=STATUS_SCHEMA, t=round(time.time() if now is None else now, 2), pid=os.getpid(), broker=broker,
                broker_connected=bool(getattr(pub, "connected", False)), referee=referee,
                referee_age_s=None if age is None else round(age, 1),
                phase=sortie.phase() if sortie is not None else None,
                game=sortie.game() if sortie is not None else None,
                sending=sending)


def write_status(path: str, status: dict) -> bool:
    """状態ファイルを書く（途中の内容を読まれないよう、一時ファイルに書いてから置き換える）。書けなくても橋渡しは止めない"""
    tmp = f"{path}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(status, f)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


class Bridge:
    """UDP で受けたフレームのうち最新のものを、決めた周期で position/raw へ送る。
    周期の間に何フレーム来ても、送るのは最新の 1 つ。新しいフレームが来ていなければ送らない"""

    def __init__(self, sock: socket.socket | None, publisher, rate_hz: float = 10.0, topic: str = POSITION_RAW_TOPIC,
                 id_map: dict | None = None, send_degraded: bool = True, live_only: bool = False,
                 stats_every: float = 0.0, dry_run: bool = False, out=None, dummy: DummyFrames | None = None,
                 sortie: SortieTracker | None = None, match: str = "slot", mode: str = "raw", field: tuple | None = None,
                 with_dummy: bool = False, phases: frozenset | None = None, status_file: str | None = None, broker: str = ""):
        """status_file を渡すと、1 秒ごとに橋渡しと審判システムの生存の状態をそのファイルへ書く（測位サーバの画面用。審判システムへは何も送らない）。
        dummy があるときは、UDP（sock）は使わず、ダミーのフレームを送る。
        sortie があるときは、出撃している枠の位置だけを送る（出撃の情報がないあいだは何も送らない）。match は枠の決め方（"team" / "slot"）。
        phases（sortie が要る）を渡したときは、審判システムの試合の状態（game/playerView の gamePhase）がその中のときだけ送る
        （状態がわからないときも送らない）。None なら状態では絞らない。views では、送らない状態になった最初のフレームで、出していた位置を 1 回だけ空にする"""
        if phases is not None and sortie is None:
            raise ValueError("phases needs sortie (the game phase is read from game/playerView)")
        self.sortie, self.match = sortie, match
        self.status_file, self.broker = status_file, broker
        self._send_state, self._send_robots, self._last_send = "idle", 0, None
        self._send_slots: dict | None = None
        self._send_tags: list | None = None          # 出撃中の Tag の ID（画面で絞るため。status_file の sending.tags）。出撃で絞っていない・送らない状態のときは None
        self.phases = phases
        self._last_phase = object()                           # まだ状態を見ていない（最初に見た状態をログに出すため、どの状態とも違うものにしておく）
        self._sent = False                                    # views で位置を出して、まだ空にしていない（送らない状態になったら 1 回だけ空にする）
        self.with_dummy = with_dummy                          # live_only のとき、LIVE に加えて DUMMY（測位サーバのダミー）のフレームも送る（ログの再生は送らない）
        self.mode, self.field_override = mode, field          # mode: "raw"（position/raw へ）/ "views"（position/red・blue・all へ。retain 付き）
        self._last_slots: dict | None = None
        self._waiting_logged = False
        self.sock, self.pub, self.dummy = sock, publisher, dummy
        self.interval = 1.0 / rate_hz
        self.topic, self.id_map = topic, id_map or {}
        self.send_degraded, self.live_only = send_degraded, live_only
        self.stats_every, self.dry_run = stats_every, dry_run
        self.out = out or sys.stdout
        self.asm = FrameAssembler()
        self.frames_in = 0
        self.skipped = 0
        self.unmapped: set = set()

    def _drain_udp(self):
        latest = None
        while True:
            try:
                d = self.sock.recv(65535)
            except (BlockingIOError, InterruptedError):
                return latest
            f = self.asm.feed(d)
            if f is not None:
                self.frames_in += 1
                latest = f

    def _publish(self, frame: dict):
        fmode = str(frame.get("mode", ""))
        is_dummy = fmode.startswith("DUMMY")
        if self.live_only and not (fmode.startswith("LIVE") or (self.with_dummy and is_dummy)):
            self.skipped += 1
            return
        slots = None
        if self.sortie is not None:
            slots = self.sortie.slots()
            if slots != self._last_slots:
                self._last_slots = slots
                self._waiting_logged = slots is None
                if slots is None:
                    log("no sortie information from the referee system (game/playerView); sending no positions until it arrives")
                else:
                    log("sortie: " + (", ".join(f"{a}={t[0]}" + (f"/{t[1]}" if t[1] else "") for a, t in sorted(slots.items())) or "(none registered)"))
            if slots is None:
                self._send_state, self._send_robots, self._send_tags = "waiting for sortie info", 0, None
                return
            if self.phases is not None:                       # 試合の状態で絞る: セッティング開始から送り、試合終了（Finished）・Standby では送らない
                phase = self.sortie.phase()
                sending = phase in self.phases
                if phase != self._last_phase:
                    self._last_phase = phase
                    log(f"game phase: {phase or 'unknown'} ({'sending' if sending else 'not sending'} positions)")
                if not sending:
                    self._send_state, self._send_robots, self._send_tags = f"not sending (phase {phase or 'unknown'})", 0, None
                    self._stop_sending(frame)
                    return
        positions = to_positions(frame, self.id_map, self.send_degraded, slots, self.match, slot_fallback=is_dummy)
        for r in ([] if slots is not None and self.match == "team" else frame.get("robots", [])):     # 出撃で絞るときは、出撃していないのは普通なので警告しない
            if r.get("id") not in self.unmapped and r.get("id") not in self.id_map and alliance_id(r.get("name")) is None:
                self.unmapped.add(r.get("id"))
                log(f"robot id {r.get('id')} (name {r.get('name')!r}) has no AllianceID, so it is not sent "
                    f"(use --id-map {r.get('id')}=Red1 etc.)")
        t = float(frame.get("t") or time.time())
        self._send_state, self._send_robots = ("sending" if positions else "no robots to send"), len(positions)
        tmap = sortie_tag_map(frame, self.id_map, slots, self.match, slot_fallback=is_dummy) if slots is not None else None
        self._send_tags, self._send_slots = (sorted(tmap), tmap) if tmap is not None else (None, None)
        if self.mode == "views":
            self._send_views(frame, positions, t)              # 空でも送る（出撃が変わった・見失ったロボットを地図から消すため）
            self._sent = True
            self._last_send = time.monotonic()
            return
        if not positions:
            return
        self._last_send = time.monotonic()
        payload = build_payload(positions, t)
        if self.dry_run:
            print(payload.decode(), file=self.out, flush=True)
        else:
            self.pub.publish(self.topic, payload)

    def _send_views(self, frame: dict, positions: list[dict], t: float) -> bool:
        """position/red・blue・all へ出す（retain 付き）。全部出せたら True。フィールドの大きさが分からなければ出せない（False。地図の縮尺が決まらない）"""
        f = frame.get("field") or {}
        field = self.field_override or ((float(f["w"]), float(f["h"])) if isinstance(f.get("w"), (int, float)) and isinstance(f.get("h"), (int, float)) else None)
        if field is None:
            return False
        ok = True
        for topic, payload in build_views(positions, t, field).items():
            if self.dry_run:
                print(f"{topic} {payload.decode()}", file=self.out, flush=True)
            else:
                ok = self.pub.publish(topic, payload, retain=True) and ok
        return ok

    def send_stats(self) -> dict:
        """状態ファイルの sending: 何台分を送っているか・最後に送ってからの秒数・対応づけられなかったロボットの数"""
        return dict(state=self._send_state, robots=self._send_robots, tags=self._send_tags, slots={str(k): v for k, v in (self._send_slots or {}).items()} if self._send_tags is not None else {}, unmapped=len(self.unmapped), sent=self.pub.sent, dropped=self.pub.dropped,
                    last_send_age_s=None if self._last_send is None else round(time.monotonic() - self._last_send, 1))

    def _stop_sending(self, frame: dict):
        """送らない状態（試合終了・セッティングの前など）。views で位置を出していたなら、position/red・blue・all を 1 回だけ空にする
        （retain された最後の位置が残って、後から開いた画面に終わった試合の位置が出ないように）。出せなかったら次のフレームでもう一度。
        position/raw は retain がなく、審判システムが 3 秒で表示から外すので、何もしない"""
        if self.mode == "views" and self._sent and self._send_views(frame, [], float(frame.get("t") or time.time())):
            self._sent = False

    def run(self, stop: threading.Event):
        next_tick = time.monotonic()
        next_stats = time.monotonic() + self.stats_every
        latest, fresh = None, False
        next_status = 0.0
        while not stop.is_set():
            wait = min(0.1, max(0.0, next_tick - time.monotonic()))
            if self.dummy is not None:
                stop.wait(wait)
            elif select.select([self.sock], [], [], wait)[0]:
                f = self._drain_udp()
                if f is not None:
                    latest, fresh = f, True
            now = time.monotonic()
            if now >= next_tick:
                next_tick = max(next_tick + self.interval, now)
                if self.dummy is not None:
                    latest, fresh = self.dummy.frame(time.time()), True
                    self.frames_in += 1
                if fresh and latest is not None:
                    fresh = False
                    self._publish(latest)
                self.pub.tick()
            if self.status_file and now >= next_status:
                next_status = now + 1.0
                write_status(self.status_file, build_status(self.sortie, self.pub, self.broker, sending=self.send_stats()))
            if self.stats_every and now >= next_stats:
                next_stats = now + self.stats_every
                sl = self.sortie.slots() if self.sortie is not None else None
                log(f"{'DUMMY DATA, ' if self.dummy else ''}frames in {self.frames_in}, sent {self.pub.sent}, dropped {self.pub.dropped}, "
                    f"broker {'connected' if self.pub.connected else 'NOT connected'}"
                    + ("" if self.sortie is None else f", sortie {'unknown' if sl is None else f'{len(sl)} slots'}")
                    + ("" if self.phases is None else f", game phase {self.sortie.phase() or 'unknown'}"))


# ---------------------------------------------------------------------------
# 起動
# ---------------------------------------------------------------------------
def parse_id_map(items: list[str]) -> dict[int, str]:
    """["3=Red3", ...] → {3: "Red3"}。Tag の ID と AllianceID の対応。不正なら ValueError"""
    out: dict[int, str] = {}
    for it in items:
        k, eq, v = it.partition("=")
        if not eq or not k.strip().isdigit():
            raise ValueError(f"--id-map must be TAG_ID=AllianceID (e.g. 3=Red3): {it!r}")
        if v not in ALLIANCE_IDS:
            raise ValueError(f"invalid AllianceID {v!r} (valid: {', '.join(sorted(ALLIANCE_IDS))})")
        out[int(k)] = v
    if len(set(out.values())) != len(out):
        raise ValueError("--id-map assigns the same AllianceID to more than one tag")
    return out


def parse_hostport(s: str, default_port: int = 1883) -> tuple[str, int]:
    host, sep, port = s.rpartition(":")
    if not sep:
        return s, default_port
    if not host or not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError(f"expected HOST:PORT: {s!r}")
    return host, int(port)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Forward robot positions from the positioning server to the referee system "
                                             "(MQTT position/raw). Send-only; never subscribes.")
    ap.add_argument("--udp", default="47101", help="where to listen for the server's UDP distribution: PORT or IP:PORT "
                                                   "(default 47101 on 127.0.0.1; start the server with --pub-udp 127.0.0.1:47101)")
    ap.add_argument("--mqtt", default="localhost:1883", help="referee-side MQTT broker HOST[:PORT] (default localhost:1883)")
    ap.add_argument("--topic", default=POSITION_RAW_TOPIC, help=f"topic to publish to (default {POSITION_RAW_TOPIC})")
    ap.add_argument("--rate", type=float, default=10.0, help="max publish rate in Hz (default 10; the referee side re-publishes every 200 ms)")
    ap.add_argument("--publish", choices=["views", "raw"], default="views",
                    help="views (default): publish the pilot-screen topics position/red, position/blue and position/all (retained) directly, "
                         "so nothing has to be added on the referee side. raw: publish only position/raw and let the referee side's relay split it")
    ap.add_argument("--field", metavar="W,H", help="field size in m sent with the positions (default: the server's field, e.g. 12,8)")
    ap.add_argument("--select", choices=["sortie", "all"], default="sortie",
                    help="sortie (default): send only the robots the referee system has sent out (read from game/playerView; nothing is sent "
                         "until that arrives). all: send every robot regardless (testing)")
    ap.add_argument("--match", choices=["team", "slot"], default=None,
                    help="how a tag is matched to a sortie slot. team (default with --select sortie): the tag's robot name equals the team code "
                         "(CoRE-1: 'TKG/Attacker' when one team sends several). slot: the robot name 'RED 1' -> Red1 (default with --select all)")
    ap.add_argument("--phases", default=None, metavar="LIST",
                    help="send positions only while the referee system's game phase (gamePhase in game/playerView) is one of these, comma-separated "
                         f"(default {','.join(p for p in GAME_PHASES if p in DEFAULT_SEND_PHASES)}: from the start of the setting time until the match ends; "
                         "nothing is sent in Standby or Finished, and while the phase is unknown). 'any' = do not look at the phase. Needs --select sortie")
    ap.add_argument("--sortie-topic", default=PLAYER_VIEW_TOPIC, help=f"topic to read the sortie from (default {PLAYER_VIEW_TOPIC}; read-only)")
    ap.add_argument("--sortie-stale", type=float, default=5.0, metavar="SEC",
                    help="treat the sortie as unknown after this many seconds without an update (default 5; the referee system sends at least once a second)")
    ap.add_argument("--status-file", metavar="PATH",
                    help="write the bridge's state (and whether the referee system is alive: game/playerView arriving) to this JSON file every second, "
                         "for the positioning server's screen (live_server.py --aref-status PATH). Nothing is sent to the referee system")
    ap.add_argument("--no-degraded", action="store_true", help="do not send robots whose quality is 'degraded'")
    ap.add_argument("--with-dummy", action="store_true",
                    help="send LIVE frames and also the positioning server's DUMMY frames (the dashboard's DUMMY button: made-up robots), but never a log replay. "
                         "For rehearsing the referee screens through the whole chain. Never use during a real match")
    ap.add_argument("--live-only", action="store_true", help="send only frames whose mode is LIVE (never forward a log replay)")
    ap.add_argument("--id-map", action="append", default=[], metavar="TAG_ID=AllianceID",
                    help="map a tag id to an AllianceID (e.g. 3=Red3). Default: robot name 'RED 3' -> Red3. Repeatable")
    ap.add_argument("--client-id", default="core-uwb-bridge", help="MQTT client id (default core-uwb-bridge)")
    ap.add_argument("--stats-every", type=float, default=10.0, help="print a status line every N seconds (0 = off)")
    ap.add_argument("--dummy", action="store_true", help="send moving DUMMY robots instead of the positioning server's data "
                                                         "(no UDP needed; for testing the referee side. Never use during a real match)")
    ap.add_argument("--dummy-robots", type=int, default=5, help="dummy robots per team, 1-7 (default 5; CoRE-1 has 7)")
    ap.add_argument("--dummy-dropout", type=float, default=0.0, metavar="SEC",
                    help="make dummy RED 1 go 'lost' periodically (cycle 3 x SEC, last third lost) to test the referee's 3 s expiry")
    ap.add_argument("--dry-run", action="store_true", help="print the payloads to stdout instead of connecting to the broker")
    a = ap.parse_args(argv)
    try:
        id_map = parse_id_map(a.id_map)
        host, port = parse_hostport(a.mqtt)
        if not 0 < a.rate <= 100:
            raise ValueError("--rate must be above 0 and at most 100")
        if a.with_dummy and a.live_only:
            raise ValueError("--with-dummy and --live-only cannot be used together (--with-dummy already means LIVE plus the server's DUMMY frames)")
        if a.dummy and a.live_only:
            raise ValueError("--dummy and --live-only cannot be used together (dummy frames are never LIVE; this keeps dummy data out of a real match)")
        dummy = DummyFrames(a.dummy_robots, dropout_s=a.dummy_dropout) if a.dummy else None
        phases = DEFAULT_SEND_PHASES if a.phases is None else parse_phases(a.phases)
    except ValueError as e:
        ap.error(str(e))
    sock = None
    if not a.dummy:
        try:
            sock = open_udp_listener(a.udp)
        except (OSError, ValueError) as e:
            ap.error(f"cannot listen on UDP {a.udp}: {e}")
    select = a.select
    if a.dry_run and select == "sortie":
        select = "all"                                  # ブローカーにつながないので、出撃の情報は読めない
        log("dry run does not connect to the broker, so it cannot read the sortie: printing every robot (--select all)")
    if a.dummy and select == "sortie" and a.match == "team":
        ap.error("--dummy robots are named 'RED 1' etc., so use --match slot (or --select all) with --dummy")
    if select == "all":
        if phases is not None and a.phases is not None:
            ap.error("--phases needs --select sortie (the game phase is read from game/playerView, which --select all and --dry-run do not read)")
        phases = None                                   # game/playerView を読まないので、状態はわからない。状態では絞らない
    field = None
    if a.field:
        try:
            w, h = (float(v) for v in a.field.split(","))
            if not (w > 0 and h > 0):
                raise ValueError
            field = (w, h)
        except ValueError:
            ap.error("--field must be W,H in metres (e.g. 12,8)")
    match = a.match or ("team" if select == "sortie" and not a.dummy else "slot")      # ダミーのロボット名は RED 1 なので、枠の名前で対応づける
    sortie = SortieTracker(a.sortie_stale) if select == "sortie" else None
    pub = None if a.dry_run else MqttPublisher(host, port, a.client_id, subscribe=[a.sortie_topic] if sortie else None,
                                               on_message=sortie.on_message if sortie else None)
    if a.dry_run:
        class _Null:
            sent = dropped = 0
            connected = False

            def tick(self): pass
            def close(self): pass
        pub = _Null()
    br = Bridge(sock, pub, rate_hz=a.rate, topic=a.topic, id_map=id_map, send_degraded=not a.no_degraded,
                live_only=a.live_only or a.with_dummy, with_dummy=a.with_dummy, stats_every=a.stats_every, dry_run=a.dry_run, dummy=dummy,
                sortie=sortie, match=match, mode=a.publish, field=field, phases=phases,
                status_file=a.status_file, broker=f"{host}:{port}")
    stop = threading.Event()
    for sg in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sg, lambda *_: stop.set())
    if a.dummy:
        log("*** DUMMY DATA: sending made-up robot positions, NOT real measurements. Do not use during a real match. ***")
    log(("DUMMY mode (no UDP input); " if a.dummy else f"listening on UDP {a.udp}; ")
        + ("dry run (printing payloads)" if a.dry_run else f"publishing to {host}:{port} topic "
                                                     + (f"{a.topic}" if a.publish == "raw" else "position/red, position/blue, position/all (retained)") + f" at <= {a.rate:g} Hz")
        + (f"; sending only the robots sent out in {a.sortie_topic} (matched by {match}; read-only)" if sortie else "; sending every robot (--select all)")
        + ("" if phases is None else f"; only while the game phase is {'/'.join(p for p in GAME_PHASES if p in phases)}"))
    try:
        br.run(stop)
    finally:
        if a.status_file:
            try:
                os.remove(a.status_file)               # 止まったら状態ファイルを消す（サーバが「橋渡しなし」と判断できるように）
            except OSError:
                pass
        pub.close()
        if sock:
            sock.close()
    log("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
