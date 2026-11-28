"""Anchor の自己校正: 測量なしで、受信したデータだけから Anchor の座標と距離のオフセットを求める。

Anchor を置いて電源を入れるだけで済ませるための計算（docs/UPPER_LAYER.md の L3）。ハード・HTTP・時計に依存しない。

考え方
  Anchor 間リンクの補正（solver.link_correction）をかけた TDoA は、設計上の座標 D_ij に依存しない（c·(α·Δt − 返信時間) − d_TWR）。
  それを q_ij と呼ぶと、q_ij ≒ r_j − r_i + (f_j − f_i)。r_k は Tag から Anchor k までの距離、f_k は Anchor ごとの
  「距離のオフセット」（アンテナ遅延の残差。基準点なしで補正に使える）。
  1. 初期の配置: Anchor 間の DS-TWR 距離から、多次元尺度構成（MDS）で相対的な配置を作る（回転・反転はあとで決める）
  2. 精密化: Tag（または基準点）を動かして集めた q_ij から、Anchor 座標・f_k・Tag の各時刻の位置を一緒に最小二乗で解く
     （バンドル調整。Levenberg–Marquardt、外れ値には Huber の重み、Tag の位置は Schur 補完で消去する）
  3. 品質: 残差・Tag が動いた範囲・Anchor 座標の不確かさから、「校正 OK / 弱い / だめ」と理由を出す
  座標の高さ z は動かさない（設定値）。向き・原点は align_to_rough（大まかな座標に合わせる）か canonical_frame（約束の向き）で決める。
"""
from __future__ import annotations

import math

import numpy as np

# ---------------------------------------------------------------------------
# 1. 初期の配置（MDS）


def horizontal_dists(dists: dict, z: dict) -> dict:
    """3 次元の距離 → 水平面の距離。dists: (i, j) -> 距離 [m]（i < j でなくてもよい）、z: id -> 高さ [m]。
    高さの差より短い距離は 0 にする（測定の雑音）"""
    out = {}
    for (i, j), d in dists.items():
        if i in z and j in z and i != j:
            out[(min(i, j), max(i, j))] = math.sqrt(max(float(d) ** 2 - (z[i] - z[j]) ** 2, 0.0))
    return out


def classical_mds(ids: list, D: np.ndarray) -> np.ndarray:
    """距離行列 D（n×n）から、2 次元の座標（n×2）を作る（古典的な MDS）。回転・反転・平行移動は不定"""
    n = len(ids)
    J = np.eye(n) - np.ones((n, n)) / n
    B = -0.5 * J @ (D ** 2) @ J
    w, v = np.linalg.eigh(B)
    order = np.argsort(w)[::-1][:2]
    return v[:, order] * np.sqrt(np.maximum(w[order], 0.0))


def _fill_missing(ids, dh):
    """測っていないペアの距離を、測ったペアをたどった最短の道のりで埋める（初期値だけの目的）。つながっていなければ None"""
    n = len(ids)
    idx = {a: k for k, a in enumerate(ids)}
    D = np.full((n, n), np.inf)
    np.fill_diagonal(D, 0.0)
    for (i, j), d in dh.items():
        if i in idx and j in idx:
            D[idx[i], idx[j]] = D[idx[j], idx[i]] = d
    for k in range(n):
        D = np.minimum(D, D[:, [k]] + D[[k], :])
    return D if np.all(np.isfinite(D)) else None


def refine_stress(X: np.ndarray, ids: list, dh: dict, iters: int = 50) -> np.ndarray:
    """測ったペアの距離との差（ストレス）を、ガウス・ニュートン法で小さくする。X: n×2"""
    idx = {a: k for k, a in enumerate(ids)}
    pairs = [(idx[i], idx[j], d) for (i, j), d in dh.items() if i in idx and j in idx]
    X = X.copy()
    n = len(ids)
    for _ in range(iters):
        J = np.zeros((len(pairs), 2 * n))
        r = np.zeros(len(pairs))
        for k, (a, b, d) in enumerate(pairs):
            v = X[a] - X[b]
            L = max(np.linalg.norm(v), 1e-9)
            J[k, 2 * a:2 * a + 2] = v / L
            J[k, 2 * b:2 * b + 2] = -v / L
            r[k] = d - L
        dx = np.linalg.lstsq(J, r, rcond=1e-9)[0]      # 回転・平行移動の自由度は最小ノルム解で動かさない
        X += dx.reshape(n, 2)
        if np.linalg.norm(dx) < 1e-7:
            break
    return X


