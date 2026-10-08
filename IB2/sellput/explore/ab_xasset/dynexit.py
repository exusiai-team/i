"""动态平仓研究：多日 A / B 流（iwm_mon2、iwm_fri2、spy_fri5、spy_thu6）能否用"持仓中状态"决定提前平仓。
只用已缓存的真实 EOD 盘口，不下载、不合成；全部口径同 closeday.py（开仓 mid 让 slip × 半价差、$0.65 × 2 腿；提前平仓 mid − slip × 半价差
再收一次平仓佣金；持有到期按结算价内在价值、无佣金；ror = 损益 / 开仓最大亏损）。1 天流没有中间收盘，不在范围内。

前提（不重做）：单阈值出场（TP 30/50/80/90%、2× 权利金止损、短腿 Δ ≥ 0.6、离现价 < 0.5σ、"≥3 天且赚 50% 就平"）与固定平仓日
（closeday.py）已被否决：只改善某一个 IS 段，REP 变差。这里问的是：把"当前状态"（衰减、剩余窗口的日历构成、事件、VRP 等）
合起来，能不能得到一个 IS 选参、REP 与跨标的都不变差的动态规则。

【预注册，先于看任何 REP 结果；所有阈值只在 IS = P0 + DEV（开仓日 ≤ 2025-09-24）上选】
数据集  IWM、SPY 的 closeday 面板（本脚本重建为 out/dynexit_panel_<SYM>.pkl，比 closeday 面板多存短腿 Δ / IV / 远期）里
        全部多日格（H' = 2..10 × 各 (星期, Δ, 宽度) 组合）。门槛在开仓时按该笔自己的到期 H' 施加（VIX ≤ 30、周五 VIX/VIX3M < 1、
        (t0, E] 内无 FOMC），不是只取 4 条流。一行 = (一笔, 中间收盘 c = 1..H'−1)，只用 c 日收盘能看到的信息：
          f 衰减 = 1 − mid_c / mid_0；mw = mark / 宽度；dS 短腿 |Δ|；iv 短腿 IV；z = ln(F/Ks) / (IV·√τ)（τ = 剩余交易日 / 252）；
          tau 剩余交易日；nFM nMT nTW nWT nTF = 剩余各"隔夜窗口"个数（按窗口起点的星期：周五→周一、周一→周二、周二→周三、
          周三→周四、周四→周五）；vix、ts = VIX/VIX3M（c 日收盘）；vrp = 短腿 IV − 10 日已实现波动（标的日收盘 log 收益、×√252）；
          ret = F_c / F_0 − 1；ev = (c 日, E] 内有 CPI 或 FOMC；evn = 紧接着的下一个窗口内有 CPI 或 FOMC。
        目标 A（ror 单位，slip 0.5 与 1.0 各一列）= (持有到期损益 − 现在平仓损益) / 开仓最大亏损 = (final − m_c + slip·h_c + fee) / risk；
        A > 0 = 持有更好。同时存现在平仓 / 持有到期的 ror、gain（TP 判定用），所以任何规则可以离线按路径重放。
规则族  每条在第一个触发的 c 平仓；SPY 两条流保留 TP30（各族只在 TP30 之外加规则；先查 TP，再查规则），IWM 流持有到期。
  P1 日历  剩余窗口全部只含周三→周四 / 周四→周五（无参数）→ 在该 c 平仓；变体 P1φ：除非衰减 f ≥ φ（φ ∈ {0.05,…,0.25}，IS 选；
           初稿网格 {0.5..0.9} 在逻辑上退化——SPY 流保留 TP30，到周三还在场的单 f 必然 < 0.3——这一处在看到 IS 扫描全平后改过，未参考 REP）。
           只会影响 spy_fri5（周三收盘）、spy_thu6（周三收盘）；IWM 两条流从不触发。
  P2 事件  下一个窗口含 CPI / FOMC（evn，即"事件前最后一个收盘"）且 |z| < z0 → 平仓；z0 ∈ {0.5,1.0,1.5,2.0,2.5,3.0}。
           （门槛已剔除 H' ≥ 2 的 FOMC 窗口，实际只有 CPI 起作用。）
  P3 线性  ≤ 5 个标准化特征的岭回归（λ = 1）预测 A；特征从 16 个候选（上面的 f … evn 全部）里按"按开仓年份留一年交叉验证 MSE"
           前向选择，相对改善 < 0.5% 即停；预测 A < θ 平仓，θ ∈ {−0.05..+0.05 步长 0.01}。IS 段的预测用按年留一的样本外预测。
  P4 树    深度 2 回归树（min_samples_leaf = 300，同一批候选特征），叶均值 A < 0 平仓；IS 段同样用按年留一的样本外预测。
  P5 VRP   vrp < v0 且 τ ≥ 2 → 平仓；v0 ∈ {−0.06,−0.04,−0.02,0,0.02,0.04}。
选参    每族的参数使"4 条流 IS（slip 0.5）每笔 Δror 均值"的等权平均最大；最大值 ≤ 0 就选"关闭"（Δ = 0）。
        θ、z0、φ、v0 都是一族一个、4 条流共用。slip 1.0 用同一规则，只把成本换成 1.0。
评价    4 条流 × 各族：与现状出场（持有或 TP30）按开仓日配对：Δror 均值、配对 t、P0 / DEV / REP 各段 Δ、提前平仓占比、
        ror 2% 分位与最差一笔；跨标的：IWM/SPY 拟合的规则原样放到 QQQ / SPXW / RUTW 的同一格（panel_<SYM>.pkl，全样本）。
候选   REP Δ > 0，P0 与 DEV 的 Δ 都 ≥ 0（有样本的段），QQQ/SPXW/RUTW 里至少 2 个 Δ ≥ 0（有该格的标的里），2% 分位与最差一笔都不低于现状。
        只在 slip 0.5 判定，slip 1.0 的 Δ 另列。
输出    out/dynexit_dataset.parquet、out/dynexit_policies.csv（参数扫描 + 模型系数 + 单变量相关）、out/dynexit_cells.csv（流 × 族 × slip）。

局限
  · 同一份 3.3 年样本；数据集里同一开仓日的各 (H', 宽度) 行强相关，交叉验证按年份切只有 3 折。
  · 目标 A 是"现在平仓 vs 持有到期"，不是"现在平仓 vs 之后某一天平仓"；规则按实际路径重放，所以口径一致但学到的是前者。
  · 4 条流在 IS 里各只有约 60–160 笔，选参目标等权平均，噪声很大；候选线要求 REP 与跨标的同时为正。
  · 跨标的格：RUTW 只缓存了 7 天内到期，没有 spy_thu6 的格；QQQ / SPXW / RUTW 的 IV、价格尺度与 IWM / SPY 不同，标准化沿用 IS 训练集。
  · 不进账户层档位，只看每笔 ror。
实现补充（运行后加，不改预注册内容）：P3 的前向选择在 IS CV 下一个特征都没入选（相对改善 < 0.5%），所以 P3 退化为常数；
  另加信息性族 P3f（强制取满 5 个特征，其余同 P3）看系数；各族 IS 最优 ≤ 0 时 selected = False，但仍用"实际会触发的参数里 IS 最优"的一档做
  what-if 评价（candidate = 过 bar 且 selected）。P1 / P4 无参数，IS 池化 Δ < 0 同样 selected = False。
结果（2026-10-05）：6 族 × 4 流没有候选，7 族里没有一族 IS 池化 Δ > 0（P1 −0.010、P1φ −0.010、P2 −0.007、P3f −0.003、P4 −0.031、P5 −0.000，P3 不触发）。
  数据集 26107 行 / 6084 笔（IS 17594 行）；A 的 Spearman 相关有 |ρ| 0.3–0.4（mw、f、dS、z、ret），Pearson 全 < 0.15——秩信号只是"价差快归零时平仓成本占比大"，
  均值被少数尾部亏损主导而不可预测。深度 2 树的叶 ts > 1 & VIX ≤ 22.5（A = −0.40）只有 18 个开仓日、几乎全在 2025-04。
扩展一（xc，持有到期不是免费的）：IBKR 到期规则（EXPIRY_BAND 0.25%）下 K_l < S < K_s·1.0025 时到期日 EOD 盘口 mid + slip·hs 买回短腿 + $0.65
  （expiry_rule.min_cost 的 MIN_0.0025；SPXW / RUTW 现金结算为 0，QQQ 实物照算）。block() 同时存 rh（零成本）与 rhx（扣成本），
  数据集多 A05x / A10x / ror_hold05x / ror_hold10x 列；study(True) 用 A05x 拟合与选参，基线（现状出场）与规则的到期分支都扣成本；
  输出加 _xc 后缀（dynexit_policies_xc.csv、dynexit_cells_xc.csv）。结果：每族 IS 池化 Δ 变化 ≤ 0.002，仍无一族 > 0，无候选。
扩展二（账户层，不论逐笔门槛）：P1（尾部动机）+ xc 下 IS 池化 Δ ≥ 0 且真会触发的族。把触发的 Trade 截断到该收盘（pnl 末项 = 平仓 mid − slip·hs
  − 佣金，risk 不变），基线与规则都对仍持有到期的交易套 MIN_0.25%，走 feedback.build + gapfill.portfolio_tail，README 12 + 补缺口 8 个条件，
  档位 A5 / C80 / C / B4 / B4X。输出 out/dynexit_accounts.csv（逐条件）、out/dynexit_accounts_tiers.csv（档位 × 口径中位 ΔCAGR / ΔDD / ΔCalmar、双赢数、$25k slip 0.5 点）。
用法  python dynexit.py [--rebuild] [--build-only] [--no-account]
"""
from __future__ import annotations

