"""審判システム（CoRE_AutoRefereeSystem）が生きているかを、測位サーバの画面に出すための読み取り。

橋渡し（aref_bridge.py）が `--status-file` で 1 秒ごとに書く JSON を読むだけ。測位サーバは審判システムにつながない（MQTT は橋渡しだけ）。
生きている = 橋渡しが読んでいる `game/playerView`（審判システムが 1 秒に 1 回以上出す）が 5 秒以内に来ている。
橋渡しが止まっている（ファイルが古い・ない）ときは、審判システムのことはわからない（referee = None）。
"""
from __future__ import annotations

import json
import time

STALE_S = 3.0           # 状態ファイルがこれより古ければ、橋渡しが止まっているとみなす（書くのは 1 秒ごと）


def read(path: str | None, now: float | None = None, stale_s: float = STALE_S) -> dict:
    """測位サーバの /api/state の `aref`。
    enabled: 橋渡しの状態ファイルを見ているか（--aref-status）/ bridge: running・stopped / referee: alive・down・unknown（橋渡しが読んでいない）・None（橋渡しが止まっている）"""
    out = dict(enabled=bool(path), bridge="stopped", referee=None, broker=None, broker_connected=None, referee_age_s=None, phase=None, game=None, sending=None)
    if not path:
        return out
    now = time.time() if now is None else now
    try:
        with open(path, encoding="utf-8") as f:
            st = json.load(f)
        if not isinstance(st, dict) or abs(now - float(st["t"])) > stale_s:     # 時計が違う PC でも、極端なずれは「止まっている」に倒す
            return out
    except (OSError, ValueError, KeyError, TypeError):
        return out
    ref = st.get("referee")
    out.update(bridge="running", referee=ref if ref in ("alive", "down", "unknown") else "unknown",
               broker=st.get("broker") if isinstance(st.get("broker"), str) else None,
               broker_connected=st.get("broker_connected") if isinstance(st.get("broker_connected"), bool) else None,
               referee_age_s=st.get("referee_age_s") if isinstance(st.get("referee_age_s"), (int, float)) else None,
               phase=st.get("phase") if isinstance(st.get("phase"), str) else None,
               game=st.get("game") if isinstance(st.get("game"), dict) else None,
               sending=st.get("sending") if isinstance(st.get("sending"), dict) else None)
    return out