def layout_from_distances(dists: dict, z: dict, ids: list | None = None) -> tuple[dict, dict]:
    """Anchor 間の距離（DS-TWR の中央値）から、水平面の相対的な配置を作る。
    返り値: ({id: (x, y)}, info)。距離がつながっていない（3 台未満など）ときは ({}, info)。
    座標の向き・反転・原点は決まっていない（align_to_rough か canonical_frame で決める）"""
    dh = horizontal_dists(dists, z)
    ids = sorted(ids if ids is not None else {a for k in dh for a in k})
    info = dict(n_anchors=len(ids), n_pairs=len(dh), stress_mm=None, ok=False, reason="")
    if len(ids) < 3:
        info["reason"] = "Anchor が 3 台以上必要です"
        return {}, info
    D = _fill_missing(ids, dh)
    if D is None:
        info["reason"] = "Anchor 間の距離がつながっていません（互いに届かない Anchor がある）"
        return {}, info
    X = refine_stress(classical_mds(ids, D), ids, dh)
    idx = {a: k for k, a in enumerate(ids)}
    res = [dh[k] - float(np.linalg.norm(X[idx[k[0]]] - X[idx[k[1]]])) for k in dh if k[0] in idx and k[1] in idx]
    info.update(stress_mm=float(np.sqrt(np.mean(np.square(res))) * 1000), ok=True)
    return {a: (float(X[idx[a], 0]), float(X[idx[a], 1])) for a in ids}, info


# ---------------------------------------------------------------------------
# 向き・原点を決める


def align_rigid(src: np.ndarray, dst: np.ndarray, allow_reflection: bool = True):
    """src（n×2）を dst に合わせる剛体変換（回転・反転・平行移動。拡大縮小はしない）。
    返り値: (M 2×2, t 2, 残差の RMS)。x' = M @ x + t"""
    cs, cd = src.mean(axis=0), dst.mean(axis=0)
    A, B = src - cs, dst - cd
    best = None
    for refl in ((False, True) if allow_reflection else (False,)):
        F = np.diag([1.0, -1.0]) if refl else np.eye(2)
        U, _, Vt = np.linalg.svd((A @ F.T).T @ B)           # Kabsch 法（反転したあとの点を回して合わせる）
        d = np.sign(np.linalg.det(Vt.T @ U.T)) or 1.0
        Rm = Vt.T @ np.diag([1.0, d]) @ U.T
        M = Rm @ F
        rms = float(np.sqrt(np.mean(np.sum((A @ M.T - B) ** 2, axis=1))))
        if best is None or rms < best[2]:
            best = (M, cd - M @ cs, rms)
    return best


def align_to_rough(pos: dict, rough: dict) -> tuple[dict, float]:
    """配置 pos（{id: (x, y)}）を、大まかな座標 rough（設定の座標など）に合わせて回す。
    返り値: (合わせたあとの座標, 合わせたあとの残差 RMS [m])。共通の Anchor が 2 台未満なら合わせずに返す"""
    ids = sorted(set(pos) & set(rough))
    if len(ids) < 3:
        return dict(pos), float("nan")
    src = np.array([pos[i] for i in ids], float)
    dst = np.array([rough[i][:2] for i in ids], float)
    Rm, t, rms = align_rigid(src, dst)
    return {a: tuple(float(v) for v in (Rm @ np.asarray(p, float) + t)) for a, p in pos.items()}, rms


def canonical_frame(pos: dict, margin_m: float = 0.0) -> dict:
    """約束の向きにそろえる: 番号が最も小さい Anchor を原点、2 番目を +x 方向、残りの Anchor の重心が +y 側に来るようにする。
    そのあと、Anchor を囲む四角形の左下が (−margin_m, −margin_m) になるよう平行移動する
    （Anchor はフィールドの四隅の外側 margin_m に置く約束。0 ならそのまま原点）"""
    ids = sorted(pos)
    p0, p1 = np.asarray(pos[ids[0]], float), np.asarray(pos[ids[1]], float)
    ex = (p1 - p0) / max(np.linalg.norm(p1 - p0), 1e-9)
    ey = np.array([-ex[1], ex[0]])
    others = [np.asarray(pos[a], float) - p0 for a in ids[2:]] or [ey]
    if float(np.mean([o @ ey for o in others])) < 0:
        ey = -ey
    out = {a: np.array([(np.asarray(pos[a], float) - p0) @ ex, (np.asarray(pos[a], float) - p0) @ ey]) for a in ids}
    lo = np.min(np.array(list(out.values())), axis=0)
    return {a: (float(p[0] - lo[0] - margin_m), float(p[1] - lo[1] - margin_m)) for a, p in out.items()}


