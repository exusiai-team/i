"""用 2020 起的长 EOD（ThetaData Value，data/extra/option_eod/）按唯一口径 U 重跑三个现行档 C80G / B4G / B4XG。

为什么从 2020-12-01 起：Value 的期权 EOD 从 2020-01 起，但 IWM 的周一 / 周三周度到期 2021-10 才挂牌，周二 2024-04；
同一指数 RUTW 的周一到期 2020-11-30、周三 2021-03-10 起每周都有。三档的主力是周五→周一流（iwm_fri1_w4 占 48%–68%），
2020-12 之前 IWM、RUTW 都没有周一到期，这条流用真实盘口建不出来，只剩 SPY 流，所以长窗口从 RUTW 周一挂牌后的第一个月起。
U 的做法不变，只把"挂牌前用 RUTW 同参数真实成交补位"从周二到期推广到周一 / 周三到期（gapfill.LISTED / FILL_SLOTS）；
U 原窗口（2023-06 起）里周一 / 周三早已挂牌，补位只有周二那部分，与 README 逐位相同（本脚本的 U_orig 行核对）。
档位定义（比例、倍数、尾部上限、G 系的 m）一个都不改：它们全是在 2023-06 → 2026-09 上选的，2020-12 → 2023-05 对它们是严格样本外。

日历：长窗口用 NYSE 全部交易日（^GSPC 有收盘的日子）。U 原窗口的日历是 B2 各流成交日的并集，换成全部交易日三档的年化、回撤、
Sharpe 在 4 位小数上不变（2026-10-08 核对），长窗口没有现成的 B2 交易缓存，所以直接用交易日。FOMC 用 strategy.FOMC_PAST 补的 2020–2023 日程。

段：PRE 2020-12-01 → 2023-05-31（新数据，严格样本外）、U 段 2023-06-01 → 2026-09-23（与 README 同一段，但从长窗口的权益接着跑）、
P0 / DEV / REP 同 README。全段 = 2020-12-01 → 2026-09-23。

输出 long/u_long_{cond,seg,year,tail,dd,stream}.csv。用法（ab_xasset 下，先建长面板）：
  THETADATA_TIER=value python -B panel.py IWM SPY RUTW
  THETADATA_TIER=value python -B u_long.py
"""
from __future__ import annotations

import multiprocessing as mp
import sys
from datetime import date

import numpy as np
import polars as pl

import common as C
import gapfill as GF
import transfer as TR
import unified as U

sys.path.insert(0, str(C.OPT / "r1_robust"))

START, PRE_END = date(2020, 12, 1), date(2023, 5, 31)
TIERS = ("C80G", "B4G", "B4XG")
SEGS = {"PRE": (START, PRE_END), "U": (date(2023, 6, 1), None), "P0": (date(2023, 6, 1), date(2023, 12, 31)),
        "DEV": (date(2024, 1, 1), date(2025, 9, 24)), "REP": (date(2025, 9, 25), None), "ALL": (None, None)}
SAME = (0.02, 0.03, 0.047, 0.06, 0.08, 0.12)
TUE_ONLY = {(0, 1), (4, 2)}         # U 原来的补位（只补周二到期），敏感性用
ALL_FILL = frozenset(GF.FILL_SLOTS)


HIST_END = date(2026, 9, 23)        # 2026-10-09 之前各研究的数据终点（U 的 B2 日历末日）


def cal_long(end=HIST_END):
    """S0 → end 的 ^GSPC 交易日。缺省 end 仍是 HIST_END，旧研究（s2–s13、isim、本文件的 SEGS）重跑结果不变；
    新代码按 explore/windows.py 显式给终点（u_long_select.cal_of）。"""
    return [d for d in C.yf_daily("^GSPC")["date"].to_list() if C.W.S0 <= d <= end]


def run(t, slip=0.5, cap=25_000, window="long", fill=None):
    GF.FILL_SLOTS = set(ALL_FILL if fill is None else fill)      # 每次都重设：同一 worker 会跑不同变体
    cal = cal_long() if window == "long" else TR._lib().CAL
    return U.run_tier(t, slip, cap, cal=cal)


