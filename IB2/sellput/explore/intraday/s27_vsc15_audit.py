"""S27：VSC15 量化评审的诊断（GitHub issue #41），执行同 s26 的完整 L，$25k，全段 S0 → DATA_END。

D1  平静期双重杠杆：逐交易日 vol_mult（定仓）与 cap_mult 的 g（尾部上限放宽），两者都由同一个 rv20 决定。
D2  尾部上限卡在哪：复刻 R3.portfolio（与原函数逐位核对），逐笔记下定仓张数、额度削后张数、尾部削后张数和起约束作用的情景。
    另跑一个对照 thr = 3%（只放宽同跌 ≤ 3% 的情景）：上限曲线不单调时，4% / 4.7% 两档的放宽可能根本不生效。
D3  VSC15 − VS15 的增量来源：逐笔贡献（张数 × 每张盈亏 ÷ 开仓日权益）按流、按年、按开仓日 g 分档。
D4  权利金厚度能不能区分好坏单（VRP 的粗代理）：每条流内按 权利金 / 最大亏损 三分位，看每 1 美元风险的收益。
D5  slip 敏感性：slip 0.5 / 1.0 下两档的年化、回撤（盘中成交表只有这两档）。
D6  额度顺序按实盘开仓时点（IWM 13:30 在前、SPY 15:50 在后）重排，对比回测现行顺序（TIERS 列出顺序）。S27_ONLY=d6 只跑这一项。
注意：之后 l_spy1550.swap 已默认按实盘顺序排（issue #41），本脚本的 D1–D6 输出是改动前（8bd119c）跑的；现在重跑，D6 两行相同。
用法（intraday 目录）：THETADATA_TIER=value python -B s27_vsc15_audit.py → out/s27_*.csv
"""
import math
import os

os.environ["U_EXEC"] = "L"
import s15_lbasis as B  # noqa: E402  （挂好完整 L 执行）

import numpy as np  # noqa: E402
import polars as pl  # noqa: E402

LS, U = B.LS, B.U
C = LS["C"]
W = C.W
R3 = U.R3
S = U.TR._lib().S
OUT = B.iq.HERE / "out"
TIERS = ("VS15", "VSC15")
SLIPS = (0.5, 1.0)     # 盘中成交表只建了这两档（s12_resel.py、l_spy1550.py）；其他 slip 会静默退回 EOD 成交，不可比
LOG: list = []
LIVE_ORDER = {"on": False}
_ORIG = R3.portfolio


