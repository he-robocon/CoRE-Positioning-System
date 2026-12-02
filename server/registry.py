"""ノードの台帳: UDP で報告してくる Tag・基準点の RPi の「取得元」（IP・ポート）と、初めて見た時刻など

測位の計算（simulator/uwbsim/server.py）は報告の中身だけを見て、どの IP から来たかは知らない。
このファイルは、サーバが UDP を受けたときに分かる「取得元」を覚えておく（校正ページの Tag タブに出す）。
HTTP や測位に依存しない（実機なしでテストできる）。時刻は呼ぶ側が渡す（server_t = サーバ起動からの秒）。

  seen(key, addr, t, wall)   報告を 1 つ受けた。新しいノード・取得元が変わった・同時に別の IP から来た、のどれかなら
                             そのことを返す（それ以外は None）。addr = (ip, port)。再生のように取得元がなければ None
  info(key, now)             1 ノードの情報（なければ None）
  bad(addr)                  報告として読めないパケットを受けた（送り元ごとに数える）
"""
from __future__ import annotations

CONFLICT_S = 10.0       # この秒数以内に別の IP からも来ていたら、同時に使われている（同じ id を 2 台が使っている）とみなす


class NodeRegistry:
    MAX_SOURCES = 8           # 1 ノードあたり覚えておく取得元（IP）の数。古いものから捨てる
    MAX_BAD = 32              # 読めないパケットの送り元として覚える IP の数

    def __init__(self):
        self.nodes: dict[tuple, dict] = {}      # (node_type, node_id) -> {first_wall, first_t, last_t, reports, sources: {ip: {...}}, last_ip}
        self._bad: dict[str, int] = {}

    def seen(self, key: tuple, addr, t: float, wall: str):
        ip, port = (addr[0], int(addr[1])) if addr else (None, None)
        e = self.nodes.get(key)
        if e is None:
            e = self.nodes[key] = dict(first_wall=wall, first_t=t, last_t=t, reports=0, sources={}, last_ip=None, port=None)
            result = "new"
        else:
            result = None
        e["reports"] += 1
        e["last_t"] = t
        if ip is None:
            return result
        prev_ip = e["last_ip"]
        src = e["sources"].get(ip)
        if src is None:
            if len(e["sources"]) >= self.MAX_SOURCES:        # いちばん古い取得元を捨てる
                oldest = min(e["sources"], key=lambda k: e["sources"][k]["last_t"])
                del e["sources"][oldest]
            src = e["sources"][ip] = dict(first_t=t, first_wall=wall, last_t=t, reports=0, port=port)
        # 取得元が変わったとき: 前の IP が最近まで来ていたなら「同時に使っている」、しばらく来ていなければ「移った」
        if prev_ip is not None and prev_ip != ip and result is None:
            prev = e["sources"].get(prev_ip)
            if prev is not None and t - prev["last_t"] <= CONFLICT_S:
                result = ("conflict", prev_ip, ip)
            else:
                result = ("moved", prev_ip, ip)
        src["reports"] += 1
        src["last_t"] = t
        src["port"] = port
        e["last_ip"], e["port"] = ip, port
        return result

    def info(self, key: tuple, now: float):
        e = self.nodes.get(key)
        if e is None:
            return None
        srcs = [dict(ip=ip, port=s["port"], reports=s["reports"], first_seen=s["first_wall"], age=round(now - s["last_t"], 2))
                for ip, s in sorted(e["sources"].items(), key=lambda kv: -kv[1]["last_t"])]
        recent = [s for s in srcs if s["age"] <= CONFLICT_S]
        return dict(ip=e["last_ip"], port=e["port"] if e["last_ip"] else None, first_seen=e["first_wall"],
                    age=now - e["last_t"], reports=e["reports"], sources=srcs, multi_source=len(recent) > 1)

    def bad(self, addr):
        ip = addr[0] if addr else "?"
        if ip not in self._bad and len(self._bad) >= self.MAX_BAD:
            return
        self._bad[ip] = self._bad.get(ip, 0) + 1

    def bad_sources(self) -> list[dict]:
        return [dict(ip=ip, count=n) for ip, n in sorted(self._bad.items(), key=lambda kv: -kv[1])]
