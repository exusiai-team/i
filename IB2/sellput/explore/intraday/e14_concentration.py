"""E14：VS15 的集中度——按流拆收益与尾部（issue #41 记录 17 第六轮，只报不判）。

L 口径、VS15 新出场（exits.hook）、$1M（免整数张颗粒度）、slip 0.5，全段 S0 → DATA_END 一条曲线。
  收益  每条流已平仓成交的美元盈亏 u × total，按段（IS / OOS / FWD）与年份汇总，占全部的比例；另报每条流的笔数、胜率。
  尾部  IS 内周一 / 周四 / 周五有新开仓的收盘（同 s26.tail_is），同跌 3% / 12% 在场亏损按流拆开：最坏那天各流占多少，
        以及所有日子里各流占在场亏损的平均比例。
  去掉一条流  同一档去掉某条流（比例置 0，其余不变）重跑全段，看 Calmar 与年化，回答"它没了组合还剩什么"。
输出 out/e14_pnl.csv、out/e14_tail.csv、out/e14_drop.csv。
用法（intraday 目录）：THETADATA_TIER=value python -B e14_concentration.py
"""
from __future__ import annotations

import os

os.environ["U_EXEC"] = "L"
import e1_account as A  # noqa: E402

import numpy as np  # noqa: E402
import polars as pl  # noqa: E402

import exits  # noqa: E402
import isim as I  # noqa: E402

W, LS, U = I.C.W, A.LS, A.U
CAP = 1_000_000.0
A.CAP = CAP
TIER = "VS15"


def seg_of(t):
    return "IS" if t <= W.IS_END else "OOS" if t <= W.OOS[1] else "FWD"


def run(w_override=None, win=(W.S0, W.DATA_END)):
    w, scen, caps, gates = LS["cur_spec"](TIER)
    if w_override is not None:
        w = w_override(dict(w))
    cal = LS["cal_of"](*win)
    eq, done, sym = U.run(w, scen, caps, 0.5, CAP, gates=gates, cal=cal, size=U.vol_size(TIER), cap_scale=U.cap_scale(TIER))
    return eq, done, sym, cal


def main():
    exits.hook(LS)
    eq, done, sym, cal = run()
    rows = [dict(stream=tr.info["stream"].replace("~rutw", ""), t0=tr.t0, seg=seg_of(tr.t0), yr=tr.t0.year, pnl=u * tr.total,
                 risk=u * tr.risk, win=tr.total > 0) for tr, u in done]
    p = pl.DataFrame(rows)
    by = p.group_by("stream", "seg").agg(n=pl.len(), pnl=pl.col("pnl").sum(), win=pl.col("win").mean())
    tot = p.group_by("seg").agg(tot=pl.col("pnl").sum())
    by = by.join(tot, on="seg").with_columns(share=pl.col("pnl") / pl.col("tot")).sort("seg", "pnl", descending=[False, True])
    yr = p.group_by("stream", "yr").agg(pnl=pl.col("pnl").sum()).pivot(on="yr", index="stream", values="pnl", sort_columns=True)
    by.write_csv(I.OUT / "e14_pnl.csv")
    yr.write_csv(I.OUT / "e14_pnl_yr.csv")

    # 尾部按流拆（IS 内）
    import tail
    (eq_is, done_is, sym_is, cal_is) = run(win=(W.S0, W.IS_END))
    v = eq_is["equity"].to_numpy() * CAP
    prev = dict(zip(cal_is, np.concatenate([[CAP], v[:-1]])))
    spot = U.spot()
    byd = {}
    for tr, u in done_is:
        byd.setdefault(tr.t0, []).append((tr, u))
    live, trows = [], []
    for t in cal_is:
        live = [(tr, u) for tr, u in live if tr.dates[-1] > t]
        if t not in byd:
            continue
        live += byd[t]
        if t.weekday() not in (0, 3, 4):
            continue
        for d in (0.03, 0.12):
            x = {s: spot[s][t] * (1 - d) for s in ("IWM", "SPY", "RUTW")}
            per = {}
            for tr, u in live:
                n = tr.info["stream"].replace("~rutw", "")
                per[n] = per.get(n, 0.0) + u * tail.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym_is[tr.info["stream"]]])
            total = sum(per.values())
            for n, val in per.items():
                trows.append(dict(date=t, drop=d, stream=n, v=val / prev[t], book=total / prev[t]))
    tdf = pl.DataFrame(trows)
    worst = tdf.group_by("drop", "date").agg(book=pl.col("book").first()).sort("book").group_by("drop").first()
    w_days = tdf.join(worst.select("drop", "date"), on=["drop", "date"]).select("drop", "date", "stream", "v", "book")
    avg = (tdf.filter(pl.col("book") < 0).with_columns(sh=pl.col("v") / pl.col("book"))
           .group_by("drop", "stream").agg(avg_share=pl.col("sh").mean(), days=pl.len()))
    tail_out = w_days.join(avg, on=["drop", "stream"], how="full", coalesce=True).sort("drop", "v")
    tail_out.write_csv(I.OUT / "e14_tail.csv")

    # 去掉一条流
    drows = []
    base_c, base_d = A.stats(eq)
    drows.append(dict(drop="none", cagr=base_c, dd=base_d, calmar=base_c / -base_d))
    for n in [k for k, r in LS["cur_spec"](TIER)[0].items() if r > 0]:
        e2, *_ = run(lambda w, n=n: {**w, n: 0.0})
        c, dd = A.stats(e2)
        drows.append(dict(drop=n, cagr=c, dd=dd, calmar=c / -dd))
        print(n, round(c, 4), round(dd, 4), flush=True)
    ddf = pl.DataFrame(drows)
    ddf.write_csv(I.OUT / "e14_drop.csv")
    pl.Config.set_tbl_rows(80); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    print(by.with_columns(pl.col(pl.Float64).round(3)))
    print(yr.with_columns(pl.col(pl.Float64).round(0)))
    print(tail_out.with_columns(pl.col(pl.Float64).round(4)))
    print(ddf.with_columns(pl.col(pl.Float64).round(4)))


if __name__ == "__main__":
    main()