def seg_stats(eq):
    from bt import stats
    out = {}
    for k, (a, z) in SEGS.items():
        s = stats(eq, a, z)
        out.update({f"{k}_cagr": s.get("cagr", np.nan), f"{k}_dd": s.get("maxdd", np.nan), f"{k}_sh": s.get("sharpe", np.nan),
                    f"{k}_wm": s.get("worst_m", np.nan)})
    return out


def worst_day(eq):
    v = eq["equity"].to_numpy()
    r = v[1:] / v[:-1] - 1
    return float(r.min()), str(eq["date"][int(r.argmin()) + 1])


# ---------------------------------------------------------------- 1. 6 个条件 × 三档；U_orig 核对与只补周二的敏感性
def cond_job(a):
    t, (slip, cap), variant = a
    window, fill = {"long": ("long", None), "U_orig": ("orig", None), "tue_fill": ("long", TUE_ONLY)}[variant]
    eq, done, sym = run(t, slip, cap, window, fill)
    lib = TR._lib()
    wd, wdd = worst_day(eq)
    from g17_verify import sharpe_full
    from bt import stats
    s = stats(eq)
    return dict(variant=variant, tier=t, slip=slip, capital=cap, n=len(done),
                n_rutw=sum(1 for x, _ in done if sym[x.info["stream"]] == "RUTW"),
                win=float(np.mean([x.total > 0 for x, _ in done])), start=str(eq["date"][0]), end=str(eq["date"][-1]),
                cagr=s["cagr"], dd=s["maxdd"], calmar=s["calmar"], sharpe=sharpe_full(eq), worst_m=s["worst_m"],
                pos_m=s["pos_m"], worst_day=wd, worst_day_date=wdd, **seg_stats(eq),
                **({"readme_cagr": lib.metrics(eq)["cagr"]} if variant == "U_orig" else {}))


# ---------------------------------------------------------------- 2. 分年、最深回撤段、各流贡献（$25k、slip 0.5）
def year_job(t):
    eq, done, sym = run(t)
    e = eq.with_columns(y=pl.col("date").dt.year(), m=pl.col("date").dt.strftime("%Y-%m"))
    v = np.concatenate([[1.0], e["equity"].to_numpy()])
    e = e.with_columns(prev=pl.Series(v[:-1]))
    yr = e.group_by("y").agg(pl.col("prev").first(), pl.col("equity").last()).sort("y")
    mo = e.group_by("m").agg(pl.col("prev").first(), pl.col("equity").last()).with_columns(r=pl.col("equity") / pl.col("prev") - 1)
    year = dict(tier=t, month_win=float((mo["r"] > 0).mean()), worst_month=float(mo["r"].min()), worst_month_at=mo.sort("r")["m"][0],
                **{f"y{y}": b / a - 1 for y, a, b in yr.iter_rows()})
    # 回撤段：峰 → 谷 → 收复，取最深的 5 段
    d, eqv = e["date"].to_list(), e["equity"].to_numpy()
    peak, pi, eps, cur = eqv[0], 0, [], None
    for i, x in enumerate(eqv):
        if x >= peak:
            if cur is not None:
                eps.append({**cur, "recover": str(d[i])})
                cur = None
            peak, pi = x, i
        else:
            dd = x / peak - 1
            if cur is None or dd < cur["dd"]:
                cur = dict(peak=str(d[pi]), trough=str(d[i]), dd=float(dd))
    if cur is not None:
        eps.append({**cur, "recover": None})
    dds = [dict(tier=t, rank=k + 1, **x) for k, x in enumerate(sorted(eps, key=lambda z: z["dd"])[:5])]
    # 各流各段：笔数、胜率、按开仓日权益计的损益合计（占权益的比例之和）
    prev = dict(zip(e["date"].to_list(), v[:-1]))
    rows = []
    for k, (a, z) in SEGS.items():
        if k == "ALL":
            continue
        for tr, u in done:
            if (a is None or tr.t0 >= a) and (z is None or tr.t0 <= z):
                rows.append(dict(tier=t, seg=k, stream=tr.info["stream"], ret=u * tr.total / 25_000 / prev[tr.t0], win=tr.total > 0))
    st = (pl.DataFrame(rows).group_by("tier", "seg", "stream").agg(n=pl.len(), win=pl.col("win").mean(), ret_sum=pl.col("ret").sum(),
                                                                  worst=pl.col("ret").min()).sort("tier", "seg", "stream"))
    return year, dds, st.to_dicts()