def portfolio_logged(trades, cal, notional, spot, sym_of, scen, caps, lot, cash=None, size=None, cap_scale=None, trade_scale=None,
                     priority=None):
    """R3.portfolio 原样复刻，只多记 LOG；改动 R3.portfolio 时这里要同步（main 里逐位核对）。"""
    import tail
    by_t0 = {}
    for tr in trades:
        if tr.t0 <= W.LAST_OPEN:
            by_t0.setdefault(tr.t0, []).append(tr)
    eq = peak = float(notional)
    open_pos, rows, done = [], [], []
    t_prev = None
    for t in cal:
        day_pnl, keep = 0.0, []
        if cash is not None and t_prev is not None:
            day_pnl += cash(t_prev, t, eq)
        t_prev = t
        for tr, u, k in open_pos:
            while k < len(tr.dates) and tr.dates[k] <= t:
                day_pnl += u * tr.pnl[k]
                k += 1
            if k < len(tr.dates):
                keep.append((tr, u, k))
        open_pos = keep
        used = sum(u * tr.risk for tr, u, _ in open_pos)
        todays = by_t0.get(t, [])
        if LIVE_ORDER["on"]:          # D6：同一天按实盘开仓时点抢额度（IWM / RUTW 13:30 在前，SPY 15:50 在后；同时点内保持原顺序）
            todays = sorted(todays, key=lambda x: sym_of[x.info["stream"]] == "SPY")
        sh = book = None
        day_caps = caps.get(t.weekday()) if isinstance(caps, dict) else caps
        g = 1.0
        if cap_scale is not None and day_caps is not None:
            cs = cap_scale(t)
            g = max(cs)
            day_caps = tuple(c * m for c, m in zip(day_caps, cs))
        mult = 1.0 if size is None else size(t, eq, peak)
        if day_caps is not None and todays:
            sh = [{"IWM": spot["IWM"][t] * (1 - di), "SPY": spot["SPY"][t] * (1 - ds), "RUTW": spot["RUTW"][t] * (1 - di)}
                  for di, ds in scen]
            book = [sum(u * tail.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym_of[tr.info["stream"]]])
                        for tr, u, _ in open_pos) for x in sh]
        if priority is not None and sh is not None:
            todays = sorted(todays, key=lambda x: -priority(
                x, [tail.unit_payoff([(l.strike, l.qty) for l in x.legs], y[sym_of[x.info["stream"]]]) for y in sh], day_caps))
        for tr in todays:
            s = sym_of[tr.info["stream"]]
            q = lot.get(s, 1.0)
            m = mult if trade_scale is None else mult * trade_scale(tr)
            u = math.floor(m * 0.1 * tr.info["w"] * eq / tr.risk / q + 1e-9) * q
            u_size = u
            room = eq - used
            if u * tr.risk > room:
                u = math.floor(room / tr.risk / q + 1e-9) * q
            u_room, bind = u, None
            if sh is not None:
                pay = [tail.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[s]) for x in sh]
                for i, (p, b, c) in enumerate(zip(pay, book, day_caps)):
                    if p < 0:
                        lim = math.floor((c * eq + b) / -p / q + 1e-9) * q
                        if lim < u:
                            u, bind = lim, i
                u = max(u, 0.0)
            LOG.append(dict(t=t, stream=tr.info["stream"], sym=s, eq=eq, mult=mult, g=g, u_size=u_size, u_room=u_room, u=u,
                            bind=None if bind is None else f"{scen[bind][0]:.4f}/{scen[bind][1]:.4f}",
                            credit=-tr.cost0, risk=tr.risk, pnl_unit=tr.total, exit=tr.exit))
            if u <= 0:
                continue
            if sh is not None:
                book = [b + u * p for b, p in zip(book, pay)]
            day_pnl += u * tr.pnl[0]
            used += u * tr.risk
            done.append((tr, u))
            if len(tr.dates) > 1:
                open_pos.append((tr, u, 1))
        eq += day_pnl
        peak = max(peak, eq)
        rows.append((t, eq))
    return pl.DataFrame(rows, orient="row", schema=[("date", pl.Date), ("equity", pl.Float64)]), done


def run(t, slip=0.5, cap_scale="tier", logged=False, win=None):
    w, scen, caps, gates = LS["cur_spec"](t)
    cs = U.cap_scale(t) if cap_scale == "tier" else cap_scale
    R3.portfolio = portfolio_logged if logged else _ORIG
    try:
        eq, done, _ = U.run(w, scen, caps, slip, 25_000, gates=gates, cal=LS["cal_of"](*(win or (W.S0, W.DATA_END))),
                            size=U.vol_size(t), cap_scale=cs)
    finally:
        R3.portfolio = _ORIG
    return eq, done


def stats(eq):
    v = np.concatenate([[1.0], eq["equity"].to_numpy()])
    yrs = (eq["date"][-1] - eq["date"][0]).days / 365.25
    dd = float((v / np.maximum.accumulate(v) - 1).min())
    cagr = v[-1] ** (1 / yrs) - 1
    return dict(cagr=cagr, dd=dd, calmar=cagr / -dd)


def cap_scale_thr(t, thr):
    """同 strategy.cap_mult，只把 thr 换掉（D2 的对照）。"""
    hi = S.CAP_VOL[t][1]
    tau = S.VOL_SIZE[t][0]
    rv = U.rv_prev()
    small = [max(a, b) <= thr + 1e-9 for a, b in S.tail_scen(t)]
    one = (1.0,) * len(small)

    def f(d):
        if d not in rv:
            return one
        g = min(max(tau / rv[d], 1.0), hi)
        return tuple(g if s else 1.0 for s in small)
    return f


