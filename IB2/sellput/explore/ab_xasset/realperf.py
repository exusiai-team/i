"""A5 / C80 / B4 的真实表现：不加新数据、不合成期权价，在已有真实盘口上再问四件事。

1. 边际衰减：A5 / C80 / B4 各流的逐笔 ror（slip 0.5、三道门槛、spy 流按止盈 30%）按半年分组，
   本流标的与"其他权益指数"（SPY、QQQ、SPXW、RUTW 去掉本流标的，同日先平均）各算一次；
   时间趋势 = 按开仓日聚合后 ror 对年份的 OLS 斜率与 t；最近 6 个月（2026-04 起）对其余的差与 Welch t。
2. 补缺口口径的按周重抽：$100k、slip 0.5、README 日历；ISO 周为块有放回抽 5000 次（种子 0，各档共用同一组下标）。
   两个视野：全段长度、52 周。报年化分位、回撤分位、52 周内回撤超过 20% / 30% / 40% 的概率、52 周亏钱的概率。
   不做倾斜：样本里只有 1 个周一→周二跌 ≥ 3% 的周，长历史频率另列，不与期权损益合成。
3. 实际路径（两个口径）：最差 21 / 63 个交易日收益、最长水下交易日数、最深回撤之后回到前高用的交易日数、2026-04 以来收益。
4. 多重检验：Deflated Sharpe（Bailey & López de Prado 2014）。原假设下每个候选的真实 Sharpe 都是 0，
   日 Sharpe 估计的方差按偏度 / 峰度修正；报 N = 1e3 / 1e6 个独立候选时的 DSR，以及让 DSR 掉到 0.95 需要的 N。
   日收益按 lib.CAL（B2 流成交日并集，约每周 4 天）取，SR·√T 与是否补零收益日无关。
5. 样本见过多少尾部（只用 ^RUT / ^VIX / ^VIX3M 真实日线，不碰期权损益）：周一→周二（周一 VIX ≤ 30）与
   周五→周一（周五 VIX ≤ 30 且 VIX/VIX3M < 1）跌 ≥ 3% 的次数，长期段 2006-07 → 2023-05 与样本段 2023-06 → 2026-09 各算一次，
   并按长期频率给出样本段"最多见到这么几次"的泊松概率。
输出 out/realperf_decay.csv、out/realperf_boot.csv、out/realperf_path.csv、out/realperf_dsr.csv、out/realperf_tails.csv。
"""
from __future__ import annotations

import sys
from datetime import date
from multiprocessing import Pool

import numpy as np
import polars as pl
from scipy import stats

import common as C
import feedback as F
import gapfill as GF
import transfer as TR

sys.path.insert(0, str(C.OPT / "r1_robust"))

TIERS = ("A5", "C80", "C", "B4", "B4X")
RECENT = date(2026, 4, 1)
EQ_IDX = ("IWM", "SPY", "QQQ", "SPXW", "RUTW")
NB, NY = 5000, 52


# ---------- 1. 边际衰减 ----------
def decay() -> pl.DataFrame:
    S = TR._lib().S
    names = sorted({n for t in ("A5", "C80", "B4") for n in S.TIERS[t]})
    d = pl.read_parquet(C.OUT / "trades.parquet").filter(pl.col("gate_ok") & pl.col("sym").is_in(EQ_IDX))
    rows = []
    for n in names:
        s = S.STREAMS[n]
        col = "ror" if s.tp is None else f"ror_tp{round(s.tp * 100)}"
        cell = d.filter((pl.col("wd") == s.weekday) & (pl.col("H") == s.h)
                        & ((pl.col("delta") - s.delta).abs() < 1e-9) & ((pl.col("width") - s.width).abs() < 1e-9))
        for who, f in (("own", pl.col("sym") == s.sym), ("others", pl.col("sym") != s.sym)):
            x = (cell.filter(f).group_by("t0").agg(pl.col(col).mean().alias("r")).sort("t0")
                 .with_columns(half=pl.col("t0").dt.year().cast(pl.Utf8) + "H" + ((pl.col("t0").dt.month() > 6).cast(pl.Int8) + 1).cast(pl.Utf8)))
            if x.height < 10:
                continue
            yrs = np.array([(t - x["t0"][0]).days / 365.25 for t in x["t0"]])
            r = x["r"].to_numpy()
            lr = stats.linregress(yrs, r)
            rec = x["t0"].to_numpy() >= np.datetime64(RECENT)
            w = stats.ttest_ind(r[rec], r[~rec], equal_var=False) if rec.sum() > 2 else None
            row = dict(stream=n, who=who, sym=s.sym if who == "own" else "others", n=len(r), mean=r.mean(),
                       slope_per_yr=lr.slope, slope_t=lr.slope / lr.stderr,
                       recent_n=int(rec.sum()), recent_mean=r[rec].mean() if rec.any() else np.nan,
                       early_mean=r[~rec].mean(), recent_t=w.statistic if w is not None else np.nan)
            for h, g in x.group_by("half"):
                row[h[0]] = g["r"].mean()
            rows.append(row)
    df = pl.DataFrame(rows)
    halves = sorted(c for c in df.columns if "H" in c and c[:4].isdigit())
    return df.select("stream", "who", "sym", "n", "mean", "slope_per_yr", "slope_t", "early_mean", "recent_n", "recent_mean", "recent_t", *halves)


