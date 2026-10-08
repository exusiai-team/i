"""按唯一口径 U 重跑 README 二.3 / 二.5 的全部数字（unified.py 的 run；只读本地缓存）。

输出（out/u_readme_*.csv）
  cond      档位 × 6 个条件的 metrics（含 B4LG、计划 C）
  year      $25k、slip 0.5 的分年收益、月胜率、最差月
  pairs     档位对比：6 个条件里"年化更高且回撤不深"的个数、年化 / 回撤差的中位
  boot      按周重抽（realperf.boot，5000 次）：全段年化 5% / 50% / 95%、回撤中位 / 5% 分位、52 周回撤 ≤ −20% / −30% 的概率
  tail      账本尾部：6 个条件里周五组 / 周一组在场仓位的到期内在价值 / 权益的最坏值（IWM、SPY 同跌；RUTW 补位与 IWM 同跌）
  rules     开仓规则消融（去期限结构门槛、去 FOMC、两者都去）与周五门槛平移（0.95 / 1.02 / 1.035）
  start     B4G / C80G / B4XG 从 2023-06 → 2025-09 每个月初起步的年化与回撤；$10k 起步
  xfer      C80G 与 B2（不设尾部预算）整体换标的（SPY / QQQ / SPXW / RUTW，$1M，0.20Δ），U 的日历与到期成本
"""
from __future__ import annotations

import sys
from datetime import date
from multiprocessing import Pool

import numpy as np
import polars as pl

import common as C
import r3_gapaware as R3
import transfer as TR
import unified as U

sys.path.insert(0, str(C.OPT / "r1_robust"))

TIERS = ("C80G", "B4G", "B4XG", "B4LG", "B4X", "B4", "B4L", "B3", "B2", "B", "C", "C80", "A5", "A", "A4", "PlanC", "PlanC_wkd")
MAIN = (0.5, 25_000)
PAIRS = [("B4XG", "B4"), ("B4XG", "B4X"), ("B4G", "B4"), ("B4G", "C"), ("B4G", "C80"), ("C80G", "A5"), ("C80G", "C80"),
         ("B4LG", "B4G"), ("B4", "B3"), ("B3", "B2"), ("B2", "B"), ("B4X", "B4"), ("B4L", "B4"), ("A5", "A"), ("C80", "A5"),
         ("PlanC", "PlanC_wkd")]
SAME = (0.02, 0.03, 0.047, 0.06, 0.08, 0.12)


def spec(t: str):
    """(权重, 情景, 上限, gates 覆盖)。"""
    S = TR._lib().S
    g = lambda T, m: {n: rf * (m if n in R3.MON_TUE else 1.0) for n, rf in S.TIERS[T].items()}  # noqa: E731
    if t == "B4LG":
        return g("B4L", 0.25), S.tail_scen("B4L"), S.TAIL_CAP["B4L"], None
    if t == "PlanC":       # 二.3：周五→周一 + 周一→周二，0.20Δ、宽 8%、单笔 0.7 × 权益，只要求 VIX ≤ 30
        return {"iwm_fri1": 0.7, "iwm_mon1": 0.7}, (), None, {"ts_max": None}
    if t == "PlanC_wkd":
        return {"iwm_fri1": 0.7}, (), None, {"ts_max": None}
    return dict(S.TIERS[t]), S.tail_scen(t), S.TAIL_CAP.get(t), None


def run(t, slip=0.5, cap=25_000, **kw):
    w, scen, caps, gates = spec(t)
    if "gates" in kw:
        gates = {**(gates or {}), **kw.pop("gates")}
    return U.run(w, scen, caps, slip, cap, gates=gates, **kw)


# ---------------------------------------------------------------- 1. 条件 × 档位
def cond_job(a):
    t, (slip, cap) = a
    eq, done, sym = run(t, slip, cap)
    lib = TR._lib()
    v = eq["equity"].to_numpy()
    r = v[1:] / v[:-1] - 1
    tot = [u * x.total / cap for x, u in done]
    return dict(tier=t, slip=slip, capital=cap, n=len(done), win=float(np.mean([x.total > 0 for x, _ in done])),
                n_rutw=sum(1 for x, _ in done if sym[x.info["stream"]] == "RUTW"), worst_day=float(r.min()),
                worst_day_date=str(eq["date"][int(r.argmin()) + 1]), **lib.metrics(eq))