def d1():
    rv = U.rv_prev()
    cal = LS["cal_of"](W.S0, W.DATA_END)
    tau, lo, hi = S.VOL_SIZE["VSC15"]
    ghi = S.CAP_VOL["VSC15"][1]
    rows = [dict(date=d, rv=rv[d], vm=min(max(tau / rv[d], lo), hi), g=min(max(tau / rv[d], 1.0), ghi)) for d in cal if d in rv]
    df = pl.DataFrame(rows).with_columns(lev=pl.col("vm") * pl.col("g"))
    df.write_csv(OUT / "s27_d1_daily.csv")
    n = df.height
    summ = dict(days=n, g_gt1=(df["g"] > 1).sum() / n, g_full=(df["g"] >= ghi - 1e-9).sum() / n,
                vm_gt1=(df["vm"] > 1).sum() / n, vm_full=(df["vm"] >= hi - 1e-9).sum() / n,
                both_gt1=((df["g"] > 1) & (df["vm"] > 1)).sum() / n,
                lev_p50=df["lev"].quantile(0.5), lev_p90=df["lev"].quantile(0.9), lev_max=df["lev"].max(),
                rv_p10=df["rv"].quantile(0.1), rv_p50=df["rv"].quantile(0.5))
    yr = df.group_by(pl.col("date").dt.year().alias("y")).agg(
        g_gt1=(pl.col("g") > 1).mean(), g_full=(pl.col("g") >= ghi - 1e-9).mean(), lev_mean=pl.col("lev").mean()).sort("y")
    print("D1", {k: round(float(v), 4) for k, v in summ.items()}, flush=True)
    print(yr, flush=True)
    pl.DataFrame([summ]).write_csv(OUT / "s27_d1.csv")
    yr.write_csv(OUT / "s27_d1_year.csv")


def d6():
    rows = []
    for t in TIERS:
        for on in (False, True):
            LIVE_ORDER["on"] = on
            LOG.clear()
            eq, done = run(t, logged=True)
            lg = pl.DataFrame(LOG)
            fr = lg.group_by("stream").agg(fill=pl.col("u").sum() / pl.col("u_size").sum())
            rows.append(dict(tier=t, order="live" if on else "backtest", n=len(done), **stats(eq),
                             **{f"fill_{r['stream']}": r["fill"] for r in fr.iter_rows(named=True) if "~" not in r["stream"]}))
            print("D6", rows[-1], flush=True)
            for seg in ("IS", "OOS"):          # 段内从 $25k 重新起步，同 s26
                eq, done = run(t, logged=True, win=W.SEGMENTS[seg])
                rows.append(dict(tier=t, order=("live" if on else "backtest") + f"|{seg}", n=len(done), **stats(eq)))
                print("D6", rows[-1], flush=True)
    LIVE_ORDER["on"] = False
    pl.DataFrame(rows).write_csv(OUT / "s27_d6.csv")


def readme():
    """README 正文引用的数（按实盘顺序重排后）：逐年收益、VS15 的 OOS 12 个月收益与 IS 滚动 12 个月分位、全段回撤 ÷ |同跌 12%|。"""
    spec = pl.read_csv(OUT / "s26_spec.csv")
    rows = []
    for t in ("VS15", "VSC15", "V2", "VC2", "V15", "L15", "V1", "VS1", "L1", "L2"):
        eq, _ = run(t)
        yr = eq.group_by(pl.col("date").dt.year().alias("y"), maintain_order=True).agg(pl.col("equity").last())
        yv = [1.0] + yr["equity"].to_list()
        r = spec.filter(pl.col("label") == t).row(0, named=True)
        rows.append(dict(tier=t, **{f"y{y}": yv[i + 1] / yv[i] - 1 for i, y in enumerate(yr["y"])},
                         dd_over_tail12=stats(eq)["dd"] / r["tail12"]))
        if t == "VS15":
            oos = run(t, win=W.SEGMENTS["OOS"])[0]["equity"]
            is_eq = run(t, win=W.SEGMENTS["IS"])[0]
            d = is_eq["date"].to_list()
            e = is_eq["equity"].to_numpy()
            j = np.searchsorted(np.array(d), [x.replace(year=x.year + 1) if not (x.month == 2 and x.day == 29) else x.replace(year=x.year + 1, day=28) for x in d])
            roll = np.array([e[k] / e[i] - 1 for i, k in enumerate(j) if k < len(e)])
            rows[-1] |= dict(oos_ret=float(oos[-1] - 1), is_roll12_share_above=float((roll > oos[-1] - 1).mean()), is_roll12_max=float(roll.max()))
    df = pl.DataFrame(rows, infer_schema_length=None)
    print(df, flush=True)
    df.write_csv(OUT / "s27_readme.csv")