import pickle
import sys
import time
from multiprocessing import Pool

import numpy as np
import polars as pl

import common as C
import closeday as CD
from strategy import normal_gap

HMAX = 10
SLIPS = (0.5, 1.0)
STREAMS4 = ("iwm_mon2", "iwm_fri2", "spy_fri5", "spy_thu6")
FIT_SYMS = ("IWM", "SPY")
XA_SYMS = ("QQQ", "SPXW", "RUTW")
UNDER = {"IWM": "IWM", "SPY": "SPY", "QQQ": "QQQ", "SPXW": "^GSPC", "RUTW": "^RUT"}
WIN = {4: "nFM", 0: "nMT", 1: "nTW", 2: "nWT", 3: "nTF"}
FEATS = ["f", "mw", "dS", "iv", "z", "tau", "nFM", "nMT", "nTW", "nWT", "nTF", "vix", "ts", "vrp", "ret", "ev", "evn"]
FI = {k: i for i, k in enumerate(FEATS)}
PHIS = (0.05, 0.10, 0.15, 0.20, 0.25)
Z0S = (0.5, 1.0, 1.5, 2.0, 2.5, 3.0)
THETAS = tuple(round(x, 2) for x in np.arange(-0.05, 0.0501, 0.01))
V0S = (-0.06, -0.04, -0.02, 0.0, 0.02, 0.04)
LAM, KMAX, MIN_LEAF = 1.0, 5, 300
CASH_SETTLED = ("SPXW", "RUTW")
BAND = 0.0025
_B = None


