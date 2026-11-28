"""層の分離の回帰テスト（実機なし、約 1 分）
    python3 simulator/test_layers.py            # 合否
    python3 simulator/test_layers.py --update   # 今の出力を golden/server_sim.json に書き直す（挙動を変えたと確認したときだけ）
    python3 simulator/test_layers.py --make-fixture   # simulator/out/raw.log の先頭 15 秒から入力 golden/input.log.gz を作り直す（--update も続けて行う）

入力は、シミュレータを動かし直さず、保存した 15 秒のログ（golden/input.log.gz）を使う。シミュレータの世界（構造物・雑音）を変えても、
このテストの入力は変わらないので、「測位の計算を変えていないのに結果が変わった」ことだけを検出できる。

  1. golden: simulator/out/raw.log を Server に流した出力・カウンタ・学習値が、保存した値と一致する（層を分けても結果が変わらない）。
     設定を変えた 4 通り（リンク補正・距離オフセット・基準点補正）も含む
  2. L1（観測）: バイト列のアダプタを通らず、無線に依存しない観測（RxEvent）だけを渡しても、同じ結果になる
     （観測のログ形式 JSON Lines に書き出して読み直しても同じ）
  3. L2（測定）: 測定（Measurement）が、観測だけから、Anchor の座標や位置の推定器なしで作れる
"""
import json
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from golden_util import CASES, make_cfg, summarize  # noqa: E402
from uwbsim import protocol as P  # noqa: E402
from uwbsim.server import Server  # noqa: E402

GOLDEN = HERE / "golden" / "server_sim.json"
LOG = HERE / "golden" / "input.log.gz"
SRC = HERE / "out" / "raw.log"
FIXTURE_S = 15.0
bad = 0


def check(cond, msg):
    global bad
    print(("  ok   " if cond else "  FAIL ") + msg)
    bad += not cond


def diff(a, b, path=""):
    """2 つの要約の違いを、最初のいくつか返す"""
    out = []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                out.append(f"{path}/{k}: {'なし' if k not in a else 'あり'} ≠ {'なし' if k not in b else 'あり'}")
            else:
                out += diff(a[k], b[k], f"{path}/{k}")
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for k, (x, y) in enumerate(zip(a, b)):
            out += diff(x, y, f"{path}[{k}]")
    elif a != b:
        out.append(f"{path}: {a} ≠ {b}")
    return out[:5]


def read_fixture():
    import gzip
    import tempfile
    tmp = Path(tempfile.mkdtemp()) / "input.log"
    tmp.write_bytes(gzip.decompress(LOG.read_bytes()))
    return P.read_log(str(tmp))


def make_fixture():
    import gzip
    log = P.read_log(str(SRC))
    t0 = log[0][0]
    keep = [(t, b) for t, b in log if t - t0 <= FIXTURE_S]
    tmp = HERE / "out" / "_fixture.log"
    P.write_log(str(tmp), keep)
    LOG.parent.mkdir(exist_ok=True)
    LOG.write_bytes(gzip.compress(tmp.read_bytes(), 9))
    tmp.unlink()
    print(f"入力を作り直しました: {LOG}（{len(keep)} パケット、{LOG.stat().st_size // 1024} KiB）")


def run_case(base, log, name, feed=None):
    secs, over = CASES[name]
    cfg = make_cfg(base, over)
    srv = Server(cfg)
    t0 = log[0][0]
    for t, b in log:
        if t - t0 > secs:
            break
        (feed or (lambda s, t, b: s.feed(t, b)))(srv, t, b)
    return summarize(srv)


