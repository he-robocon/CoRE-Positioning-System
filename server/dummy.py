#!/usr/bin/env python3
"""ダミーのロボット（動く位置）を作る部品。実機・測位がなくても、画面・配信・審判システムを試せるようにする。
本物の測定ではない（本番では使わない）。mode は "DUMMY" で、本物と区別できる。"""
from __future__ import annotations

import math


# ---------------------------------------------------------------------------
class DummyFrames:
    """配信 API（docs/API.md）と同じ形のフレームを、時刻から作る。ロボットはフィールドの中で楕円を描いて動く（乱数なし）。
    mode は "DUMMY"。本物と同じ変換・送信を通るので、ここから先（ID の対応・MQTT・審判システム）の試験になる。
    使い道は 2 つ: 橋渡し（aref_bridge.py --dummy）と、測位サーバのダッシュボードの「DUMMY」ボタン（何も接続されていないとき）。
    dropout_s > 0 のときは、RED 1 が周期的に lost（位置が古い）になる。周期は 3 × dropout_s で、最後の 1/3 が lost
    （審判システムが更新のない ID を 3 秒で表示から外すかの確認用）"""

    def __init__(self, robots_per_team: int = 5, field: tuple[float, float] = (12.0, 8.0), dropout_s: float = 0.0):
        if not 1 <= robots_per_team <= 7:
            raise ValueError("dummy robots: 1 to 7 per team")
        self.n, self.w, self.h, self.dropout_s = robots_per_team, float(field[0]), float(field[1]), float(dropout_s)
        self.seq = 0

    def _robot(self, team: str, i: int, t: float) -> dict:
        side = 0.3 if team == "red" else 0.7
        cx, cy = self.w * (side + 0.04 * ((i * 3) % 5 - 2)), self.h * i / (self.n + 1)
        rx, ry = min(1.0 + 0.3 * (i % 4), self.w * 0.15), min(0.8 + 0.2 * (i % 3), self.h * 0.12)
        w = (0.25 + 0.07 * i) * (1 if team == "red" else -1)       # 赤は反時計回り、青は時計回り
        a = i * 1.1 + t * w
        x, y = cx + rx * math.cos(a), cy + ry * math.sin(a)
        vx, vy = -rx * w * math.sin(a), ry * w * math.cos(a)
        speed = math.hypot(vx, vy)
        return dict(id=i if team == "red" else self.n + i, name=f"{team.upper()} {i}", team=team,
                    x=round(x, 3), y=round(y, 3), quality="ok", age_ms=150, sigma_m=0.04, rate_hz=20.0,
                    vx=round(vx, 3), vy=round(vy, 3), speed_mps=round(math.hypot(round(vx, 3), round(vy, 3)), 3),
                    heading_deg=round(math.degrees(math.atan2(vy, vx)), 1), heading_sigma_deg=5.0,
                    heading_quality="moving" if speed >= 0.3 else "unknown")

    def robots(self, t: float) -> list[dict]:
        """時刻 t（秒）の全ロボットの行（配信 API の robots[] と同じ形）。dropout_s があれば RED 1 が周期的に lost になる"""
        robots = [self._robot(team, i, t) for team in ("red", "blue") for i in range(1, self.n + 1)]
        if self.dropout_s > 0:
            cyc = 3 * self.dropout_s
            into = t % cyc
            if into >= 2 * self.dropout_s:        # lost の間は、最後の位置のまま・age_ms だけ増える
                last = self._robot("red", 1, t - (into - 2 * self.dropout_s))
                robots[0] = dict(last, quality="lost", age_ms=int((into - 2 * self.dropout_s) * 1000), vx=None, vy=None,
                                 speed_mps=None, heading_deg=None, heading_sigma_deg=None, heading_quality="unknown")
        return robots

    def frame(self, t: float) -> dict:
        robots = self.robots(t)
        self.seq += 1
        return dict(schema=1, seq=self.seq, t=t, mode="DUMMY", field=dict(w=self.w, h=self.h),
                    system=dict(anchors_fresh=4, anchors_total=4, reference_online=True, output_lag_s=0.3), robots=robots)
