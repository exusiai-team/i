"""S25：平静时放宽小跌情境的尾部上限——V 系的放大倍数常被尾部上限削掉，让上限也跟着波动走。

问题（第 3 轮复盘）：V 系定仓在平静期把新单放大到最多 1.5 倍，但分级尾部上限（同跌 3% 只准用 0.5 × c）先卡住，
放大的部分大多被削掉（V 系笔记：倍数顶到 1.5 的交易日只有 6%，年化几乎不变）；VS 系后加的流 2024 起也因为同一道上限开不出来。
同跌 3% 这一档的上限是按"任何时候都可能一个周末跌 3%"定的；20 日已实现波动低的时候，这类跌幅少见得多。

方法（跑之前定，看结果之后不改）：
  上限   当天各情景的上限 × g(t)：情景里 IWM、SPY 跌幅都 ≤ thr 时 g = clip(τ / rv(t), 1, hi)，其余情景 g = 1；
         rv = V 系同一个估计（前一交易日为止 IWM、SPY 20 日已实现波动的平均），τ = 该折训练段中位数（与 V 系定仓同一个 τ）。
         只放宽、不收紧（高波动时的减仓已经由 V 系定仓做）；大跌情境（同跌 8%、12% 与真实最坏联合跌幅）的上限不动，同跌 12% 的否决线不受影响。
  选项   none；s1.25 = (thr 4.7%, hi 1.25)；s1.5 = (4.7%, 1.5)；m1.5 = (8%, 1.5)。
  基准   上一轮最佳：VS1 / VS15（M_LS × 1 / 1.5）与 V2（M_L × 2），都带 V 系定仓。
  挑选   wf：每折在训练段按 Calmar 从 4 个里挑一个，用到该折测试段；终选在整个选参段上挑。主候选是 wf 这一行，固定选项只做诊断。
  进步   同杠杆对基准：① L 全段 Calmar 更高；② 向前滚动连乘不更低、最差一折回撤不更深；③ 保留段 Calmar 不更低；④ 2021–2026 至少 4 年年收益不低于基准。
输出 out/s25_{wf,full,pick,tail}.csv。用法（intraday 目录）：THETADATA_TIER=value python -B s25_capvol.py
"""
import polars as pl

import iq
import s22_sf2 as S22          # 载入 VS 选档并补登记 sf2 的流

V, B, LS, U = S22.V, S22.B, S22.LS, S22.U
BAND = (0.5, 1.5)
OPTS = {"none": None, "s1.25": (0.047, 1.25), "s1.5": (0.047, 1.5), "m1.5": (0.08, 1.5)}
CFG = {"cs": None}
RV = V.X["rv"]


def cap_scale(opt, train, scen):
    if OPTS[opt] is None:
        return None
    thr, hi = OPTS[opt]
    tau = V.sizer("rv", BAND, train).tau
    small = [max(a, b) <= thr + 1e-9 for a, b in scen]

    def f(t):
        v = RV.get(t)
        g = 1.0 if v is None else min(max(tau / v, 1.0), hi)
        return [g if s else 1.0 for s in small]
    return f


def run(w, mode, cal, size, slip=0.5, cap=25_000, flt=None):
    scen, caps = LS["tail_of"](mode)
    return U.run(w, scen, caps, slip, cap, cal=cal, size=size, trade_filter=flt, cap_scale=CFG["cs"])


V.run = run                    # s18 的 robust / tails 也走这里