# ---------- 1. 面板（比 closeday 多存 dS / iv / F） ----------
def _init(sym):
    global _B
    import panel as PN
    _B = PN.book(sym, C.UNIVERSE[sym][0])


def _run(args):
    from g01_paths import one
    sym, ts = args
    cb, out = CD.combos(sym), []
    for t in ts:
        wd = t.weekday()
        for w0, dl, w in cb:
            if w0 != wd:
                continue
            for H in range(2, HMAX + 1):
                x = one(_B, t, {"h": H, "max_gap": normal_gap(wd, H), "put": (dl, w)})
                if x is not None:
                    x.update(sym=sym, wd=wd, H=H, delta=dl, width=w)
                    out.append({k: x[k] for k in ("t0", "E", "Ks", "Kl", "S", "final", "fee", "m", "h", "dS", "iv", "F", "dates", "sym", "wd", "H", "delta", "width")})
    return out


def build(sym: str) -> list:
    f = C.OUT / f"dynexit_panel_{sym}.pkl"
    if f.exists() and "--rebuild" not in sys.argv:
        return pickle.loads(f.read_bytes())
    import panel as PN
    from books import safe_workers
    b = PN.book(sym, C.UNIVERSE[sym][0])
    wds = {w for w, _, _ in CD.combos(sym)}
    dates = [t for t in b.dates if t.weekday() in wds and t <= C.END]
    del b
    w = min(6, safe_workers(2.0, cap=6))
    chunks = [(sym, dates[k::w * 4]) for k in range(w * 4)]
    t0, rows = time.time(), []
    with Pool(w, initializer=_init, initargs=(sym,)) as pool:
        for r in pool.imap_unordered(_run, chunks):
            rows += r
    f.write_bytes(pickle.dumps(rows))
    print(f"{sym}: {len(dates)} 个开仓日，{len(rows)} 笔，workers={w}，{time.time() - t0:.0f}s", flush=True)
    return rows


# ---------- 2. 特征 ----------
class Ctx:
    def __init__(self):
        self.vix = {r["date"]: r["close"] for r in C.yf_daily("^VIX").iter_rows(named=True)}
        self.v3 = {r["date"]: r["close"] for r in C.yf_daily("^VIX3M").iter_rows(named=True)}
        ev = pl.read_parquet(C.HERE.parent / "events.parquet")
        self.events = sorted(set(ev.filter(pl.col("kind") == "CPI")["d"].to_list()) | set(C.fomc_days()))
        self.sg, self.fomc = C.sig(), C.fomc_days()
        self._rv: dict = {}

    def rv(self, sym: str) -> dict:
        if sym not in self._rv:
            u = C.yf_daily(UNDER[sym]).sort("date")
            d, cl = u["date"].to_list(), u["close"].to_numpy()
            lr = np.diff(np.log(cl), prepend=np.nan)
            self._rv[sym] = {d[i]: float(np.std(lr[i - 9:i + 1], ddof=1) * np.sqrt(252)) for i in range(10, len(d))}
        return self._rv[sym]


def expiry_cost(p: dict, slip: float) -> float:
    """IBKR 到期规则（EXPIRY_BAND = 0.25%，expiry_rule.min_cost 的 MIN_0.25%）：K_l < S < K_s(1+0.0025) 时到期日 EOD 盘口
    mid + slip·hs 买回短腿 + $0.65（成本 = 100·(价格 − 内在价值) + 0.65）；SPXW / RUTW 现金结算恒为 0；QQQ 实物交割照算。"""
    if p["sym"] in CASH_SETTLED:
        return 0.0
    import expiry_rule as ER
    return float(ER.min_cost(p["sym"], p["E"], p["Ks"], p["Kl"], slip, BAND, "min")[0])


def block(p: dict, cx: Ctx):
    """一笔 → 特征矩阵 X (H-1, len(FEATS)) 与两个 slip 的路径量；开仓即无信用（该 slip 下）记 None。"""
    H, m, h, fee = p["H"], p["m"], p["h"], p["fee"]
    if len(m) != H or H < 2:
        return None
    W = (p["Ks"] - p["Kl"]) * 100
    seq = list(p["dates"]) + [p["E"]]
    rv = cx.rv(p["sym"])
    X = np.full((H - 1, len(FEATS)), np.nan)
    for c in range(1, H):
        tau = H - c
        d = seq[c]
        cnt = {"nFM": 0, "nMT": 0, "nTW": 0, "nWT": 0, "nTF": 0}
        for k in range(c, H):
            cnt[WIN[seq[k].weekday()]] += 1
        iv, F = p["iv"][c], p["F"][c]
        z = np.log(F / p["Ks"]) / (iv * np.sqrt(tau / 252)) if np.isfinite(iv) and iv > 0 and np.isfinite(F) else np.nan
        vix, v3 = cx.vix.get(d, np.nan), cx.v3.get(d, np.nan)
        r10 = rv.get(d, np.nan)
        e_all = any(d < e <= p["E"] for e in cx.events)
        e_nxt = any(d < e <= seq[c + 1] for e in cx.events)
        X[c - 1] = [1 - m[c] / m[0], -m[c] / W, p["dS"][c], iv, z, tau, cnt["nFM"], cnt["nMT"], cnt["nTW"], cnt["nWT"], cnt["nTF"],
                    vix, vix / v3 if v3 == v3 and v3 > 0 else np.nan, iv - r10, F / p["F"][0] - 1 if np.isfinite(F) and np.isfinite(p["F"][0]) else np.nan,
                    float(e_all), float(e_nxt)]
    tb = dict(p=p, X=X, t0=p["t0"], seg=C.seg(p["t0"]), H=H)
    for s in SLIPS:
        cost0 = m[0] + s * h[0]
        if cost0 >= 0:
            tb[s] = None
            continue
        risk = W + cost0
        xc = expiry_cost(p, s)
        tb[s] = dict(rc=(m[1:] - s * h[1:] - cost0 - 2 * fee) / risk, rh=(p["final"] - cost0 - fee) / risk,
                     rhx=(p["final"] - cost0 - fee - xc) / risk, xc=xc, gain=(m[1:] - s * h[1:] - cost0) / -cost0)
    return tb


