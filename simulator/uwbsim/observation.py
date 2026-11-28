"""L1 観測: 無線に依存しない「受信した」という事実（docs/UPPER_LAYER.md）

測位の計算（L2 以上）は、UDP の報告・UWB フレーム・Anchor パケットのバイト列を知らない。知っているのは、この型だけ。
別の無線（チップ・Anchor のファーム・パケット形式）に取り替えるときは、その無線の出力を RxEvent にするアダプタを 1 つ書けばよく、
上の層（測定・校正・推定・配信）は変わらない。今のアダプタは decode_report（この PoC の UDP 報告 → 観測）。

  RxEvent       受信ノード（Tag・基準点）が、Anchor 1 台のパケットを 1 回受信した、という観測
  AnchorFrame   そのパケットの中身（送信元・番号・送信時刻・他の Anchor を聞いた記録）。バイト列は残さない
  ReportInfo    報告（UDP 1 つ）の情報。UDP の欠けの監視に使う
  ObservedReport  報告 1 つ分（ReportInfo ＋ RxEvent の並び）
  report_to_json / report_from_json   観測のログ形式（JSON Lines の 1 行）。バイト列のログ（raw.log）と違い、無線に依存しない

時刻は、ノード自身の時計の tick（40bit の生の値）。1 tick = TICK_S 秒、距離は c · TICK_S（protocol.py の定数）。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from . import protocol as P

NODE_TAG = P.NODE_TAG
NODE_REF = P.NODE_REF

# Anchor パケットの flags（意味だけをここで決める。値は今のパケット形式と同じ）
FLAG_MASTER = 0x01
FLAG_SYNC_LOST = 0x02
FLAG_DEFAULT_CFG = 0x04


@dataclass(frozen=True)
class Heard:
    """Anchor が、他の Anchor のパケットを聞いた記録（その Anchor の時計での受信時刻）"""
    anchor_id: int
    seq: int
    rx_ts: int


@dataclass(frozen=True)
class AnchorFrame:
    """Anchor が送ったパケットの中身。tx_ts は送信した Anchor 自身の時計の送信時刻、rx は直近に聞いた他の Anchor"""
    anchor_id: int
    seq: int
    tx_ts: int
    flags: int = 0
    cfg_ver: int = 0
    rx: tuple = ()          # tuple[Heard, ...]


@dataclass(frozen=True)
class RxEvent:
    """受信ノード node = (種別, ID) が、Anchor のパケット frame を、自分の時計の rx_ts に受信した。
    frame が None なら、パケットの中身が読めなかった（壊れている・知らない種類）。受信電力はそのまま数えるので残す。
    rx_pwr, fp_pwr は dBm（fp_pwr は第 1 到来波）。差が大きいと、遮られた（NLOS）疑い"""
    node: tuple
    server_t: float
    rx_ts: int
    rx_pwr: float
    fp_pwr: float
    frame: AnchorFrame | None


@dataclass(frozen=True)
class ReportInfo:
    node: tuple
    server_t: float
    udp_seq: int
    host_ms: int
    n_records: int


@dataclass(frozen=True)
class ObservedReport:
    info: ReportInfo
    events: tuple = ()      # tuple[RxEvent, ...]


# ---------------------------------------------------------------------------
# アダプタ: この PoC の UDP 報告（protocol.py）→ 観測
def decode_report(server_t: float, data: bytes) -> ObservedReport | None:
    """UDP の報告のバイト列を観測にする。報告が読めなければ None。Anchor パケットが読めない記録は frame=None の観測にする"""
    try:
        rep = P.Report.decode(data)
    except Exception:
        return None
    node = (rep.node_type, rep.node_id)
    events = []
    for r in rep.records:
        try:
            pkt = P.AnchorPacket.decode(r.payload)
            frame = AnchorFrame(pkt.anchor_id, pkt.seq, pkt.tx_ts, pkt.flags, pkt.cfg_ver,
                                tuple(Heard(e.anchor_id, e.seq, e.rx_ts) for e in pkt.rx))
        except Exception:
            frame = None
        events.append(RxEvent(node, server_t, r.rx_ts, r.rx_pwr, r.fp_pwr, frame))
    return ObservedReport(ReportInfo(node, server_t, rep.udp_seq, rep.host_ms, len(rep.records)), tuple(events))


# ---------------------------------------------------------------------------
# 観測のログ形式（JSON Lines）
def report_to_json(rep: ObservedReport) -> str:
    i = rep.info
    return json.dumps(dict(
        node=list(i.node), t=i.server_t, udp_seq=i.udp_seq, host_ms=i.host_ms, n=i.n_records,
        ev=[dict(rx_ts=e.rx_ts, rx_pwr=e.rx_pwr, fp_pwr=e.fp_pwr,
                 fr=None if e.frame is None else dict(
                     a=e.frame.anchor_id, s=e.frame.seq, tx=e.frame.tx_ts, fl=e.frame.flags, cv=e.frame.cfg_ver,
                     rx=[[h.anchor_id, h.seq, h.rx_ts] for h in e.frame.rx])) for e in rep.events]),
        separators=(",", ":"))


def report_from_json(line: str) -> ObservedReport:
    d = json.loads(line)
    node = tuple(d["node"])
    events = tuple(RxEvent(node, d["t"], e["rx_ts"], e["rx_pwr"], e["fp_pwr"],
                           None if e["fr"] is None else AnchorFrame(
                               e["fr"]["a"], e["fr"]["s"], e["fr"]["tx"], e["fr"]["fl"], e["fr"]["cv"],
                               tuple(Heard(*h) for h in e["fr"]["rx"]))) for e in d["ev"])
    return ObservedReport(ReportInfo(node, d["t"], d["udp_seq"], d["host_ms"], d["n"]), events)
