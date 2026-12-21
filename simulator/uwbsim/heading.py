"""向き（進行方向）の推定。UWB が測るのは位置だけなので、最近の動きの方向を向きとする。

注意: これは「動いている方向」であって、機体が向いている方向ではない。全方向に動ける足回り（メカナム・オムニ）は
横にも動くので、向きと動く方向が違うことがある。機体の向きが必要なら、ロボットの IMU の値をもらうか、
1 台に Tag を 2 つ（前後）付けて結ぶ方法があるが、後者は 0.4 m の間隔で位置の誤差が 6 cm あると ±10° 以上ぶれる。

使い方: Tag ごとに 1 つ作り、出力の位置（時刻 t [s]、x、y [m]）が出るたびに update() を呼ぶ。
  heading_deg  向き [度]。x 軸（赤サイドから青サイドの向き）が 0°、反時計回りが正（−180〜180）。分からなければ None
  speed_mps    速さ [m/s]
  vx, vy       速度 [m/s]
  heading_sigma_deg  向きの不確かさ（標準偏差の目安）[度]。分からなければ None
  still        止まっている（位置の雑音で動いて見えているだけ）と判定したら True。そのとき speed_mps・vx・vy は 0 にして出す
  quality      "moving"（動いていて、向きが出ている）/ "held"（止まったので、直前の向きを保っている）/ "unknown"

方法: 直近の window_s 秒の位置に直線（等速）を最小二乗で当てて速度を求める。速さが min_speed_mps 以上なら、その速度の向き。
止まっているかの判定: 速さが still_mps 未満なら止まっているとして、速さ・速度を 0 にする（雑音だけで 0.1〜0.3 m/s の速さが出て、
止まっているロボットが動いているように配信されるのを防ぐ）。動いている状態に戻すのは、速さが min_speed_mps 以上の状態が
unstill_count 回（20Hz で約 0.15 秒）続いたとき（雑音 1 回では戻らない）。
遅いと、位置の雑音（数 cm）で向きがばらばらになるので出さない。止まったら hold_s 秒だけ直前の向きを保つ。
"""
from __future__ import annotations

import collections
import math

import numpy as np


class HeadingEstimator:
    def __init__(self, window_s: float = 1.0, min_speed_mps: float = 0.30, hold_s: float = 2.0,
                 pos_sigma_m: float = 0.06, min_points: int = 3,
                 still_mps: float = 0.20, unstill_count: int = 3):
        self.window_s = window_s
        self.min_speed = min_speed_mps
        self.hold_s = hold_s
        self.pos_sigma = pos_sigma_m          # 位置の雑音の想定（向きの不確かさの計算に使う）
        self.min_points = min_points
        self.pts: collections.deque = collections.deque()    # (t, x, y)
        self.still_mps = still_mps
        self.unstill_count = unstill_count
        self.still = True                     # 始めは止まっているとする（動いたと確かめられるまで速さを出さない）
        self._fast_run = 0                    # min_speed_mps 以上が続いた回数
        self.last_heading: float | None = None
        self.last_heading_t: float | None = None

    def update(self, t: float, x: float, y: float) -> dict:
        self.pts.append((t, x, y))
        while self.pts and self.pts[0][0] < t - self.window_s - 1e-9:
            self.pts.popleft()
        vx = vy = 0.0
        sig_v = None
        if len(self.pts) >= self.min_points:
            a = np.asarray(self.pts, float)
            tt = a[:, 0] - a[:, 0].mean()
            sxx = float(tt @ tt)
            if sxx > 1e-9:
                vx, vy = float(tt @ a[:, 1] / sxx), float(tt @ a[:, 2] / sxx)
                sig_v = self.pos_sigma / math.sqrt(sxx)      # 速度の標準偏差（1 軸）
        speed = math.hypot(vx, vy)
        if self.still:
            self._fast_run = self._fast_run + 1 if speed >= self.min_speed else 0
            if self._fast_run >= self.unstill_count:
                self.still, self._fast_run = False, 0
        elif speed < self.still_mps:
            self.still, self._fast_run = True, 0
        if self.still:
            speed = vx = vy = 0.0
        heading = sigma = None
        quality = "unknown"
        if sig_v is not None and not self.still and speed >= self.min_speed:
            heading = math.degrees(math.atan2(vy, vx))
            # 速度の誤差が向きと直角に sig_v ぶれたときの角度。速さが sig_v に近いと意味がなくなるので上限 180°
            sigma = min(math.degrees(math.atan2(sig_v, speed)), 180.0)
            quality = "moving"
            self.last_heading, self.last_heading_t = heading, t
        elif self.last_heading is not None and t - self.last_heading_t <= self.hold_s:
            heading, quality = self.last_heading, "held"
        return dict(heading_deg=None if heading is None else round(heading, 1), speed_mps=round(speed, 3),
                    vx=round(vx, 3), vy=round(vy, 3), still=self.still,
                    heading_sigma_deg=None if sigma is None else round(sigma, 1), quality=quality)