# ---------------------------------------------------------------------------
# 2. 観測を集める（Tag・基準点の 1 時刻分 = 1 エポック）


class EpochCollector:
    """Tag・基準点ごとの TDoA（Anchor 間リンクの補正をかけた q_ij）を、短い時間のまとまり（エポック）にして貯める。
    1 エポックには、同じ Tag が約 20ms 以内に測った TDoA を入れる（Anchor が順に送るので、4 台なら 3 本）。
    その間の Tag の動きは無視する（20ms で 2 m/s でも 4cm）。貯めすぎないよう、同じ Tag は min_gap_s おきに 1 つだけ採る。"""

    def __init__(self, window_s=0.020, min_gap_s=0.25, max_epochs=3000, min_meas=3):
        self.window_s, self.min_gap_s, self.min_meas = window_s, min_gap_s, min_meas
        self.epochs = []                  # dict(node=(type, id), t, z, meas=[(i, j, q)])
        self.max_epochs = max_epochs
        self.cur = {}                     # node -> 作りかけのエポック
        self.last_kept = {}               # node -> 最後に採ったエポックの時刻
        self.seen = 0

    def add(self, node, z, i, j, t, q):
        c = self.cur.get(node)
        if c is not None and t - c["t"] > self.window_s:
            self._close(node)
            c = None
        if c is None:
            c = self.cur[node] = dict(node=node, t=t, z=z, meas=[])
        c["meas"].append((int(i), int(j), float(q)))

    def _close(self, node):
        c = self.cur.pop(node, None)
        if c is None or len({(i, j) for i, j, _ in c["meas"]}) < self.min_meas:
            return
        self.seen += 1
        if c["t"] - self.last_kept.get(node, -1e9) < self.min_gap_s:
            return
        self.last_kept[node] = c["t"]
        self.epochs.append(c)
        if len(self.epochs) > self.max_epochs:       # 古いほうから半分おきに間引く（全体に散らす）
            self.epochs = self.epochs[::2]

    def snapshot(self):
        return list(self.epochs)

    def clear(self):
        self.epochs, self.cur, self.last_kept, self.seen = [], {}, {}, 0


# ---------------------------------------------------------------------------
# 3. バンドル調整


def _tag_init(epochs, X, z_anchor, ids, f=None):
    """エポックごとの Tag の位置の初期値（静止を仮定したガウス・ニュートン法）。合わないエポックは None"""
    idx = {a: k for k, a in enumerate(ids)}
    out = []
    center = X.mean(axis=0)
    for e in epochs:
        p = center.copy()
        ms = [(idx[i], idx[j], q) for i, j, q in e["meas"] if i in idx and j in idx]
        if len(ms) < 3:
            out.append(None)
            continue
        ok = False
        for _ in range(20):
            Hs, rs = [], []
            for a, b, q in ms:
                da, db = np.array([*(p - X[a]), e["z"] - z_anchor[ids[a]]]), np.array([*(p - X[b]), e["z"] - z_anchor[ids[b]]])
                ra, rb = np.linalg.norm(da), np.linalg.norm(db)
                Hs.append(db[:2] / rb - da[:2] / ra)
                rs.append(q - (rb - ra))
            dp = np.linalg.lstsq(np.array(Hs), np.array(rs), rcond=None)[0]
            p = p + dp
            if np.linalg.norm(dp) < 1e-5:
                ok = True
                break
        res = np.array(rs) - np.array(Hs) @ dp
        out.append(p if ok and np.all(np.isfinite(p)) and np.sqrt(np.mean(res ** 2)) < 0.6 else None)
    return out


