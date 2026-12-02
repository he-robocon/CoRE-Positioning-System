"""packet-spec v0.2 に基づくUWBフレームとUDP報告のエンコード/デコード。

実機（Tab5 / RPi）のファームウェアと同じバイト列をここで定義する。
多バイト値はすべてリトルエンディアン。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

# ---- 定数 -----------------------------------------------------------------
C = 299_792_458.0                      # 光速 [m/s]
TICK_HZ = 128 * 499.2e6                # DW3000 タイムスタンプ周波数 (63.8976 GHz)
TICK_S = 1.0 / TICK_HZ                 # ≒15.65 ps
TS_MASK = (1 << 40) - 1                # 40bit タイムスタンプ
TS_WRAP = 1 << 40
DX_TIME_RES = 512                      # 遅延送信の分解能（下位9bitが無視される）

PAN_ID = 0xC0E2
FC_DATA_SHORT = 0x8841                 # data frame, PAN ID compression, short dst/src
BROADCAST = 0xFFFF

TYPE_ANCHOR = 0x01

NODE_TAG = 0
NODE_REF = 1

REPORT_MAGIC = b"UW"
REPORT_VER = 1


# ---- 40bit 値 ---------------------------------------------------------------
def pack_u40(v: int) -> bytes:
    return (v & TS_MASK).to_bytes(5, "little")


def unpack_u40(b: bytes, off: int = 0) -> int:
    return int.from_bytes(b[off:off + 5], "little")


def ts_diff(a: int, b: int) -> int:
    """a - b を 40bit の剰余で、符号付き（-2^39 .. 2^39）で返す。"""
    d = (a - b) & TS_MASK
    if d >= (1 << 39):
        d -= TS_WRAP
    return d


# ---- CRC16 (IEEE 802.15.4 FCS, CRC-16/KERMIT) -----------------------------
def crc16_kermit(data: bytes) -> int:
    crc = 0x0000
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc & 0xFFFF


# ---- 802.15.4 フレーム -----------------------------------------------------
def build_frame(seq: int, src: int, payload: bytes) -> bytes:
    hdr = struct.pack("<HBHHH", FC_DATA_SHORT, seq & 0xFF, PAN_ID, BROADCAST, src)
    body = hdr + payload
    return body + struct.pack("<H", crc16_kermit(body))


def parse_frame(frame: bytes) -> tuple[int, int, bytes]:
    """(mac_seq, src, payload) を返す。FCS不一致なら ValueError。"""
    if len(frame) < 11:
        raise ValueError("frame too short")
    body, fcs = frame[:-2], struct.unpack("<H", frame[-2:])[0]
    if crc16_kermit(body) != fcs:
        raise ValueError("FCS mismatch")
    fc, seq, pan, dst, src = struct.unpack("<HBHHH", body[:9])
    return seq, src, body[9:]


# ---- Anchor パケット (type 0x01) ------------------------------------------
@dataclass
class RxEntry:
    anchor_id: int
    seq: int
    rx_ts: int


@dataclass
class AnchorPacket:
    cfg_ver: int
    anchor_id: int
    seq: int
    tx_ts: int
    flags: int = 0
    rx: list[RxEntry] = field(default_factory=list)

    FLAG_MASTER = 0x01
    FLAG_SYNC_LOST = 0x02
    FLAG_DEFAULT_CFG = 0x04

    def encode(self) -> bytes:
        out = bytearray(struct.pack("<BBBB", TYPE_ANCHOR, self.cfg_ver, self.anchor_id, self.seq & 0xFF))
        out += pack_u40(self.tx_ts)
        out += struct.pack("<BB", self.flags, len(self.rx))
        for e in self.rx:
            out += struct.pack("<BB", e.anchor_id, e.seq & 0xFF) + pack_u40(e.rx_ts)
        return bytes(out)

    @classmethod
    def decode(cls, b: bytes) -> "AnchorPacket":
        if len(b) < 11 or b[0] != TYPE_ANCHOR:
            raise ValueError("not an anchor packet")
        _, cfg_ver, aid, seq = struct.unpack("<BBBB", b[:4])
        tx_ts = unpack_u40(b, 4)
        flags, n = struct.unpack("<BB", b[9:11])
        if len(b) < 11 + 7 * n:
            raise ValueError("truncated anchor packet")
        rx = []
        for k in range(n):
            o = 11 + 7 * k
            rx.append(RxEntry(b[o], b[o + 1], unpack_u40(b, o + 2)))
        return cls(cfg_ver, aid, seq, tx_ts, flags, rx)


# ---- Tag → サーバ 生データ報告 (UDP) -------------------------------------
@dataclass
class RxRecord:
    rx_ts: int
    fp_pwr: float          # dBm
    rx_pwr: float          # dBm
    cir_q: int
    flags: int
    payload: bytes         # UWBフレームのペイロード（MACヘッダ・FCSを除く）


@dataclass
class Report:
    node_type: int
    node_id: int
    udp_seq: int
    host_ms: int
    records: list[RxRecord]

    HDR = struct.Struct("<2sBBBHIB")     # 12B
    REC = struct.Struct("<5shhBBB")      # 12B（rx_tsは5Bのbytesとして扱う）

    def encode(self) -> bytes:
        out = bytearray(self.HDR.pack(REPORT_MAGIC, REPORT_VER, self.node_type, self.node_id,
                                      self.udp_seq & 0xFFFF, self.host_ms & 0xFFFFFFFF, len(self.records)))
        for r in self.records:
            out += self.REC.pack(pack_u40(r.rx_ts), int(round(r.fp_pwr * 100)), int(round(r.rx_pwr * 100)),
                                 r.cir_q & 0xFF, r.flags & 0xFF, len(r.payload))
            out += r.payload
        return bytes(out)

    @classmethod
    def peek_node(cls, b: bytes):
        """報告の送り元のノード (node_type, node_id) を、ヘッダだけ読んで返す（中身は読まない）。
        報告として読めなければ None"""
        if len(b) < cls.HDR.size:
            return None
        magic, ver, ntype, nid = struct.unpack_from("<2sBBB", b, 0)
        if magic != REPORT_MAGIC or ver != REPORT_VER:
            return None
        return ntype, nid

    @classmethod
    def decode(cls, b: bytes) -> "Report":
        magic, ver, ntype, nid, useq, hms, n = cls.HDR.unpack_from(b, 0)
        if magic != REPORT_MAGIC or ver != REPORT_VER:
            raise ValueError("bad report header")
        off, recs = cls.HDR.size, []
        for _ in range(n):
            ts5, fp, rp, q, fl, ln = cls.REC.unpack_from(b, off)
            off += cls.REC.size
            recs.append(RxRecord(int.from_bytes(ts5, "little"), fp / 100, rp / 100, q, fl, bytes(b[off:off + ln])))
            off += ln
        return cls(ntype, nid, useq, hms, recs)


peek_node = Report.peek_node


# ---- 生データログ（サーバが受信したUDPをそのまま保存） --------------------
LOG_REC = struct.Struct("<dH")   # サーバ受信時刻[s], 長さ


def write_log(path: str, items: list[tuple[float, bytes]]) -> None:
    with open(path, "wb") as f:
        for t, b in items:
            f.write(LOG_REC.pack(t, len(b)))
            f.write(b)


def read_log(path: str) -> list[tuple[float, bytes]]:
    out = []
    with open(path, "rb") as f:
        data = f.read()
    off = 0
    while off < len(data):
        t, ln = LOG_REC.unpack_from(data, off)
        off += LOG_REC.size
        out.append((t, data[off:off + ln]))
        off += ln
    return out