def year_stats(t):
    eq, _, _ = run(t)
    e = eq.with_columns(y=pl.col("date").dt.year(), m=pl.col("date").dt.strftime("%Y-%m"))
    v = np.concatenate([[1.0], e["equity"].to_numpy()])
    e = e.with_columns(prev=pl.Series(v[:-1]))
    yr = e.group_by("y").agg(pl.col("prev").first(), pl.col("equity").last()).sort("y")
    mo = e.group_by("m").agg(pl.col("prev").first(), pl.col("equity").last()).with_columns(r=pl.col("equity") / pl.col("prev") - 1)
    out = dict(tier=t, month_win=float((mo["r"] > 0).mean()), worst_month=float(mo["r"].min()),
               worst_month_at=mo.sort("r")["m"][0])
    for y, a, b in yr.iter_rows():
        out[f"y{y}"] = b / a - 1
    return out


# ---------------------------------------------------------------- 2. 账本尾部（含 RUTW）
def book_worst(done, cal, spot, sym, scen, eq_prev, wd):
    import tail
    by = {}
    for tr, u in done:
        by.setdefault(tr.t0, []).append((tr, u))
    live, worst = [], [0.0] * len(scen)
    for t in cal:
        live = [(tr, u) for tr, u in live if tr.dates[-1] > t]
        if t in by:
            live += by[t]
            if t.weekday() != wd:
                continue
            sh = [{"IWM": spot["IWM"][t] * (1 - di), "SPY": spot["SPY"][t] * (1 - ds), "RUTW": spot["RUTW"][t] * (1 - di)}
                  for di, ds in scen]
            for j, x in enumerate(sh):
                v = sum(u * tail.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym[tr.info["stream"]]]) for tr, u in live)
                worst[j] = min(worst[j], v / eq_prev[t])
    return worst


def tail_job(a):
    t, (slip, cap) = a
    lib = TR._lib()
    eq, done, sym = run(t, slip, cap)
    v = eq["equity"].to_numpy() * cap
    prev = dict(zip(lib.CAL, np.concatenate([[cap], v[:-1]])))
    scen = [(x, x) for x in SAME]
    return [dict(tier=t, slip=slip, capital=cap, wd=wd, drop=SAME[j], v=x)
            for wd in (0, 4) for j, x in enumerate(book_worst(done, lib.CAL, U.spot(), sym, scen, prev, wd))]


# ---------------------------------------------------------------- 3. 规则消融与门槛平移
RULES = {"base": {}, "no_ts": {"ts_max": None}, "no_fomc": {"fomc": False}, "no_both": {"ts_max": None, "fomc": False},
         "ts0.95": {"ts_max": 0.95}, "ts1.02": {"ts_max": 1.02}, "ts1.035": {"ts_max": 1.035}}


def rule_job(a):
    t, rk, (slip, cap) = a
    eq, done, _ = run(t, slip, cap, gates=RULES[rk])
    return dict(tier=t, rule=rk, slip=slip, capital=cap, n=len(done), **TR._lib().metrics(eq))


# ---------------------------------------------------------------- 4. 起步月份、$10k
def cagr_dd(eq):
    v = np.concatenate([[1.0], eq["equity"].to_numpy()])
    yrs = (eq["date"][-1] - eq["date"][0]).days / 365.25
    return v[-1] ** (1 / yrs) - 1, float((v / np.maximum.accumulate(v) - 1).min())


def start_job(a):
    t, ym = a
    lib = TR._lib()
    if ym == "10k":
        eq, _, _ = run(t, 0.5, 10_000)
        c, d = cagr_dd(eq)
        return dict(tier=t, start="10k", cagr=c, dd=d)
    d0 = date(int(ym[:4]), int(ym[5:]), 1)
    cal = [x for x in lib.CAL if x >= d0]
    eq, _, _ = run(t, 0.5, 25_000, cal=cal)
    c, d = cagr_dd(eq)
    return dict(tier=t, start=ym, cagr=c, dd=d)


# ---------------------------------------------------------------- 5. 换标的
XU = ("IWM", "SPY", "QQQ", "SPXW", "RUTW")


def xfer_job(a):
    import expiry_rule as ER
    t, Usym = a
    lib = TR._lib()
    w, _, _, _ = spec(t)
    defs = {}
    for n in w:
        d = lib.stream_def(n)
        if d["sym"] == "IWM":
            d["sym"] = Usym
        defs[n] = d
    tr, sym = lib.trades(defs, w, 0.5, lib.Gates(basis="patched"))
    if Usym not in ("SPXW", "RUTW"):          # 现金结算的指数期权到期不用处理
        tr = ER.adjust(tr, sym, 0.5, U.EXPIRY)
    else:
        tr = ER.adjust(tr, {k: ("RUTW" if v == Usym else v) for k, v in sym.items()}, 0.5, U.EXPIRY)
    import tail
    eq, done, _ = tail.portfolio_tail(tr, lib.CAL, 0.1, 1_000_000, lib.SPOT, sym, (), None)
    return dict(tier=t, U=Usym, n=len(done), **lib.metrics(eq.with_columns(pl.col("equity") / 1_000_000)))