# ---------- 2/3. 曲线 ----------
def curve(args):
    tier, fill = args
    lib = TR._lib()
    S = lib.S
    tr, sym = F.build(dict(S.TIERS[tier]), 0.5, lib.Gates(basis="readme"), fill, 99)
    spot = {**lib.SPOT, "RUTW": {r["date"]: float(r["close"]) for r in C.yf_daily("^RUT").iter_rows(named=True)}}
    eq, _, _ = GF.portfolio_tail(tr, lib.CAL, 0.1, 100_000, spot, sym, S.tail_scen(tier), S.TAIL_CAP.get(tier))
    eq = eq.with_columns(pl.col("equity") / 100_000)
    return tier, fill, eq, lib.metrics(eq)


def mdd(p):
    return float((p / np.maximum.accumulate(p) - 1).min())


def path_stats(tier, fill, eq, m):
    v = np.concatenate([[1.0], eq["equity"].to_numpy()])
    dates = eq["date"].to_list()
    peak = np.maximum.accumulate(v)
    under = v < peak - 1e-12
    runs, cur = [], 0
    for u in under:
        cur = cur + 1 if u else 0
        runs.append(cur)
    i_dd = int(np.argmin(v / peak))
    i_pk = int(np.argmax(v[:i_dd + 1]))
    rec = np.nonzero(v[i_dd:] >= v[i_pk])[0]
    roll = lambda k: float((v[k:] / v[:-k] - 1).min())
    i0 = next(i for i, t in enumerate(dates) if t >= RECENT)
    return dict(tier=tier, basis="gapfill" if fill else "readme", cagr=m["cagr"], dd=m["dd"], sharpe=m["sharpe"],
                dd_date=dates[i_dd - 1], peak_date=dates[i_pk - 1] if i_pk > 0 else dates[0],
                recover_days=int(rec[0]) if len(rec) else -1, max_underwater_days=int(max(runs)),
                worst_21d=roll(21), worst_63d=roll(63), since_2026_04=float(v[-1] / v[i0] - 1))


def boot(curves) -> pl.DataFrame:
    e = next(iter(curves.values()))
    wks = e["date"].dt.strftime("%G-%V").to_list()
    order = list(dict.fromkeys(wks))
    k = len(order)
    yrs = (e["date"][-1] - e["date"][0]).days / 365.25
    rng = np.random.default_rng(0)
    idx_full = rng.integers(0, k, (NB, k))
    idx_1y = rng.integers(0, k, (NB, NY))
    rows = []
    for (tier, fill), eq in curves.items():
        v = np.concatenate([[1.0], eq["equity"].to_numpy()])
        r = v[1:] / v[:-1] - 1
        blocks = {w: [] for w in order}
        for w, x in zip(wks, r):
            blocks[w].append(x)
        Bk = [np.array(blocks[w]) for w in order]
        for hz, I in (("full", idx_full), ("52w", idx_1y)):
            c, d = np.empty(NB), np.empty(NB)
            for j in range(NB):
                p = np.cumprod(1 + np.concatenate([Bk[i] for i in I[j]]))
                c[j] = p[-1] ** (1 / yrs) - 1 if hz == "full" else p[-1] - 1
                d[j] = min(mdd(np.concatenate([[1.0], p])), 0.0)
            rows.append(dict(tier=tier, basis="gapfill" if fill else "readme", horizon=hz, weeks=k,
                             ret_p5=np.percentile(c, 5), ret_p50=np.median(c), ret_p95=np.percentile(c, 95),
                             p_loss=(c < 0).mean(), dd_p50=np.median(d), dd_p5=np.percentile(d, 5), dd_p1=np.percentile(d, 1),
                             p_dd20=(d <= -0.20).mean(), p_dd30=(d <= -0.30).mean(), p_dd40=(d <= -0.40).mean()))
    return pl.DataFrame(rows)