def bundle_adjust(X0: dict, z_anchor: dict, epochs: list, twr: dict | None = None, f0: dict | None = None,
                  sigma_tdoa=0.08, sigma_twr=0.08, sigma_f=0.10, iters=40, huber_k=2.0, fix_offsets=False, verbose=False) -> dict:
    """Anchor の座標・距離のオフセット・各エポックの Tag の位置を、一緒に最小二乗で解く。
    X0: {id: (x, y)}（初期の配置）。z_anchor: {id: z}。epochs: EpochCollector.epochs（z は Tag の高さ）。
    twr: {(i, j): 水平でない 3 次元の距離 [m]}（任意。Anchor 間の距離の拘束として使う）。
    自由度のうち動かさないもの: 番号が最も小さい Anchor の座標（原点）、2 番目の Anchor の y（向き）、
    最小の番号の Anchor のオフセット（オフセットは差だけが効く）。fix_offsets なら f は f0 のまま（なければ 0）。
    オフセットは、座標と見分けにくい（Anchor が 4 台のとき特に）ので、0 のまわり sigma_f の事前分布をかける（アンテナ遅延の残差は数 cm〜十数 cm のはず）。
    返り値: dict(pos, offsets, rms_tdoa, rms_twr, sigma, n_epochs, n_meas, tags, ok, reason, iters)"""
    ids = sorted(X0)
    n = len(ids)
    idx = {a: k for k, a in enumerate(ids)}
    X = np.array([X0[a] for a in ids], float)
    f = np.array([(f0 or {}).get(a, 0.0) for a in ids], float)
    za = np.array([z_anchor[a] for a in ids], float)
    out = dict(ok=False, reason="", pos={}, offsets={}, rms_tdoa=None, rms_twr=None, sigma={}, n_epochs=0, n_meas=0,
               tags=np.zeros((0, 2)), iters=0)

    P0 = _tag_init(epochs, X, z_anchor, ids)
    keep = [k for k, p in enumerate(P0) if p is not None]
    if len(keep) < 5:
        out["reason"] = f"使えるエポックが {len(keep)} 個しかありません（Tag を動かして集めてください）"
        return out
    ep = [epochs[k] for k in keep]
    Pt = np.array([P0[k] for k in keep], float)
    E = len(ep)
    rows_e, rows_a, rows_b, rows_q = [], [], [], []
    for e_k, e in enumerate(ep):
        for i, j, q in e["meas"]:
            if i in idx and j in idx and i != j:
                rows_e.append(e_k)
                rows_a.append(idx[i])
                rows_b.append(idx[j])
                rows_q.append(q)
    rows_e, rows_a, rows_b, rows_q = map(np.array, (rows_e, rows_a, rows_b, rows_q))
    zt = np.array([e["z"] for e in ep], float)
    N = len(rows_q)
    tw = [(idx[i], idx[j], d) for (i, j), d in (twr or {}).items() if i in idx and j in idx and i < j]

    # 動かさない変数: 最小番号の Anchor の x, y（2）、2 番目の Anchor の y（1）、f の 1 つ目（1）。fix_offsets なら f を全部
    free_x = [c for c in range(2 * n) if c not in (0, 1, 3)]
    free_f = [] if fix_offsets else list(range(1, n))
    m = len(free_x) + len(free_f)
    sel = np.array(free_x + [2 * n + c for c in free_f], int)

    def model(X, f, Pt):
        da = np.concatenate([Pt[rows_e] - X[rows_a], (zt[rows_e] - za[rows_a])[:, None]], axis=1)
        db = np.concatenate([Pt[rows_e] - X[rows_b], (zt[rows_e] - za[rows_b])[:, None]], axis=1)
        ra, rb = np.linalg.norm(da, axis=1), np.linalg.norm(db, axis=1)
        return rb - ra + f[rows_b] - f[rows_a], da, db, ra, rb

    def twr_model(X):
        out_ = []
        for a, b, d in tw:
            out_.append(math.sqrt(float(np.sum((X[a] - X[b]) ** 2)) + (za[a] - za[b]) ** 2))
        return np.array(out_)

    def residuals(X, f, Pt):
        mq, *_ = model(X, f, Pt)
        r1 = rows_q - mq
        r2 = np.array([d for _, _, d in tw]) - twr_model(X) if tw else np.zeros(0)
        return r1, r2

    def cost(r1, r2, w1, w2, f_=None):
        pf = 0.0 if (fix_offsets or f_ is None) else float(np.sum((f_[1:] - f_[0]) ** 2)) / sigma_f ** 2
        return float(np.sum(w1 * r1 ** 2) / sigma_tdoa ** 2 + (np.sum(w2 * r2 ** 2) / sigma_twr ** 2 if len(r2) else 0.0)) + pf

    def huber(r, s):
        a = np.abs(r) / (huber_k * s)
        return np.where(a <= 1, 1.0, 1.0 / np.maximum(a, 1e-9))

    lam = 1e-3
    r1, r2 = residuals(X, f, Pt)
    w1, w2 = huber(r1, sigma_tdoa), huber(r2, sigma_twr)
    c_old = cost(r1, r2, w1, w2, f)
    S_last = None
    for it in range(iters):
        mq, da, db, ra, rb = model(X, f, Pt)
        ua, ub = da[:, :2] / ra[:, None], db[:, :2] / rb[:, None]
        # 行ごとの勾配: Anchor 側（全変数 3n）と Tag 側（2）
        Ga = np.zeros((N, 3 * n))
        r_ = np.arange(N)
        Ga[r_, 2 * rows_a] = ua[:, 0]
        Ga[r_, 2 * rows_a + 1] = ua[:, 1]
        Ga[r_, 2 * rows_b] = -ub[:, 0]
        Ga[r_, 2 * rows_b + 1] = -ub[:, 1]
        Ga[r_, 2 * n + rows_b] = 1.0
        Ga[r_, 2 * n + rows_a] = -1.0
        Gp = ub - ua
        Ga = Ga[:, sel]
        W1 = w1 / sigma_tdoa ** 2
        Haa = Ga.T @ (Ga * W1[:, None])
        ga = Ga.T @ (W1 * r1)
        Hpp = np.zeros((E, 2, 2))
        gp = np.zeros((E, 2))
        Hap = np.zeros((E, m, 2))
        np.add.at(Hpp, rows_e, (W1[:, None, None] * Gp[:, :, None] * Gp[:, None, :]))
        np.add.at(gp, rows_e, (W1 * r1)[:, None] * Gp)
        np.add.at(Hap, rows_e, (W1[:, None, None] * Ga[:, :, None] * Gp[:, None, :]))
        if tw:
            Gt = np.zeros((len(tw), 3 * n))
            for k, (a, b, d) in enumerate(tw):
                v = X[a] - X[b]
                L = max(math.sqrt(float(v @ v) + (za[a] - za[b]) ** 2), 1e-9)
                Gt[k, 2 * a:2 * a + 2] = v / L
                Gt[k, 2 * b:2 * b + 2] = -v / L
            Gt = Gt[:, sel]
            W2 = w2 / sigma_twr ** 2
            Haa += Gt.T @ (Gt * W2[:, None])
            ga += Gt.T @ (W2 * r2)
        if not fix_offsets:
            for c_ in range(len(free_f)):          # f_k（k ≥ 1）の事前分布 N(0, sigma_f²)
                col_ = len(free_x) + c_
                Haa[col_, col_] += 1.0 / sigma_f ** 2
                ga[col_] += -(f[free_f[c_]] - f[0]) / sigma_f ** 2
        Hpp += 1e-9 * np.eye(2)
        Hpp_inv = np.linalg.inv(Hpp)
        # Schur 補完（Tag の位置を消す）
        HapHinv = np.einsum("emk,ekl->eml", Hap, Hpp_inv)
        S0 = Haa - np.einsum("emk,enk->mn", HapHinv, Hap)
        rhs0 = ga - np.einsum("emk,ek->m", HapHinv, gp)
        improved = False
        for _try in range(8):
            S = S0 + lam * np.diag(np.maximum(np.diag(S0), 1e-6))
            try:
                da_ = np.linalg.solve(S, rhs0)
            except np.linalg.LinAlgError:
                lam *= 10
                continue
            dp_ = np.einsum("ekl,el->ek", Hpp_inv, gp - np.einsum("emk,m->ek", Hap, da_))
            Xn, fn, Pn = X.copy(), f.copy(), Pt + dp_
            vx = np.zeros(3 * n)
            vx[sel] = da_
            Xn += vx[:2 * n].reshape(n, 2)
            fn += vx[2 * n:]
            r1n, r2n = residuals(Xn, fn, Pn)
            w1n, w2n = huber(r1n, sigma_tdoa), huber(r2n, sigma_twr)
            c_new = cost(r1n, r2n, w1n, w2n, fn)
            if np.all(np.isfinite([c_new])) and c_new <= c_old:
                X, f, Pt, r1, r2, w1, w2 = Xn, fn, Pn, r1n, r2n, w1n, w2n
                step = float(np.linalg.norm(da_))
                c_old = c_new
                lam = max(lam / 3, 1e-9)
                improved = True
                S_last = S0
                break
            lam *= 4
        out["iters"] = it + 1
        if verbose:
            print(f"  it {it}: cost {c_old:.1f}  rms {np.sqrt(np.mean(r1 ** 2)) * 1000:.1f} mm  lam {lam:.1e}")
        if not improved or step < 1e-6:
            break

    # 不確かさ: 残差の大きさで補正した共分散（Tag の位置は消去済み）
    sig = {}
    dof = max(N + len(tw) - (m + 2 * E), 1)
    scale = max(1.0, c_old / dof)
    try:
        cov = np.linalg.inv(S_last if S_last is not None else np.eye(m)) * scale
        full = np.full((3 * n, 3 * n), 0.0)
        full[np.ix_(sel, sel)] = cov
        for a, k in idx.items():
            blk = full[2 * k:2 * k + 2, 2 * k:2 * k + 2]
            sig[a] = float(math.sqrt(max(np.linalg.eigvalsh(blk).max(), 0.0)))
    except np.linalg.LinAlgError:
        sig = {a: float("nan") for a in ids}
    out.update(ok=True, pos={a: (float(X[k, 0]), float(X[k, 1])) for a, k in idx.items()},
               offsets={a: float(f[k] - f[0]) for a, k in idx.items()},
               rms_tdoa=float(np.sqrt(np.mean(r1 ** 2))), rms_twr=float(np.sqrt(np.mean(r2 ** 2))) if len(r2) else None,
               sigma=sig, n_epochs=E, n_meas=N, tags=Pt, n_dropped=len(epochs) - E)
    return out