def main():
    pl.Config.set_tbl_rows(400); pl.Config.set_tbl_width_chars(260)
    with Pool(14) as p:
        cond = pl.DataFrame(p.map(cond_job, [(t, c) for t in TIERS for c in U.CONDS]))
        cond.write_csv(C.OUT / "u_readme_cond.csv")
        yr = pl.DataFrame(p.map(year_stats, TIERS))
        yr.write_csv(C.OUT / "u_readme_year.csv")
        tl = pl.DataFrame([r for x in p.map(tail_job, [(t, c) for t in TIERS if not t.startswith("Plan") for c in U.CONDS])
                           for r in x])
        tl.write_csv(C.OUT / "u_readme_tail.csv")
        rl = pl.DataFrame(p.map(rule_job, [(t, rk, c) for t in ("C80G", "B4G", "B4XG") for rk in RULES for c in U.CONDS]))
        rl.write_csv(C.OUT / "u_readme_rules.csv")
        months = [f"{y}-{m:02d}" for y in (2023, 2024, 2025) for m in range(1, 13) if date(2023, 6, 1) <= date(y, m, 1) <= date(2025, 9, 1)]
        st = pl.DataFrame(p.map(start_job, [(t, ym) for t in ("C80G", "B4G", "B4XG") for ym in months + ["10k"]]))
        st.write_csv(C.OUT / "u_readme_start.csv")
        xf = pl.DataFrame(p.map(xfer_job, [(t, u) for t in ("C80G", "B2") for u in XU]))
        xf.write_csv(C.OUT / "u_readme_xfer.csv")
    # 档位对比
    rows = []
    for a, b in PAIRS:
        j = cond.filter(pl.col("tier") == a).join(cond.filter(pl.col("tier") == b), on=["slip", "capital"], suffix="_b")
        rows.append(dict(a=a, b=b, dual=int(((j["cagr"] > j["cagr_b"]) & (j["dd"] >= j["dd_b"])).sum()),
                         cagr_hi=int((j["cagr"] > j["cagr_b"]).sum()), dd_ok=int((j["dd"] >= j["dd_b"]).sum()),
                         d_cagr=float((j["cagr"] - j["cagr_b"]).median()), d_dd=float((j["dd"] - j["dd_b"]).median())))
    pr = pl.DataFrame(rows)
    pr.write_csv(C.OUT / "u_readme_pairs.csv")
    # 按周重抽（$25k、slip 0.5）
    import realperf as RP
    curves = {(t, True): run(t)[0] for t in TIERS}
    bt = RP.boot(curves)
    bt.write_csv(C.OUT / "u_readme_boot.csv")
    print(cond.filter((pl.col("slip") == 0.5) & (pl.col("capital") == 25_000)).select(
        "tier", "n", "n_rutw", *[pl.col(c).round(4) for c in ("cagr", "dd", "calmar", "sharpe", "P0", "DEV", "REP", "REP_dd", "worst_m", "win")]))
    print(yr.with_columns(pl.col(pl.Float64).round(3)))
    print(pr.with_columns(pl.col(pl.Float64).round(4)))
    print(bt.with_columns(pl.col(pl.Float64).round(3)))
    print(tl.group_by("tier", "wd", "drop").agg(pl.col("v").min().round(3)).pivot(on="drop", index=["tier", "wd"], values="v").sort("tier", "wd"))
    print(rl.group_by("tier", "rule").agg(pl.col("cagr").median().round(3), pl.col("dd").median().round(4), pl.col("REP").median().round(2)).sort("tier", "rule"))
    print(st.group_by("tier").agg(pl.col("cagr").filter(pl.col("start") != "10k").min().round(3).alias("min_cagr"),
                                  pl.col("dd").filter(pl.col("start") != "10k").min().round(4).alias("worst_dd"),
                                  pl.col("cagr").filter(pl.col("start") == "10k").first().round(3).alias("cagr_10k"),
                                  pl.col("dd").filter(pl.col("start") == "10k").first().round(4).alias("dd_10k")))
    print(xf.select("tier", "U", "n", *[pl.col(c).round(3) for c in ("cagr", "dd", "calmar")]))


if __name__ == "__main__":
    main()