def blocks(rows: list, cx: Ctx, only=None) -> list:
    out = []
    for p in rows:
        if only is not None and (p["wd"], p["H"], p["delta"], p["width"]) not in only:
            continue
        if not CD.gate(p, p["H"], cx.sg, cx.fomc):
            continue
        tb = block(p, cx)
        if tb is not None:
            out.append(tb)
    return out


# ---------- 3. 数据集 ----------
def dataset(tbs: list) -> pl.DataFrame:
    rec = []
    for i, tb in enumerate(tbs):
        p, H = tb["p"], tb["H"]
        for c in range(1, H):
            r = dict(tid=i, sym=p["sym"], wd=p["wd"], H=H, delta=p["delta"], width=p["width"], t0=p["t0"], E=p["E"], seg=tb["seg"],
                     year=p["t0"].year, c=c, date_c=p["dates"][c])
            r.update({k: float(tb["X"][c - 1, j]) for k, j in FI.items()})
            for s in SLIPS:
                v = tb[s]
                tag = f"{int(s * 10):02d}"
                if v is None:
                    r.update({f"A{tag}": np.nan, f"ror_close{tag}": np.nan, f"ror_hold{tag}": np.nan, f"gain{tag}": np.nan, f"A{tag}x": np.nan, f"ror_hold{tag}x": np.nan})
                else:
                    r.update({f"A{tag}": v["rh"] - v["rc"][c - 1], f"ror_close{tag}": v["rc"][c - 1], f"ror_hold{tag}": v["rh"], f"gain{tag}": v["gain"][c - 1],
                              f"A{tag}x": v["rhx"] - v["rc"][c - 1], f"ror_hold{tag}x": v["rhx"]})
            rec.append(r)
    return pl.DataFrame(rec, infer_schema_length=None)


# ---------- 4. 模型 ----------
def _std(X):
    mu, sd = X.mean(0), X.std(0)
    sd = np.where(sd > 0, sd, 1.0)
    return mu, sd


def ridge(X, y, lam=LAM):
    mu, sd = _std(X)
    Z = (X - mu) / sd
    beta = np.linalg.solve(Z.T @ Z + lam * np.eye(Z.shape[1]), Z.T @ (y - y.mean()))
    return dict(mu=mu, sd=sd, beta=beta, b0=float(y.mean()))


def rpred(mod, X):
    return mod["b0"] + ((X - mod["mu"]) / mod["sd"]) @ mod["beta"]


def cv_mse(X, y, yr, cols):
    sse = 0.0
    for y0 in np.unique(yr):
        tr, te = yr != y0, yr == y0
        mod = ridge(X[tr][:, cols], y[tr])
        sse += float(((rpred(mod, X[te][:, cols]) - y[te]) ** 2).sum())
    return sse / len(y)


def select(X, y, yr, force=False):
    chosen, path = [], []
    best = base = float(((y - y.mean()) ** 2).mean())
    while len(chosen) < KMAX:
        sc = {j: cv_mse(X, y, yr, chosen + [j]) for j in range(X.shape[1]) if j not in chosen}
        j, v = min(sc.items(), key=lambda kv: kv[1])
        if not force and v > best * (1 - 0.005):
            break
        chosen.append(j)
        path.append((FEATS[j], v))
        best = v
    return chosen, path, base


def fit_models(ds: pl.DataFrame, tgt: str = "A05"):
    """IS 数据集（slip 0.5 目标）→ 岭回归（含特征选择）、深度 2 树；同时返回按年留一的样本外预测函数。"""
    from sklearn.tree import DecisionTreeRegressor
    d = ds.filter((pl.col("t0") <= C.CUT) & pl.col(tgt).is_finite()).drop_nulls(FEATS)
    d = d.filter(pl.all_horizontal([pl.col(k).is_finite() for k in FEATS]))
    X, y, yr = d.select(FEATS).to_numpy(), d[tgt].to_numpy(), d["year"].to_numpy()
    cols, path, base = select(X, y, yr)
    colsf, pathf, _ = select(X, y, yr, force=True)
    tree = DecisionTreeRegressor(max_depth=2, min_samples_leaf=MIN_LEAF).fit(X, y)
    oof = {}
    for y0 in np.unique(yr):
        tr = yr != y0
        oof[int(y0)] = dict(
            lin=ridge(X[tr][:, cols], y[tr]) if cols else None,
            linf=ridge(X[tr][:, colsf], y[tr]),
            tree=DecisionTreeRegressor(max_depth=2, min_samples_leaf=MIN_LEAF).fit(X[tr], y[tr]))
    return dict(cols=cols, path=path, colsf=colsf, pathf=pathf, base_mse=base, lin=ridge(X[:, cols], y) if cols else None,
                linf=ridge(X[:, colsf], y), tree=tree, oof=oof, n=len(y), mean_A=float(y.mean()),
                years=[int(v) for v in np.unique(yr)])


