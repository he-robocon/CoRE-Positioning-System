"""受信電波強度のマップ（ダッシュボードのオーバーレイ用）。

Tag が Anchor の電波を受けるたびに、その受信電力 rx_pwr [dBm] を、そのときの Tag の位置のマスに積み上げる。
Anchor ごとにマスの値（指数移動平均）を持つ。ロボットが通った場所だけ色がつき、通るたびに最新の値へ更新される。
「全 Anchor」は、そのマスで測れた Anchor の平均。値は dBm（大きいほど強い。-60 より強い = 良好、-90 より弱い = 危ない）。
測位の計算には使わない（見るだけ）。
"""
from __future__ import annotations

import threading
import warnings

import numpy as np

CELL_M = 0.25          # マスの一辺 [m]
EMA = 0.3              # 新しい値の重み（雑音を均しつつ、場所による違いに追従する）
MAX_CELLS = 400_000    # 大きすぎるフィールドで配列が膨らまないように


class SignalMap:
    def __init__(self, field=(12.0, 8.0), cell: float = CELL_M):
        self.lock = threading.Lock()
        self.cell = cell
        self.set_field(field)

    def set_field(self, field):
        """フィールドの大きさが変わったら作り直す（同じなら何もしない）"""
        w, h = float(field[0]), float(field[1])
        with self.lock:
            if getattr(self, "w", None) == w and getattr(self, "h", None) == h:
                return
            self.w, self.h = w, h
            cell = self.cell
            while int(np.ceil(w / cell)) * int(np.ceil(h / cell)) > MAX_CELLS:
                cell *= 2
            self.cell = cell
            self.nx, self.ny = int(np.ceil(w / cell)), int(np.ceil(h / cell))
            self._grids: dict[int, np.ndarray] = {}      # Anchor ID → [ny, nx] の dBm（まだ測っていないマスは NaN）
            self.samples = 0

    def reset(self):
        with self.lock:
            self._grids = {}
            self.samples = 0

    def add(self, anchor_id: int, x: float, y: float, rx_pwr_dbm: float):
        ix, iy = int(x // self.cell), int(y // self.cell)
        if not (0 <= ix < self.nx and 0 <= iy < self.ny) or not np.isfinite(rx_pwr_dbm):
            return
        with self.lock:
            g = self._grids.get(anchor_id)
            if g is None:
                g = self._grids[anchor_id] = np.full((self.ny, self.nx), np.nan, dtype=np.float32)
            old = g[iy, ix]
            g[iy, ix] = rx_pwr_dbm if np.isnan(old) else (1 - EMA) * old + EMA * rx_pwr_dbm
            self.samples += 1

    def dump(self) -> dict:
        """保存用（Anchor ごとの全部）。測っていないマスは null"""
        with self.lock:
            return dict(version=1, cell=self.cell, field=[self.w, self.h], samples=self.samples,
                        grids={str(i): [[None if np.isnan(v) else round(float(v), 1) for v in row] for row in g] for i, g in self._grids.items()})

    @classmethod
    def from_dump(cls, d: dict) -> "SignalMap":
        m = cls(tuple(d["field"]), cell=float(d["cell"]))
        if (m.nx, m.ny) != (len(next(iter(d["grids"].values()))[0]) if d["grids"] else m.nx, len(next(iter(d["grids"].values()))) if d["grids"] else m.ny):
            raise ValueError("the saved map does not match its own size")
        for i, rows in d["grids"].items():
            m._grids[int(i)] = np.array([[np.nan if v is None else v for v in row] for row in rows], dtype=np.float32)
        m.samples = int(d.get("samples", 0))
        return m

    def weak_cells(self, anchor_id: int | None = None, below_dbm: float = -90.0) -> int:
        """below_dbm より弱いマスの数（測ったマスだけ）"""
        e = self.export(anchor_id)
        return sum(1 for row in e["cells"] for v in row if v is not None and v < below_dbm)

    def export(self, anchor_id: int | None = None) -> dict:
        """画面用。anchor_id なし = 全 Anchor の平均。cells は [ny][nx] の整数 dBm（測っていないマスは null）。y は下から上"""
        with self.lock:
            ids = sorted(self._grids)
            if anchor_id is not None:
                grid = self._grids.get(anchor_id)
            elif ids:
                stack = np.stack([self._grids[i] for i in ids])
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", RuntimeWarning)      # 全 Anchor が未測定のマスは NaN のまま
                    grid = np.nanmean(stack, axis=0)
            else:
                grid = None
            if grid is None:
                cells = [[None] * self.nx for _ in range(self.ny)]
            else:
                cells = [[None if np.isnan(v) else int(round(float(v))) for v in row] for row in grid]
            return dict(cell=self.cell, nx=self.nx, ny=self.ny, field=[self.w, self.h], anchors=ids, anchor=anchor_id,
                        samples=self.samples, cells=cells)