def main():
    if "--make-fixture" in sys.argv:
        make_fixture()
        sys.argv.append("--update")
    update = "--update" in sys.argv
    base = yaml.safe_load(open(HERE / "config" / "server.yaml", encoding="utf-8"))
    log = read_fixture()
    got = {name: run_case(base, log, name) for name in CASES}
    if update:
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(json.dumps(got, indent=1, sort_keys=True), encoding="utf-8")
        print(f"書き直しました: {GOLDEN}")
        return 0
    gold = json.loads(GOLDEN.read_text(encoding="utf-8"))
    print("[golden: 保存した出力と一致する]")
    for name in CASES:
        d = diff(got[name], gold[name])
        n_out = sum(v["n"] for v in got[name]["outputs"].values())
        check(not d, f"{name}（位置 {n_out} 点、カウンタ {len(got[name]['counters'])} 個）" + ("" if not d else ": " + " | ".join(d)))

    try:
        from uwbsim import observation as O
    except ImportError:
        print("\n（observation.py がまだありません。ここまで）")
        return 1 if bad else 0

    print("[L1 観測: バイト列を通らず、無線に依存しない観測だけで同じ結果]")
    import tempfile
    tmp = Path(tempfile.mkdtemp()) / "obs.jsonl"

    def decode_to_events(srv, t, b):
        pass

    events = []
    for t, b in log:
        got_ev = O.decode_report(t, b)
        if got_ev is not None:
            events.append(got_ev)
    check(len(events) == len(log), f"すべての報告が観測になる（{len(events)} 件）")
    ev0 = events[0]
    check(ev0.info.node == (P.NODE_TAG, ev0.info.node[1]) or ev0.info.node[0] in (P.NODE_TAG, P.NODE_REF), "報告の情報（ノード・UDP 番号・記録数）が入る")
    check(all(not hasattr(e, "payload") for e in ev0.events), "観測にバイト列（ペイロード）は残らない")
    secs, over = CASES["default"]
    t0 = log[0][0]

    def feed_events(srv, evs):
        for info, es in evs:
            srv.feed_events(info, es)

    srv = Server(make_cfg(base, over))
    feed_events(srv, [(e.info, e.events) for t, e in zip((t for t, _ in log), events) if t - t0 <= secs])
    check(not diff(summarize(srv), gold["default"]), "観測を直接渡した結果が、バイト列を渡した結果（golden）と一致する")
    # 観測のログ形式
    with open(tmp, "w", encoding="utf-8") as f:
        for e in events:
            f.write(O.report_to_json(e) + "\n")
    back = [O.report_from_json(line) for line in open(tmp, encoding="utf-8")]
    check(back == events, f"JSON Lines に書き出して読み直すと同じ観測（{tmp.stat().st_size // 1024} KiB）")
    srv = Server(make_cfg(base, over))
    feed_events(srv, [(e.info, e.events) for t, e in zip((t for t, _ in log), back) if t - t0 <= secs])
    check(not diff(summarize(srv), gold["default"]), "読み直した観測から流した結果も、golden と一致する")

    print("[L2 測定: 観測だけから、推定器なしで作れる]")
    try:
        from uwbsim import measure as M
    except ImportError:
        print("（measure.py がまだありません）")
        return 1 if bad else 0
    cfg = make_cfg(base, over)
    from uwbsim.calib import AnchorTWR
    twr = AnchorTWR(window_s=cfg["solver"]["link_twr_window_s"])
    mb = M.MeasurementBuilder({a["id"]: a["pos"] for a in cfg["anchors"]}, twr, cfg["solver"])
    ms = []
    for t, e in zip((t for t, _ in log), events):
        if t - t0 > 15.0:
            break
        for ev in e.events:
            if ev.frame is not None:
                twr.add(ev.frame, ev.server_t)
            m = mb.process(ev)
            if m is not None:
                ms.append(m)
    check(len(ms) > 1000 and all(m.i != m.j for m in ms), f"測定が作れる（{len(ms)} 本）")
    check(all(set(("node", "i", "j", "t", "dt_ij", "value", "nlos_db", "server_t")) <= set(m.__dict__) for m in ms[:5]), "測定の項目（ノード・Anchor 対・時刻・値・NLOS の疑い）")
    check(all(abs(m.value) < 30 for m in ms), "値は距離の差 [m]として妥当（絶対値 30m 未満）")
    print("\nALL OK" if not bad else f"\n{bad} FAILED")
    return 1 if bad else 0


sys.exit(main())