def predict(M, tb, kind, honest: bool):
    """tb 的每个 c 的预测 A（含 NaN 特征则 NaN）。honest：IS 开仓日用按年留一模型，REP 用全 IS 模型；跨标的 honest=False（全 IS 模型）。"""
    X = tb["X"]
    cols = M["colsf"] if kind == "linf" else M["cols"]
    ok = np.isfinite(X).all(1) if kind == "tree" else np.isfinite(X[:, cols]).all(1)
    out = np.full(len(X), np.nan)
    if not ok.any() or (kind == "lin" and not cols):
        return out
    yr = tb["t0"].year
    if honest and tb["t0"] <= C.CUT and yr in M["oof"]:
        mod = M["oof"][yr][kind]
    else:
        mod = M[kind]
    out[ok] = mod.predict(X[ok]) if kind == "tree" else rpred(mod, X[ok][:, cols])
    return out


# ---------- 5. 规则 ----------
def _leaf_neg(M):
    return M["tree"]


def make_rules(M):
    """规则名 → (参数列表, 函数(tb, 参数, honest) → 每个 c 是否触发 的布尔数组)。参数 None = 无参数。"""
    def p1(tb, phi, honest):
        X = tb["X"]
        only_bad = (X[:, FI["nWT"]] + X[:, FI["nTF"]]) == X[:, FI["tau"]]
        return only_bad if phi is None else only_bad & (X[:, FI["f"]] < phi)

    def p2(tb, z0, honest):
        X = tb["X"]
        with np.errstate(invalid="ignore"):
            return (X[:, FI["evn"]] > 0) & (np.abs(X[:, FI["z"]]) < z0)

    def p3(tb, th, honest):
        with np.errstate(invalid="ignore"):
            return predict(M, tb, "lin", honest) < th

    def p3f(tb, th, honest):
        with np.errstate(invalid="ignore"):
            return predict(M, tb, "linf", honest) < th

    def p4(tb, _, honest):
        with np.errstate(invalid="ignore"):
            return predict(M, tb, "tree", honest) < 0

    def p5(tb, v0, honest):
        X = tb["X"]
        with np.errstate(invalid="ignore"):
            return (X[:, FI["vrp"]] < v0) & (X[:, FI["tau"]] >= 2)

    return {"P1": ([None], p1), "P1phi": (list(PHIS), p1), "P2": (list(Z0S), p2), "P3": (list(THETAS), p3), "P3f": (list(THETAS), p3f), "P4": ([None], p4), "P5": (list(V0S), p5)}


def simulate(tb, slip, tp, fire=None, xc=False):
    """返回 (ror, 平仓的 c 或 H)。与 closeday.replay 同口径；fire[c-1] 为规则触发。"""
    v = tb[slip]
    if v is None:
        return None
    stop = np.zeros(tb["H"] - 1, bool)
    if tp is not None:
        stop |= v["gain"] >= tp
    if fire is not None:
        stop |= fire
    if stop.any():
        k = int(np.argmax(stop))
        return float(v["rc"][k]), k + 1
    return float(v["rhx" if xc else "rh"]), tb["H"]


def run_cell(tbs, slip, tp, rule=None, param=None, honest=True, xc=False):
    base, pol, early = {}, {}, 0
    for tb in tbs:
        b = simulate(tb, slip, tp, None, xc)
        if b is None:
            continue
        fire = None
        if rule is not None:
            with np.errstate(invalid="ignore"):
                fire = np.asarray(rule(tb, param, honest), bool)
        r = simulate(tb, slip, tp, fire, xc)
        base[tb["t0"]] = b[0]
        pol[tb["t0"]] = r[0]
        # "提前平仓占比" 只数规则带来的改变：规则触发的 c 早于原来的出场
        if r[1] < b[1]:
            early += 1
    return base, pol, early


def summarize(base: dict, pol: dict, early: int) -> dict:
    ts = sorted(base)
    b, q = np.array([base[t] for t in ts]), np.array([pol[t] for t in ts])
    dd = {t: pol[t] - base[t] for t in ts}
    d = q - b
    sm = CD.seg_means(dd)
    return dict(n=len(ts), mean_base=b.mean(), mean_pol=q.mean(), d_mean=d.mean(), d_t=CD.tstat(d), d_P0=sm["P0"], d_DEV=sm["DEV"], d_REP=sm["REP"],
                d_IS=float(np.mean([v for t, v in dd.items() if t <= C.CUT])) if any(t <= C.CUT for t in dd) else np.nan,
                share_early=early / len(ts), q02_base=float(np.quantile(b, 0.02)), q02_pol=float(np.quantile(q, 0.02)),
                worst_base=float(b.min()), worst_pol=float(q.min()))


