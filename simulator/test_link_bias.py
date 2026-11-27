"""Anchor 同士のリンクの偏りの補正（solver.link_correction）のテスト（実機なし、約 1 分）
    python3 simulator/test_link_bias.py          # 合否
    python3 simulator/test_link_bias.py -v       # 値も表示

背景（机の上の試験のログ、2026-11-24）
  TDoA は「Anchor j が Anchor i を受信した時刻 R_j(i)」を使うので、Anchor 間の電波の余分な遅れ
  （マルチパス・遮り）がそのまま TDoA のずれになる。実機では Anchor 間の距離（DS-TWR）が数分のうちに
  10〜27cm 変わり、RPi 1台で「基準点 → Tag」の順に測ると、先に学習した基準点補正が合わなくなって位置がずれた。
  補正: Anchor 間の DS-TWR 距離（直近数秒の中央値）と設計上の距離の差を、そのペアの TDoA から引く。

確かめること（Anchor 4台・Tag 10台・40秒。基準点の報告は最初の 15 秒だけ使う = RPi 1台の試験と同じ）
  1. 20 秒から Anchor 2–3 のリンクに 30cm の余分な遅れを入れる
  2. 補正なしでは、その後の誤差が大きくなる（テスト自体が効き目を見分けられることの確認）
  3. 補正ありでは、その後の誤差が、遅れを入れる前とほぼ同じ
  4. 補正の有無が違う設定で学習した基準点補正の値は読み込まない
"""
import copy
import sys
from pathlib import Path

import numpy as np
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_sim as R  # noqa: E402
from uwbsim import protocol as P  # noqa: E402
from uwbsim.server import Server  # noqa: E402

VERBOSE = "-v" in sys.argv
DURATION_S = 40.0
REF_UNTIL_S = 15.0      # 基準点の報告はここまで（そのあと RPi を Tag に戻した想定）
STEP_AT_S = 20.0
EXTRA_M = 0.30
bad = 0


def check(cond, msg):
    global bad
    print(("  ok   " if cond else "  FAIL ") + msg)
    bad += not cond


def rms(e):
    return float(np.sqrt(np.mean(e ** 2))) if len(e) else float("nan")


def errors(srv, truth, t0, t1):
    per_tag, _, _ = R.evaluate(srv, truth, DURATION_S, skip_s=0.0)
    e = [v["err"][(v["t"] >= t0) & (v["t"] < t1)] for v in per_tag.values() if len(v["err"])]
    return np.concatenate(e) if e else np.array([])


sc = yaml.safe_load(open(HERE / "config" / "scenario.yaml", encoding="utf-8"))
cfg = yaml.safe_load(open(HERE / "config" / "server.yaml", encoding="utf-8"))
sc = copy.deepcopy(sc)
sc["num_anchors"] = 4
sc["duration_s"] = DURATION_S
sc["seed"] = 3
sc["anchor_link_excess"] = [dict(anchors=[2, 3], start_s=STEP_AT_S, extra_m=EXTRA_M)]
cfg["anchors"] = cfg["anchors"][:4]
_sim, log, truth, _ = R.run_scenario(sc, cfg)
# 基準点の報告は最初の REF_UNTIL_S 秒だけ（報告のヘッダ: "UW" ver node_type ...）
log = [(t, b) for t, b in log if b[3] != P.NODE_REF or t < REF_UNTIL_S]

res = {}
for on in (False, True):
    c = copy.deepcopy(cfg)
    c["solver"]["link_correction"] = on
    srv = Server(c)
    for t, b in log:
        srv.feed(t, b)
    before = errors(srv, truth, 5.0, STEP_AT_S)
    after = errors(srv, truth, STEP_AT_S + 6.0, DURATION_S)   # 補正の窓（数秒）が入れ替わってから
    res[on] = (rms(before), rms(after), srv)
    if VERBOSE:
        print(f"link_correction={on}: RMS before {rms(before)*100:.1f}cm, after {rms(after)*100:.1f}cm, "
              f"counters {srv.counters}")

off_b, off_a, _ = res[False]
on_b, on_a, srv_on = res[True]
print(f"[Anchor 2–3 のリンクに {EXTRA_M*100:.0f}cm の遅れ（{STEP_AT_S:.0f} 秒から）]")
check(off_a > off_b + 0.03, f"補正なし: 遅れのあと誤差が大きくなる（RMS {off_b*100:.1f} → {off_a*100:.1f}cm）")
check(on_a < on_b * 1.2 + 0.01, f"補正あり: 遅れのあとも誤差がほぼ同じ（RMS {on_b*100:.1f} → {on_a*100:.1f}cm）")
check(on_a + 0.03 < off_a, f"補正ありのほうが良い（{on_a*100:.1f}cm < {off_a*100:.1f}cm）")
check(srv_on.counters["link_uncorrected"] < 0.01 * srv_on.counters["tdoa"],
      f"補正できなかった TDoA は 1% 未満（{srv_on.counters['link_uncorrected']} / {srv_on.counters['tdoa']}）")

print("[補正の有無が違う設定で学習した基準点補正は読み込まない]")
state = srv_on.bias_state()
check(state.get("link_correction") is True, "保存する値に補正の有無を入れる")
c_off = copy.deepcopy(cfg)
c_off["solver"]["link_correction"] = False
note = Server(c_off).load_bias(state)
check(note is not None and "link" in note, f"補正なしのサーバは読み込まない: {note}")
c_on = copy.deepcopy(cfg)
c_on["solver"]["link_correction"] = True
check(Server(c_on).load_bias(state) is None, "同じ設定なら読み込む")
old = {k: v for k, v in state.items() if k != "link_correction"}   # この変更より前に保存した値
check(Server(c_on).load_bias(old) is not None, "補正の有無が書かれていない（古い）値は、補正ありのサーバでは読み込まない")
check(Server(c_off).load_bias(old) is None, "補正なしのサーバは、古い値を読み込める")

print("\nALL OK" if not bad else f"\n{bad} FAILED")
sys.exit(1 if bad else 0)
