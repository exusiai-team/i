"""E17：FWD 并排周报——现行档与登记的候选在 FWD 段同一条起跑线上逐周对比（issue #41 记录 20–21 第九轮，只报不判）。

FWD（windows.FWD_START 起）是 OOS 之后唯一干净的检验段：每次补数据（windows.DATA_END 往后延）重跑本脚本，整表重写。
并排的变体（L 口径、slip 0.5、FWD_START 从本金起步）：
  VS15            现行默认档（exits.hook：多天流 VIX > 30 停损，spy_fri2 收盘 2 倍停损）
  VS15_old        同档、旧出场（全部多天流收盘 2 倍停损）——检验 2026-10-10 的出场改动
  VS1             VS15 的 1 倍比例档
  VS15_no_mon1    VS15 去掉 iwm_mon1_d25_w8（T054）
  VS15_no_fri5    VS15 去掉 spy_fri5_d20_w8（T054）
输出 out/e17_fwd_week[_1m].csv（每周五收盘权益、周收益、累计、回撤）、out/e17_fwd_trades[_1m].csv（FWD 每笔：流、开仓、到期 / 平仓、
张数、盈亏、出场方式）、out/e17_fwd_sum[_1m].csv（每个变体：周数、累计、年化、回撤、与 VS15 的逐周差均值与 t 值）。

事先登记的判定（2026-10-10 写下，FWD 结果出来之前；README 同步）：
  1. 不到 26 周（或 iwm_fri2 不到 20 笔）不下任何结论，只报。
  2. VS15 对 VS15_old：两者只在开仓日之后 VIX 收盘 > 30 时不同。FWD 里没有这样的日子，就不判、维持 VS15；
     有的话，看那几笔的盈亏差，VIX 停损那几笔合计不劣于收盘停损，才把同一改动推到其它档。
  3. 去一条流（T054）：26 周时逐周差（变体 − VS15）均值 > 0 且 t > 2，同时 FWD 回撤不深于 VS15，才进 s26 准入；否则维持 VS15。
  4. monitor（opt/monitor.py）的提醒只并列显示，不参与判定（记录 19：样本内提醒之后反而更好）。
用法（intraday 目录）：THETADATA_TIER=value [E17_CAP=1000000] python -B e17_fwd.py
补数据（每月一次，手动）：按 .agents/notes/implemented/process/2026-10-09-evaluation-spec-is-oos-fwd.md 的顺序下 IWM / SPY 期权 EOD 与
  1 分钟报价、重建缓存，改 windows.DATA_END / LAST_OPEN，再重跑本脚本（$25k 与 $1M 各一次）与 opt/monitor.py。
"""
import os

os.environ["U_EXEC"] = "L"
import e1_account as A  # noqa: E402

import numpy as np  # noqa: E402
import polars as pl  # noqa: E402

import exits  # noqa: E402

LS, U, W, OUT = A.LS, A.U, A.W, A.OUT
CAP = float(os.environ.get("E17_CAP", 25_000))
A.CAP = CAP
DROP = {"VS15_no_mon1": "iwm_mon1_d25_w8", "VS15_no_fri5": "spy_fri5_d20_w8"}
VARS = ("VS15", "VS15_old", "VS1", *DROP)


def spec_of(var, orig, hooked):
    if var == "VS15_old":
        exits.apply(None)
        return orig("VS15")
    tier = "VS1" if var == "VS1" else "VS15"
    w, *rest = hooked(tier)
    if var in DROP:
        w = {**w, DROP[var]: 0.0}
    return (w, *rest)


def run(var, orig, hooked):
    tier = "VS1" if var == "VS1" else "VS15"
    w, scen, caps, gates = spec_of(var, orig, hooked)
    cal = LS["cal_of"](W.FWD_START, W.DATA_END)
    eq, done, sym = U.run(w, scen, caps, 0.5, CAP, gates=gates, cal=cal, size=U.vol_size(tier), cap_scale=U.cap_scale(tier))
    return eq, done


def weekly(eq, var):
    v = eq.select("date", "equity").with_columns(wk=pl.col("date").dt.truncate("1w"))
    wk = v.group_by("wk", maintain_order=True).agg(date=pl.col("date").last(), equity=pl.col("equity").last())
    e = np.concatenate([[1.0], wk["equity"].to_numpy()])
    return wk.with_columns(var=pl.lit(var), ret=pl.Series(e[1:] / e[:-1] - 1),
                           dd=pl.Series(e[1:] / np.maximum.accumulate(e)[1:] - 1)).select("var", "wk", "date", "equity", "ret", "dd")


def main():
    orig = LS["cur_spec"]
    exits.hook(LS)
    hooked = LS["cur_spec"]
    weeks, trades, sums = [], [], []
    for var in VARS:
        eq, done = run(var, orig, hooked)
        weeks.append(weekly(eq, var))
        trades += [dict(var=var, stream=tr.info["stream"], t0=tr.t0, t1=tr.dates[-1], exp=tr.legs[0].exp, units=u, pnl=u * tr.total,
                        risk=u * tr.risk, exit=tr.exit) for tr, u in done]
    wk = pl.concat(weeks)
    base = wk.filter(pl.col("var") == "VS15").select("wk", b=pl.col("ret"))
    for var in VARS:
        g = wk.filter(pl.col("var") == var).join(base, on="wk")
        d = (g["ret"] - g["b"]).to_numpy()
        yrs = max((W.DATA_END - W.FWD_START).days, 1) / 365.25
        tot = float(g["equity"][-1]) if g.height else 1.0
        sums.append(dict(var=var, weeks=g.height, total=tot - 1, cagr=tot ** (1 / yrs) - 1, dd=float(g["dd"].min()) if g.height else 0.0,
                         diff_mean=float(d.mean()) if len(d) else None,
                         diff_t=float(d.mean() / (d.std(ddof=1) / np.sqrt(len(d)))) if len(d) > 2 and d.std(ddof=1) > 0 else None))
    sfx = "_1m" if CAP >= 1e6 else ""
    wk.write_csv(OUT / f"e17_fwd_week{sfx}.csv")
    tr = pl.DataFrame(trades, infer_schema_length=None)
    tr.write_csv(OUT / f"e17_fwd_trades{sfx}.csv")
    sm = pl.DataFrame(sums)
    sm.write_csv(OUT / f"e17_fwd_sum{sfx}.csv")
    pl.Config.set_tbl_rows(80); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    print(f"FWD {W.FWD_START} → {W.DATA_END}，${CAP:,.0f}")
    print(sm.with_columns(pl.col(pl.Float64).round(4)))
    print(wk.pivot(on="var", index="wk", values="ret").with_columns(pl.col(pl.Float64).round(4)))
    print(tr.filter(pl.col("var") == "VS15").with_columns(pl.col(pl.Float64).round(0)))


if __name__ == "__main__":
    main()