def main():
    vs = {f: B.picks("+sf2_L")[f"{f}|稳健"]["w"] for f in B.ORDER}
    ml = {f: B.picks("_L")[f"{f}|稳健"]["w"] for f in B.ORDER}
    bases = (("VS1", vs, 1.0, "surv_0.35"), ("VS15", vs, 1.5, "surv_0.5"), ("V2", ml, 2.0, "surv_0.65"))
    full_cal, hold_cal = LS["cal_of"](*B.FULL), LS["cal_of"](*LS["HOLD"])
    scen = LS["tail_of"]("surv_0.35")[0]

    def go(w, mode, cal, f, opt, slip=0.5, cap=25_000):
        CFG["cs"] = cap_scale(opt, V.TRAIN[f], scen)
        return run(w, mode, cal, V.sizer("rv", BAND, V.TRAIN[f]), slip, cap)

    wf, full, tl, picks = [], [], [], []
    for base, per, k, mode in bases:
        chosen = {}
        for f in B.ORDER:
            w = B.scaled(per[f], k)
            sc = {o: V.stats(go(w, mode, LS["cal_of"](*V.TRAIN[f]), f, o)[0])["calmar"] for o in OPTS}
            chosen[f] = max(OPTS, key=lambda x: sc[x])
            picks.append(dict(base=base, fold=f, pick=chosen[f], **{f"train_{x}": v for x, v in sc.items()}))
            print(base, f, "训练段挑", chosen[f], {a: round(b, 2) for a, b in sc.items()}, flush=True)
        for lab, ops in [(o, {f: o for f in B.ORDER}) for o in OPTS] + [("wf", chosen)]:
            name = f"{base}+{lab}"
            g, worst = 1.0, 0.0
            for f in ("F1", "F2", "F3"):
                eq, done, _ = go(B.scaled(per[f], k), mode, LS["cal_of"](*B.FOLDS[f][1]), f, ops[f])
                s = V.stats(eq)
                wf.append(dict(label=name, fold=f, opt=ops[f], n=len(done), **s))
                g, worst = g * (1 + s["ret"]), min(worst, s["dd"])
            w = B.scaled(per["FINAL"], k)
            sz = V.sizer("rv", BAND, V.TRAIN["FINAL"])
            h = V.stats(go(w, mode, hold_cal, "FINAL", ops["FINAL"])[0])
            eq, done, _ = go(w, mode, full_cal, "FINAL", ops["FINAL"])
            s = V.stats(eq)
            yr = eq.with_columns(y=pl.col("date").dt.year()).group_by("y", maintain_order=True).agg(pl.col("equity").last())
            yv = [1.0] + yr["equity"].to_list()
            row = dict(label=name, opt=ops["FINAL"], n=len(done), **s, hold_cagr=h["cagr"], hold_dd=h["dd"], hold_calmar=h["calmar"],
                       wf_growth=g, wf_worst_dd=worst, **V.robust(w, mode, sz, eq, done),
                       **{f"y{a}": yv[i + 1] / yv[i] - 1 for i, a in enumerate(yr["y"])})
            if lab == "wf":
                row.update({f"calmar_{sl:g}_{cp // 1000}k": V.stats(go(w, mode, full_cal, "FINAL", ops["FINAL"], sl, cp)[0])["calmar"]
                            for sl, cp in U.CONDS})
                CFG["cs"] = cap_scale(ops["FINAL"], V.TRAIN["FINAL"], scen)
                tl += V.tails(name, w, mode, sz)
            full.append(row)
            print(f"{name:12s} [{ops['FINAL']}] L {s['cagr'] * 100:6.1f}% / {s['dd'] * 100:6.1f}%  Calmar {s['calmar']:.2f}  Sharpe {s['sharpe']:.2f}"
                  f"  保留 {h['cagr'] * 100:6.1f}% / {h['dd'] * 100:5.1f}% ({h['calmar']:.2f})  滚动 ×{g:.2f} / {worst * 100:.1f}%"
                  f"  去一笔 {row['drop_trade']:.2f} 一周 {row['drop_week']:.2f}  {len(done)} 笔", flush=True)
    out = iq.HERE / "out"
    pl.DataFrame(wf).write_csv(out / "s25_wf.csv")
    f = pl.DataFrame(full)
    f.write_csv(out / "s25_full.csv")
    pl.DataFrame(picks).write_csv(out / "s25_pick.csv")
    t = pl.DataFrame(tl)
    t.write_csv(out / "s25_tail.csv")
    print(f.select("label", *[pl.col(c).round(3) for c in f.columns if c.startswith("y20")]))
    print(t.filter(pl.col("drop").is_in([0.03, 0.12])).group_by("label", "drop").agg(pl.col("v").min().round(3))
          .pivot(on="drop", index="label", values="v").sort("label"))


if __name__ == "__main__":
    main()