def main():
    if os.environ.get("S27_ONLY") == "d6":
        return d6()
    if os.environ.get("S27_ONLY") == "readme":
        return readme()
    d1()
    # D2 / D3 / D4：逐位核对 + 逐笔日志
    logs = {}
    for t in TIERS:
        eq0, _ = run(t)
        LOG.clear()
        eq1, done = run(t, logged=True)
        assert eq0.equals(eq1), f"{t}: 复刻的 portfolio 与 R3.portfolio 不一致"
        lg = pl.DataFrame(LOG).with_columns(tier=pl.lit(t), ret=pl.col("u") * pl.col("pnl_unit") / pl.col("eq"))
        logs[t] = lg
        print(t, "逐位一致", stats(eq1), len(done), "笔", flush=True)
    lg = pl.concat(list(logs.values()))
    lg.write_csv(OUT / "s27_log.csv")

    d2 = lg.group_by("tier", "stream").agg(
        n_try=pl.len(), n_open=(pl.col("u") > 0).sum(),
        cut_room=(pl.col("u_room") < pl.col("u_size")).sum(),
        cut_tail=(pl.col("bind").is_not_null()).sum(),
        fill_ratio=(pl.col("u").sum() / pl.col("u_size").sum())).sort("tier", "stream")
    bind = lg.filter(pl.col("bind").is_not_null()).group_by("tier", "bind").agg(
        n=pl.len(), n_g_gt1=(pl.col("g") > 1).sum(), n_g_ge113=(pl.col("g") >= 1.13).sum()).sort("tier", "n", descending=[False, True])
    print("D2 按流", d2, "D2 起约束的情景", bind, sep="\n", flush=True)
    d2.write_csv(OUT / "s27_d2_stream.csv")
    bind.write_csv(OUT / "s27_d2_bind.csv")

    thr_rows = []
    for thr in (0.03, 0.04, 0.047):
        eq, done = run("VSC15", cap_scale=cap_scale_thr("VSC15", thr))
        thr_rows.append(dict(thr=thr, n=len(done), **stats(eq)))
    print("D2 thr 对照", pl.DataFrame(thr_rows), sep="\n", flush=True)
    pl.DataFrame(thr_rows).write_csv(OUT / "s27_d2_thr.csv")

    rv = U.rv_prev()
    tau, hi = S.VOL_SIZE["VSC15"][0], S.CAP_VOL["VSC15"][1]
    lg = lg.with_columns(g=pl.col("t").map_elements(lambda d: min(max(tau / rv[d], 1.0), hi) if d in rv else 1.0,
                                                    return_dtype=pl.Float64))   # 两档都按 VSC15 的 g 分档（VS15 自己不放宽）
    gb = pl.when(pl.col("g") <= 1.0).then(pl.lit("g=1")).when(pl.col("g") < 1.25 - 1e-9).then(pl.lit("1<g<1.25")).otherwise(pl.lit("g=1.25"))
    d3 = {}
    for key, expr in (("stream", pl.col("stream")), ("year", pl.col("t").dt.year()), ("gbin", gb)):
        x = lg.with_columns(k=expr).group_by("tier", "k").agg(ret=pl.col("ret").sum(), n=(pl.col("u") > 0).sum(),
                                                               units=pl.col("u").sum())
        x = x.pivot(on="tier", index="k", values=["ret", "n", "units"]).with_columns(
            d_ret=pl.col("ret_VSC15") - pl.col("ret_VS15")).sort("k")
        d3[key] = x
        x.write_csv(OUT / f"s27_d3_{key}.csv")
        print(f"D3 按 {key}", x, sep="\n", flush=True)

    d4 = (logs["VSC15"].filter(pl.col("u") > 0)
          .with_columns(cr=pl.col("credit") / pl.col("risk"), rr=pl.col("pnl_unit") / pl.col("risk"))
          .with_columns(q=pl.col("cr").qcut(3, labels=["薄", "中", "厚"], allow_duplicates=True).over("stream"))
          .group_by("stream", "q").agg(n=pl.len(), cr=pl.col("cr").mean(), rr_mean=pl.col("rr").mean(),
                                       rr_p05=pl.col("rr").quantile(0.05), win=(pl.col("rr") > 0).mean())
          .sort("stream", "q"))
    print("D4", d4, sep="\n", flush=True)
    d4.write_csv(OUT / "s27_d4.csv")

    d5 = []
    for slip in SLIPS:
        for t in TIERS:
            eq, done = run(t, slip=slip)
            d5.append(dict(slip=slip, tier=t, n=len(done), **stats(eq)))
            print("D5", d5[-1], flush=True)
    pl.DataFrame(d5).write_csv(OUT / "s27_d5.csv")


if __name__ == "__main__":
    pl.Config.set_tbl_rows(80); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    main()