# ---------------------------------------------------------------- 3. 账本尾部（6 个条件里周五 / 周一在场仓位同跌的最坏值）
def tail_job(a):
    import u_readme as UR
    t, (slip, cap) = a
    eq, done, sym = run(t, slip, cap)
    cal = cal_long()
    v = eq["equity"].to_numpy() * cap
    prev = dict(zip(cal, np.concatenate([[cap], v[:-1]])))
    scen = [(x, x) for x in SAME]
    out = []
    for wd in (0, 4):
        for k, (a_, z_) in (("ALL", (None, None)), ("PRE", SEGS["PRE"]), ("U", SEGS["U"])):
            c = [d for d in cal if (a_ is None or d >= a_) and (z_ is None or d <= z_)]
            w = UR.book_worst(done, c, U.spot(), sym, scen, prev, wd)
            out += [dict(tier=t, slip=slip, capital=cap, wd=wd, seg=k, drop=SAME[j], v=x) for j, x in enumerate(w)]
    return out


def main():
    assert C.data.TIER != "free", "长窗口要 THETADATA_TIER=value（2020 起的 data/extra）"
    C.LONG.mkdir(exist_ok=True)
    pl.Config.set_tbl_rows(400); pl.Config.set_tbl_width_chars(260)
    jobs = [(t, c, "long") for t in TIERS for c in U.CONDS] + [(t, c, "tue_fill") for t in TIERS for c in U.CONDS] \
        + [(t, (0.5, 25_000), "U_orig") for t in TIERS]
    with mp.get_context("spawn").Pool(4) as p:
        cond = pl.DataFrame(p.map(cond_job, jobs), infer_schema_length=None)
        ys = p.map(year_job, TIERS)
        tl = pl.DataFrame([r for x in p.map(tail_job, [(t, c) for t in TIERS for c in U.CONDS]) for r in x])
    cond.write_csv(C.LONG / "u_long_cond.csv")
    year = pl.DataFrame([y for y, _, _ in ys])
    year.write_csv(C.LONG / "u_long_year.csv")
    dds = pl.DataFrame([r for _, d, _ in ys for r in d])
    dds.write_csv(C.LONG / "u_long_dd.csv")
    st = pl.DataFrame([r for _, _, s in ys for r in s])
    st.write_csv(C.LONG / "u_long_stream.csv")
    tl.write_csv(C.LONG / "u_long_tail.csv")

    main_ = cond.filter((pl.col("slip") == 0.5) & (pl.col("capital") == 25_000))
    print(main_.select("variant", "tier", "n", "n_rutw", "start", *[pl.col(c).round(4) for c in (
        "cagr", "dd", "calmar", "sharpe", "worst_m", "pos_m", "worst_day")], "worst_day_date",
        *[pl.col(f"{k}_{m}").round(3) for k in ("PRE", "U", "P0", "DEV", "REP") for m in ("cagr", "dd")]))
    med = cond.filter(pl.col("variant") == "long").group_by("tier").agg(
        med_cagr=pl.col("cagr").median().round(4), med_dd=pl.col("dd").median().round(4), worst_dd=pl.col("dd").min().round(4),
        med_pre=pl.col("PRE_cagr").median().round(4), med_pre_dd=pl.col("PRE_dd").median().round(4))
    print(med)
    print(cond.filter(pl.col("variant") == "long").select("tier", "slip", "capital", *[pl.col(c).round(4) for c in (
        "cagr", "dd", "PRE_cagr", "PRE_dd", "U_cagr", "U_dd")]).sort("tier", "slip", "capital"))
    print(year.with_columns(pl.col(pl.Float64).round(3)))
    print(dds)
    print(st.filter(pl.col("seg").is_in(["PRE", "U"])).with_columns(pl.col(pl.Float64).round(4)))
    print(tl.group_by("tier", "wd", "seg", "drop").agg(pl.col("v").min().round(3)).pivot(on="drop", index=["tier", "wd", "seg"], values="v")
          .sort("tier", "wd", "seg"))


if __name__ == "__main__":
    main()
