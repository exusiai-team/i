"""U 口径重测 试错表"跨标的验证之后"一行的"GLD / TLT / SLV 与 7 只大型股的一 / 三 / 五到期周期权（没有周末溢价）"。

原结论（analyze.py T1）：同一核心格（0.20Δ / 宽 4%，持有到期，三道门槛，个股剔除持有期含财报的单）在 GLD / TLT / SLV 上周末 t −0.8 到 1.8；
7 只个股周末合计 +0.54%（t 0.4），周一→周三 −3.51%。按日期聚合（同一天各标的先平均）再算 t。
U 的差别：FOMC 已是补全日历（cells.py 用 common.fomc_days）；到期按 IBKR 规则（现价在两行权价之间或离短腿 < 0.25% 时按到期日 EOD 盘口
买回短腿，expiry_rule.min_cost 的 MIN_0.25%），ETF / 个股都是实物交割，这一项只会让持有到期的 ror 变低。slip 0.5 与 1.0 都报。
需要 opt/_enriched/<SYM>_dte14.parquet（到期日盘口）；缺了就用 books.enriched 从 data/theta/raw 离线建。
输出 out/u2_xa_6e.csv。用法：python -B u2_xa_6e.py
"""
from __future__ import annotations

import pickle

import numpy as np
import polars as pl

import common as C
import expiry_rule as ER

SYMS = ("GLD", "TLT", "SLV", "AAPL", "AMZN", "GOOGL", "META", "MSFT", "NVDA", "TSLA", "IWM", "SPY", "QQQ")
STOCKS = ("AAPL", "AMZN", "GOOGL", "META", "MSFT", "NVDA", "TSLA")
SLOTS = {(4, 1): "五→一", (4, 2): "五→二", (0, 1): "一→二", (0, 2): "一→三"}


def ensure_enriched(sym):
    import books
    p = books.ENRICHED / f"{sym}_dte{C.UNIVERSE[sym][0]}.parquet"
    if not p.exists():
        books.enriched(sym, C.UNIVERSE[sym][0])


def rows(sym, slip):
    sg, fomc, earn = C.sig(), C.fomc_days(), C.earnings().get(sym, [])
    out = []
    for p in pickle.loads((C.OUT / f"panel_{sym}.pkl").read_bytes()):
        t0, E = p["t0"], p["E"]
        if t0 > C.END or (p["wd"], p["H"]) not in SLOTS or p["delta"] != 0.20 or p["width"] != 0.04:
            continue
        cost0 = p["m"][0] + slip * p["h"][0]
        if cost0 >= 0:
            continue
        risk = (p["Ks"] - p["Kl"]) * 100 + cost0
        s = sg.get(t0) or {}
        vix, ts = s.get("vix"), s.get("ts")
        ok = (vix is not None and vix <= C.S.VIX_MAX and (p["wd"] != 4 or (ts is not None and ts < C.S.TS_MAX))
              and (p["H"] < 2 or not any(t0 < d <= E for d in fomc)) and not any(t0 <= d <= E for d in earn))
        if not ok:
            continue
        ror = (p["final"] - cost0 - p["fee"]) / risk
        c, _ = ER.min_cost(sym, E, p["Ks"], p["Kl"], slip, 0.0025, "min")
        out.append(dict(sym=sym, t0=t0, wd=p["wd"], H=p["H"], ror=ror, ror_u=ror - c / risk))
    return out


def by_date(d: pl.DataFrame, col):
    g = d.group_by("t0").agg(pl.col(col).mean())[col].to_numpy()
    if len(g) < 3 or g.std(ddof=1) == 0:
        return np.nan, np.nan, len(g)
    return float(g.mean()), float(g.mean() / g.std(ddof=1) * np.sqrt(len(g))), len(g)


def main():
    for s in SYMS:
        ensure_enriched(s)
    res = []
    for slip in (0.5, 1.0):
        T = pl.DataFrame([r for s in SYMS for r in rows(s, slip)])
        groups = {**{s: [s] for s in SYMS}, "7 只个股合计": list(STOCKS), "GLD/TLT/SLV 合计": ["GLD", "TLT", "SLV"]}
        for g, ss in groups.items():
            for (wd, H), nm in SLOTS.items():
                d = T.filter(pl.col("sym").is_in(ss) & (pl.col("wd") == wd) & (pl.col("H") == H))
                if d.height < 10:
                    continue
                m0, t0_, n = by_date(d, "ror")
                m1, t1_, _ = by_date(d, "ror_u")
                res.append(dict(slip=slip, group=g, slot=nm, n_days=n, mean_old=m0, t_old=t0_, mean_u=m1, t_u=t1_))
    df = pl.DataFrame(res)
    df.write_csv(C.OUT / "u2_xa_6e.csv")
    pl.Config.set_tbl_rows(200)
    pl.Config.set_tbl_width_chars(200)
    print(df.with_columns((pl.col("mean_old", "mean_u") * 100).round(2), pl.col("t_old", "t_u").round(2)))


if __name__ == "__main__":
    main()