# ---------- 4. Deflated Sharpe ----------
def dsr(curves) -> pl.DataFrame:
    g = 0.5772156649
    emax = lambda n: (1 - g) * stats.norm.ppf(1 - 1 / n) + g * stats.norm.ppf(1 - 1 / (n * np.e))
    rows = []
    for (tier, fill), eq in curves.items():
        v = np.concatenate([[1.0], eq["equity"].to_numpy()])
        r = v[1:] / v[:-1] - 1
        T, sr = len(r), r.mean() / r.std(ddof=1)
        sk, ku = stats.skew(r), stats.kurtosis(r, fisher=False)
        sd0 = np.sqrt(1 / (T - 1))                                  # 原假设 SR = 0 时的抽样标准差
        den = np.sqrt((1 - sk * sr + (ku - 1) / 4 * sr ** 2) / (T - 1))
        z = lambda n: (sr - sd0 * emax(n)) / den
        # 让 DSR = 0.95 的 N：sd0·emax(N) = sr − 1.645·den
        target = (sr - stats.norm.ppf(0.95) * den) / sd0
        lo, hi = 2.0, 1e300
        for _ in range(400):
            mid = np.sqrt(lo * hi)
            lo, hi = (mid, hi) if emax(mid) < target else (lo, mid)
        rows.append(dict(tier=tier, basis="gapfill" if fill else "readme", T=T, sr_daily=sr, sr_ann=sr * np.sqrt(252),
                         skew=sk, kurt=ku, dsr_n1e3=stats.norm.cdf(z(1e3)), dsr_n1e6=stats.norm.cdf(z(1e6)),
                         log10_n_for_dsr95=np.log10(lo)))
    return pl.DataFrame(rows)


# ---------- 5. 样本见过多少尾部 ----------
def tails() -> pl.DataFrame:
    px = {s: dict(zip(*C.yf_daily(s).sort("date").select("date", "close").to_dict(as_series=False).values()))
          for s in ("^RUT", "^VIX", "^VIX3M")}
    days = sorted(set(px["^RUT"]) & set(px["^VIX"]) & set(px["^VIX3M"]))
    periods = {"long": (date(2006, 7, 1), date(2023, 5, 31)), "sample": (date(2023, 6, 1), date(2026, 9, 30))}
    win = {"mon_tue": (0, 1, lambda d: px["^VIX"][d] <= 30),
           "fri_mon": (4, 0, lambda d: px["^VIX"][d] <= 30 and px["^VIX"][d] / px["^VIX3M"][d] < 1)}
    rows = []
    for w, (wd0, wd1, ok) in win.items():
        rate = None
        for p, (a, b) in periods.items():
            ev = [(d1, px["^RUT"][d1] / px["^RUT"][d0] - 1) for d0, d1 in zip(days, days[1:])
                  if a <= d0 <= b and d0.weekday() == wd0 and d1.weekday() == wd1 and ok(d0)]
            hits = [(d, r) for d, r in ev if r <= -0.03]
            yrs = (min(b, days[-1]) - a).days / 365.25
            row = dict(window=w, period=p, years=yrs, n=len(ev), n_drop3=len(hits), freq=len(hits) / len(ev),
                       per_year=len(hits) / yrs, worst=min(r for _, r in ev),
                       events=";".join(f"{d}:{r:.2%}" for d, r in hits) if p == "sample" else "")
            if p == "long":
                rate = row["freq"]
            else:
                row["expected"] = rate * len(ev)
                row["p_at_most_observed"] = float(stats.poisson.cdf(len(hits), rate * len(ev)))
            rows.append(row)
    return pl.DataFrame(rows, infer_schema_length=None)


def main():
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(260); pl.Config.set_float_precision(4)
    tl = tails()
    tl.write_csv(C.OUT / "realperf_tails.csv")
    print(tl)
    if "--tails" in sys.argv:
        return
    dc = decay()
    dc.write_csv(C.OUT / "realperf_decay.csv")
    print(dc)
    with Pool(6) as pool:
        res = pool.map(curve, [(t, f) for t in TIERS for f in (False, True)])
    curves = {(t, f): eq for t, f, eq, _ in res}
    ps = pl.DataFrame([path_stats(*x) for x in res])
    ps.write_csv(C.OUT / "realperf_path.csv")
    print(ps)
    bt = boot(curves)
    bt.write_csv(C.OUT / "realperf_boot.csv")
    print(bt)
    ds = dsr(curves)
    ds.write_csv(C.OUT / "realperf_dsr.csv")
    print(ds)


if __name__ == "__main__":
    main()