# ---------- 6. 主流程 ----------
def study(xc: bool):
    """xc = False：原口径（持有到期零成本）；True：持有到期扣 IBKR 到期规则成本（目标 A 与基线都扣）。输出文件加 _xc 后缀。"""
    sfx = "_xc" if xc else ""
    tgt = "A05x" if xc else "A05"
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(250); pl.Config.set_float_precision(4)
    pan = {s: build(s) for s in FIT_SYMS}
    cx = Ctx()
    # 4 条流的格
    cells = {n: (C.S.STREAMS[n].sym, (C.S.STREAMS[n].weekday, C.S.STREAMS[n].h, C.S.STREAMS[n].delta, C.S.STREAMS[n].width), C.S.STREAMS[n].tp) for n in STREAMS4}
    t0 = time.time()
    tbs_all = {s: blocks(pan[s], cx) for s in FIT_SYMS}
    ds = dataset([tb for s in FIT_SYMS for tb in tbs_all[s]])
    ds.write_parquet(C.OUT / "dynexit_dataset.parquet")
    nis = ds.filter(pl.col("t0") <= C.CUT)
    print(f"数据集：{ds.height} 行（{ds.select(pl.struct('sym', 't0', 'wd', 'H', 'delta', 'width').n_unique()).item()} 笔），IS {nis.height} 行，{time.time() - t0:.0f}s", flush=True)
    M = fit_models(ds, tgt)
    from sklearn.tree import export_text
    print(f"P3 特征（前向选择，CV MSE 基线 {M['base_mse']:.5f}）：", [(k, round(v, 5)) for k, v in M["path"]], flush=True)
    print("P3f 强制 5 个特征的 CV 路径：", [(k, round(v, 5)) for k, v in M["pathf"]], flush=True)
    coef = {FEATS[j]: float(x) for j, x in zip(M["cols"], M["lin"]["beta"])} if M["cols"] else {}
    coeff = {FEATS[j]: float(x) for j, x in zip(M["colsf"], M["linf"]["beta"])}
    print("  P3 标准化系数：", {k: round(v, 4) for k, v in coef.items()}, "  P3f：", {k: round(v, 4) for k, v in coeff.items()}, "截距", round(M["linf"]["b0"], 4), flush=True)
    print(export_text(M["tree"], feature_names=FEATS), flush=True)

    # 单变量相关
    d = nis.filter(pl.col(tgt).is_finite())
    uni = []
    for k in FEATS:
        dd = d.filter(pl.col(k).is_finite())
        uni.append(dict(kind="univariate", name=k, spearman=float(dd.select(pl.corr(pl.col(k), pl.col(tgt), method="spearman")).item()),
                        pearson=float(dd.select(pl.corr(pl.col(k), pl.col(tgt))).item()), n=dd.height))

    # 流格的 blocks
    cell_tbs = {}
    for n, (sym, key, tp) in cells.items():
        cell_tbs[n] = blocks(pan[sym], cx, only={key})
    xa_tbs = {}
    for s in XA_SYMS:
        rows = pickle.loads((C.OUT / f"panel_{s}.pkl").read_bytes())
        for n, (_, key, tp) in cells.items():
            xa_tbs[(s, n)] = blocks([p for p in rows if p["t0"] <= C.END], cx, only={key})
    print({n: len(v) for n, v in cell_tbs.items()}, {k: len(v) for k, v in xa_tbs.items()}, flush=True)

    # 对账：基线与 closeday.replay 一致
    for n, (sym, key, tp) in cells.items():
        st = C.S.STREAMS[n]
        ref = {p["t0"]: CD.replay(p, st.h, st.tp, 0.5)[0] for p in pan[sym] if (p["wd"], p["H"], p["delta"], p["width"]) == key and CD.gate(p, p["H"], cx.sg, cx.fomc) and CD.replay(p, st.h, st.tp, 0.5)}
        mine = run_cell(cell_tbs[n], 0.5, tp)[0]
        assert set(ref) == set(mine) and max(abs(ref[t] - mine[t]) for t in ref) < 1e-9, n

    rules = make_rules(M)
    pol_rows = list(uni)
    chosen, info = {}, {}
    # 选参：IS 4 流等权平均 Δ（slip 0.5）；P3 / P4 的 IS 预测是按年留一的样本外预测。
    # selected = IS 最优 > 0；否则该族"关闭"，但仍用"实际会触发的参数里 IS 最优"的一档做 what-if 评价（candidate 要求 selected）
    for fam, (params, fn) in rules.items():
        scan = []
        for prm in params:
            ds_is, fires = [], 0
            for n, (sym, key, tp) in cells.items():
                b, q, _ = run_cell(cell_tbs[n], 0.5, tp, fn, prm, xc=xc)
                ts_is = [t for t in b if t <= C.CUT]
                ds_is.append(float(np.mean([q[t] - b[t] for t in ts_is])))
                fires += sum(1 for t in ts_is if q[t] != b[t])
            scan.append((prm, float(np.mean(ds_is)), ds_is, fires))
            pol_rows.append(dict(kind="scan", family=fam, param="" if prm is None else prm, is_pooled=scan[-1][1], is_changed=fires, **{f"is_{n}": v for n, v in zip(cells, ds_is)}))
        best = max(scan, key=lambda x: x[1])
        selected = best[1] > 0
        live = [x for x in scan if x[3] > 0]
        wi = best if selected or not live else max(live, key=lambda x: x[1])
        chosen[fam] = (wi[0], selected)
        info[fam] = dict(best_is=best[1], wi_is=wi[1], wi_fires=wi[3])
        pol_rows.append(dict(kind="chosen", family=fam, param="" if best[0] is None else best[0], is_pooled=best[1], selected=selected,
                             whatif_param="" if wi[0] is None else wi[0], whatif_is=wi[1]))
        print(f"{fam}: IS 最优 {best[0]}（池化 Δ {best[1]:+.4f}）{'选中' if selected else '关闭'}；what-if {wi[0]}（{wi[1]:+.4f}）；扫描 "
              + " ".join(f"{p}:{v:+.4f}/{k}" for p, v, _, k in scan), flush=True)
    pol_rows.append(dict(kind="model", name="P3_features", detail=str(M["path"]), n=M["n"]))
    for k, v in coef.items():
        pol_rows.append(dict(kind="model", name=f"P3_coef_{k}", beta_std=v, n=M["n"]))
    pol_rows.append(dict(kind="model", name="P3f_features", detail=str(M["pathf"]), n=M["n"]))
    for k, v in coeff.items():
        pol_rows.append(dict(kind="model", name=f"P3f_coef_{k}", beta_std=v, n=M["n"]))
    pol_rows.append(dict(kind="model", name="P3f_intercept", beta_std=M["linf"]["b0"], n=M["n"]))
    pol_rows.append(dict(kind="model", name="P4_tree", detail=export_text(M["tree"], feature_names=FEATS), n=M["n"]))
    pl.DataFrame(pol_rows, infer_schema_length=None).write_csv(C.OUT / f"dynexit_policies{sfx}.csv")

    # 评价
    out = []
    for fam, (prm, selected) in chosen.items():
        fn = rules[fam][1]
        for n, (sym, key, tp) in cells.items():
            for sl in SLIPS:
                b, q, e = run_cell(cell_tbs[n], sl, tp, fn, prm, xc=xc)
                r = dict(stream=n, family=fam, param="" if prm is None else prm, selected=selected, slip=sl, **summarize(b, q, e))
                if sl == 0.5:
                    for s in XA_SYMS:
                        tbs = xa_tbs[(s, n)]
                        bx = None
                        if tbs:
                            bx, qx, ex = run_cell(tbs, 0.5, tp, fn, prm, honest=False, xc=xc)
                        if bx is not None and len(bx) >= 20:
                            x = summarize(bx, qx, ex)
                            r[f"xa_{s}_n"], r[f"xa_{s}_d"], r[f"xa_{s}_early"] = x["n"], x["d_mean"], x["share_early"]
                        else:
                            r[f"xa_{s}_n"], r[f"xa_{s}_d"], r[f"xa_{s}_early"] = len(tbs) if tbs else 0, np.nan, np.nan
                out.append(r)
    df = pl.DataFrame(out, infer_schema_length=None)
    # 候选判定（slip 0.5）：bar = 预注册门槛；candidate = bar 且该族 IS 选中
    def bar(r):
        if r["slip"] != 0.5:
            return False
        segs = [r["d_P0"], r["d_DEV"]]
        xs = [r[f"xa_{s}_d"] for s in XA_SYMS if r[f"xa_{s}_d"] == r[f"xa_{s}_d"]]
        return bool(r["d_REP"] == r["d_REP"] and r["d_REP"] > 1e-12 and all(v >= -1e-12 for v in segs if v == v)
                    and len(xs) >= 2 and sum(v >= -1e-12 for v in xs) >= 2
                    and r["q02_pol"] >= r["q02_base"] - 1e-9 and r["worst_pol"] >= r["worst_base"] - 1e-9)
    df = df.with_columns(pl.Series("bar", [bar(r) for r in df.iter_rows(named=True)]))
    df = df.with_columns(candidate=pl.col("bar") & pl.col("selected"))
    df.write_csv(C.OUT / f"dynexit_cells{sfx}.csv")
    show = df.filter(pl.col("slip") == 0.5).with_columns(xa=pl.mean_horizontal("xa_QQQ_d", "xa_SPXW_d", "xa_RUTW_d"),
                                                          dq02=pl.col("q02_pol") - pl.col("q02_base"), dworst=pl.col("worst_pol") - pl.col("worst_base"))
    print(show.select("stream", "family", "param", "selected", "n", "share_early", "d_IS", "d_P0", "d_DEV", "d_REP", "d_mean", "d_t", "xa_QQQ_d", "xa_SPXW_d", "xa_RUTW_d", "dq02", "dworst", "bar", "candidate"))
    s1 = df.filter(pl.col("slip") == 1.0).select("stream", "family", "d_mean", "d_t", "d_REP")
    print("slip 1.0"); print(s1)
    print("候选：", df.filter(pl.col("candidate")).select("stream", "family", "param").rows())
    print("达到 bar 但族未被 IS 选中：", df.filter(pl.col("bar") & ~pl.col("selected")).select("stream", "family", "param").rows())
    return M, chosen, info, df