# ---------------------------------------------------------------------------
# 4. 全体（距離 → 配置 → 精密化 → 品質）


def assess(result: dict, anchors_xy: dict, min_epochs=150, max_rms=0.15, max_sigma=0.12, min_coverage=0.25,
           consistency_m=None, max_consistency=0.10) -> dict:
    """校正の出来を判定する。verdict: "ok"（使える）/ "weak"（動かしたデータが足りない・不確か）/ "poor"（合っていない）。
    reasons に、直すべき点を日本語で入れる。
    max_sigma: Anchor 座標の不確かさ（最悪の向きの標準偏差）。計算上の値で、実際の誤差より大きめに出る（合成データで 2 倍ほど）
    consistency_m: Anchor 間の距離（DS-TWR）だけで作った配置と、TDoA で精密化した配置の食い違い（剛体で合わせたあとの RMS）。
      2 つの独立な情報が合わないとき（机の上の試験では 0.1〜0.4m）は、どちらかに環境の影響が大きく、校正を信用できない"""
    reasons = []
    verdict = "ok"
    if not result.get("ok"):
        return dict(verdict="poor", reasons=[result.get("reason") or "計算できませんでした"], coverage=0.0)
    pts = result["tags"]
    A = np.array([anchors_xy[a] for a in sorted(anchors_xy)], float)
    area_a = float(np.ptp(A[:, 0]) * np.ptp(A[:, 1])) or 1.0
    cov = float(np.ptp(pts[:, 0]) * np.ptp(pts[:, 1]) / area_a) if len(pts) > 1 else 0.0
    if result["n_epochs"] < min_epochs:
        verdict = "weak"
        reasons.append(f"Tag のデータが少ない（{result['n_epochs']} 回 < {min_epochs}）。もう少し動かして集めてください")
    if cov < min_coverage:
        verdict = "weak"
        reasons.append(f"Tag を動かした範囲が Anchor の囲む範囲の {cov * 100:.0f}% しかありません。フィールド全体を歩かせてください")
    smax = max(result["sigma"].values()) if result["sigma"] else float("nan")
    if not smax <= max_sigma:
        verdict = "weak" if verdict == "ok" else verdict
        reasons.append(f"Anchor 座標の不確かさが大きい（最大 {smax * 100:.1f}cm > {max_sigma * 100:.0f}cm）。Tag の動かし方を増やしてください")
    if consistency_m is not None and consistency_m > max_consistency:
        verdict = "poor" if consistency_m > 2 * max_consistency else ("weak" if verdict == "ok" else verdict)
        reasons.append(f"Anchor 間の距離（DS-TWR）と TDoA の結果が食い違っています（{consistency_m * 100:.0f}cm > {max_consistency * 100:.0f}cm）。"
                       "遮りやマルチパスの多い場所、または Tag の動かし方の偏りが疑われます。そのまま使わず、測量値と見比べてください")
    if result["rms_tdoa"] > max_rms:
        verdict = "poor"
        reasons.append(f"TDoA の残差が大きい（RMS {result['rms_tdoa'] * 100:.0f}cm > {max_rms * 100:.0f}cm）。遮りやマルチパス、"
                       "Anchor の座標・時刻同期、Tag の高さの設定を確かめてください")
    if not reasons:
        reasons.append("校正に使えます")
    return dict(verdict=verdict, reasons=reasons, coverage=cov)


def calibrate(twr: dict, epochs: list, z_anchor: dict, rough: dict | None = None, margin_m: float = 0.0,
              sigma_tdoa=0.08, sigma_twr=0.08, sigma_f=0.10, use_twr_in_ba=True, fix_offsets=False, **assess_kw) -> dict:
    """自己校正の全体。
      twr      {(i, j): Anchor 間の距離 [m]（3 次元。DS-TWR の中央値）}
      epochs   EpochCollector.epochs（Tag・基準点を動かして集めた TDoA）
      z_anchor {id: 高さ [m]}
      rough    大まかな座標 {id: (x, y[, z])}（設定の座標など）。あれば、向き・反転・原点をそれに合わせる。
               なければ約束の向き（canonical_frame、Anchor は四隅の外側 margin_m）にする
    返り値: dict(ok, reason, pos（{id: (x, y)}）, offsets, quality, layout_info, bundle, ...)"""
    ids = sorted(z_anchor)
    out = dict(ok=False, reason="", pos={}, offsets={}, quality=None, layout_info=None, stage="")
    lay, info = layout_from_distances(twr, z_anchor, ids)
    out["layout_info"] = info
    if not lay:
        if rough:
            lay = {a: tuple(rough[a][:2]) for a in ids if a in rough}
            out["stage"] = "rough"
        if not lay:
            out["reason"] = info["reason"]
            return out
    else:
        out["stage"] = "mds"
        if rough:
            lay, rms = align_to_rough(lay, rough)
            out["align_rms_m"] = rms
        else:
            lay = canonical_frame(lay, margin_m)
    out["initial"] = dict(lay)
    if len(epochs) == 0:
        out.update(ok=True, pos=lay, offsets={a: 0.0 for a in lay}, stage=out["stage"] + " (TDoA なし)",
                   quality=dict(verdict="weak", reasons=["Tag の TDoA がまだありません。Tag を動かして集めてください"], coverage=0.0))
        return out
    twr_in = twr if use_twr_in_ba else None
    res = bundle_adjust(lay, z_anchor, epochs, twr=twr_in, sigma_tdoa=sigma_tdoa, sigma_twr=sigma_twr, sigma_f=sigma_f,
                       fix_offsets=fix_offsets)
    out["bundle"] = {k: v for k, v in res.items() if k not in ("tags",)}
    if not res["ok"]:
        out.update(ok=True, pos=lay, offsets={a: 0.0 for a in lay}, stage=out["stage"] + " (精密化できず)",
                   quality=dict(verdict="weak", reasons=[res["reason"]], coverage=0.0))
        return out
    out.update(ok=True, pos=res["pos"], offsets=res["offsets"], stage=out["stage"] + " + bundle")
    ids2 = sorted(res["pos"])
    _, _, cons = align_rigid(np.array([lay[a] for a in ids2], float), np.array([res["pos"][a] for a in ids2], float))
    out["consistency_m"] = cons
    out["quality"] = assess(res, res["pos"], consistency_m=cons if out["stage"].startswith("mds") else None, **assess_kw)
    out["quality"].update(rms_tdoa=res["rms_tdoa"], rms_twr=res["rms_twr"], n_epochs=res["n_epochs"], n_meas=res["n_meas"],
                          sigma=res["sigma"])
    return out