# ---------- 7. 账户层：把规则接进档位 harness（feedback.build + gapfill.portfolio_tail，同 expiry_rule.py） ----------
ACCT_TIERS = ("A5", "C80", "C", "B4", "B4X")
_W: dict = {}


def acct_fams(chosen: dict, info: dict) -> dict:
    """账户层测试的族：P1（尾部动机，不论逐笔门槛）+ xc 目标下 IS 池化 Δ ≥ 0 且真会触发的族（参数 = what-if 一档）。"""
    return {f: chosen[f][0] for f in chosen if f == "P1" or (info[f]["wi_is"] >= 0 and info[f]["wi_fires"] > 0)}


def _acct_init(blob):
    d = pickle.loads(blob)
    _W.update(cx=Ctx(), rules=make_rules(d["M"]), fams=d["fams"], cache={})


def _tb(sym, key, t0):
    k = (sym, key, t0)
    if k not in _W["cache"]:
        import transfer as TR
        _W["cache"][k] = block(TR.panel(sym)[key][t0], _W["cx"])
    return _W["cache"][k]


def apply_policy(trs, sym_of, slip, fam, prm):
    """每笔属于 4 条流（含补缺口的 ~rutw 副本）的 Trade：规则先于原出场（TP30 / 到期）触发就截断到该收盘，
    最后一个 pnl = 按 mid − slip·hs 平仓 − p["fee"]（平仓佣金）− 前一日盯市；risk 不变。其余原样。"""
    from dataclasses import replace
    fn = _W["rules"][fam][1]
    out = []
    for tr in trs:
        n = tr.info["stream"]
        base = n.replace("~rutw", "")
        if base not in STREAMS4:
            out.append(tr)
            continue
        st, sym = C.S.STREAMS[base], sym_of[n]
        tb = _tb(sym, (st.weekday, st.h, st.delta, st.width), tr.t0)
        if tb is None or tb[slip] is None:
            out.append(tr)
            continue
        with np.errstate(invalid="ignore"):
            fire = np.asarray(fn(tb, prm, sym in FIT_SYMS), bool)
        if not fire.any():
            out.append(tr)
            continue
        c = int(np.argmax(fire)) + 1
        tp_hit = (tb[slip]["gain"] >= st.tp) if st.tp is not None else np.zeros(tb["H"] - 1, bool)
        k_b = int(np.argmax(tp_hit)) + 1 if tp_hit.any() else tb["H"]
        if c >= k_b:
            out.append(tr)
            continue
        p = tb["p"]
        pnl = np.append(tr.pnl[:c], (p["m"][c] - slip * p["h"][c]) - p["fee"] - p["m"][c - 1])
        out.append(replace(tr, pnl=pnl, dates=list(tr.dates[:c + 1]), exit="policy"))
    return out


def _acct_job(args):
    import expiry_rule as ER
    import feedback as FB
    import gapfill as GF
    import transfer as TR
    tier, kind, (basis, slip, cap) = args
    lib = TR._lib()
    S = lib.S
    tr, sym = FB.build(dict(S.TIERS[tier]), slip, lib.Gates(basis=basis), kind == "gapfill", 99)
    spot = {**lib.SPOT, "RUTW": {r["date"]: float(r["close"]) for r in C.yf_daily("^RUT").iter_rows(named=True)}}
    variants = {"base": tr, **{f: apply_policy(tr, sym, slip, f, prm) for f, prm in _W["fams"].items()}}
    rows = []
    for name, t in variants.items():
        t = ER.adjust(t, sym, slip, "min_0.0025")                  # IBKR 到期规则：仍持有到期的交易（基线与规则都一样）
        eq, done, cut = GF.portfolio_tail(t, lib.CAL, 0.1, cap, spot, sym, S.tail_scen(tier), S.TAIL_CAP.get(tier))
        m = lib.metrics(eq.with_columns(pl.col("equity") / cap))
        rows.append(dict(tier=tier, basis_kind=kind, basis=basis, slip=slip, capital=cap, variant=name, n=len(done), cuts=int(cut),
                         n_policy=sum(1 for x, _ in done if x.exit == "policy"), **m))
    return rows


def account(chosen: dict, info: dict):
    import feedback as FB
    import gapfill as GF
    fams = acct_fams(chosen, info)
    print(f"=== 账户层：族 {fams} ===", flush=True)
    jobs = [(t, k, c) for t in ACCT_TIERS for k in ("readme", "gapfill") for c in (FB.README12 if k == "readme" else GF.CONDS)]
    blob = pickle.dumps(dict(M=pickle.loads((C.OUT / "dynexit_models_xc.pkl").read_bytes())["M"], fams=fams))
    rows = []
    with Pool(6, initializer=_acct_init, initargs=(blob,)) as pool:
        for i, r in enumerate(pool.imap_unordered(_acct_job, jobs), 1):
            rows += r
            if i % 10 == 0:
                print(f"job {i}/{len(jobs)}", flush=True)
    df = pl.DataFrame(rows)
    df.write_csv(C.OUT / "dynexit_accounts.csv")
    key = ["tier", "basis_kind", "basis", "slip", "capital"]
    b = df.filter(pl.col("variant") == "base").select(*key, pl.col("cagr").alias("c0"), pl.col("dd").alias("d0"), pl.col("calmar").alias("k0"))
    x = df.filter(pl.col("variant") != "base").join(b, on=key).with_columns(
        dc=(pl.col("cagr") - pl.col("c0")) * 100, ddd=(pl.col("dd") - pl.col("d0")) * 100, dk=pl.col("calmar") - pl.col("k0"),
        dual=(pl.col("cagr") > pl.col("c0")) & (pl.col("dd") >= pl.col("d0") - 1e-9))
    tiers = x.group_by("tier", "basis_kind", "variant").agg(
        pl.len().alias("n_cond"), pl.col("dc").median().alias("med_dcagr_pp"), pl.col("ddd").median().alias("med_ddd_pp"),
        pl.col("dk").median().alias("med_dcalmar"), pl.col("dual").sum().alias("dual_wins"), pl.col("n_policy").median().alias("med_n_policy"))
    pt = x.filter((pl.col("basis_kind") == "readme") & (pl.col("basis") == "readme") & (pl.col("slip") == 0.5) & (pl.col("capital") == 25_000)).select(
        "tier", "variant", pl.col("c0").alias("cagr_base"), pl.col("cagr").alias("cagr_pol"), pl.col("d0").alias("dd_base"), pl.col("dd").alias("dd_pol"),
        pl.col("n_policy").alias("pt_n_policy"))
    tiers = tiers.join(pt, on=["tier", "variant"], how="left").sort("variant", "basis_kind", "tier")
    tiers.write_csv(C.OUT / "dynexit_accounts_tiers.csv")
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(250); pl.Config.set_float_precision(3)
    print(tiers)



def main():
    pan = {s: build(s) for s in FIT_SYMS}
    if "--build-only" in sys.argv:
        return
    study(False)
    print("================ 持有到期扣 IBKR 到期规则成本（xc） ================", flush=True)
    M, chosen, info, df = study(True)
    pickle.dump(dict(M=M, chosen=chosen, info=info), (C.OUT / "dynexit_models_xc.pkl").open("wb"))
    if "--no-account" not in sys.argv:
        account(chosen, info)


if __name__ == "__main__":
    main()
