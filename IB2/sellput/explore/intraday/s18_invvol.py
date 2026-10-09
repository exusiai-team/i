"""S18：L 系按波动反向定仓——平静时多开、波动高时少开，能否在 L 上同时更高收益、更小回撤。

问题：L15（S16，Calmar 4.06）的最大回撤是 2022-08-17 → 2022-10-12 的熊市慢跌（SPY 周四 Δ0.40 流 6 笔亏 $3.4k），
不是单个周末跳空；2024–2026 的低波动期贡献了大部分收益（IWM 周五→周二流）。改进轮试过的 `vix` 变体是反方向
（clip(当天 VIX / 20, 0.5, 1.5)，波动越高仓越大，向前滚动变差），`ddbrake`（回撤 10% 后半仓）也变差；按波动反向定仓没有试过。

方法（跑之前定，看结果之后不改）：
  选档   不重选：用 M_L（`u_long_select_r3_wide+eff+stop2+grade_L.json`）各折与终选的稳健，× 1 / 1.5 / 2，尾部上限同 S16（surv_0.35 / 0.5 / 0.65）。
  定仓   `unified.run` 的 size 钩子：当天全部新单的定仓倍数 m(t) = clip(τ / X(t), lo, hi)，X 只用开仓日前一交易日收盘及以前的数据：
           vix   X = 前一交易日 ^VIX 收盘
           rv    X = 前一交易日收盘为止 IWM 与 SPY 20 日已实现波动（对数收益、年化）的平均（unified.rv_prev，实盘 strategy.rv20 同一定义）
         τ = 该折训练段（终选 = 整个选参段 2020-12-01 → 2025-09-24）上 X 的中位数，不另调；(lo, hi) ∈ {(0.5, 1.5), (0.5, 2.0)}。
         单笔比例 × m 后仍受在场风险 ≤ 权益、分级尾部上限约束（tail.portfolio_tail 同一套），所以高倍数不会突破尾部预算。
  评估   同 S16（完整 L、$25k、slip 0.5）：① 向前滚动 3 折（各折自己的选择与 τ）连乘、最差一折回撤；② L 全段、保留段；
         ③ 同跌 3% / 12% 在场亏损最坏值；④ 去掉贡献最大的一笔 / 收益最好的一周后的 Calmar。
  准入   README：L Calmar 高于第五名（E1 2.93）进待选；③ 同跌 12% 超过 100% 或 ④ 掉到第五名以下否决。
         进步的标准（用户要求每轮都要进步）：同杠杆对 M_L（L1 / L15 / L2）L 全段年化更高且回撤不更深，或 Calmar 更高且向前滚动不更差。
输出 out/s18_{wf,full,tail}.csv。用法（intraday 目录，先 l_spy1550.py build 与 M_L 选档）：THETADATA_TIER=value python -B s18_invvol.py
"""
import json
import sys
from datetime import date

import s16_lsel as B

import numpy as np  # noqa: E402
import polars as pl  # noqa: E402

import iq  # noqa: E402

LS, U = B.LS, B.U
SEL = (LS["S0"], LS["SEL_END"])
TRAIN = {f: B.FOLDS[f][0] for f in ("F1", "F2", "F3")} | {"FINAL": SEL}
KINDS = ("none", "vix", "rv")
BANDS = ((0.5, 1.5), (0.5, 2.0))


def _closes(sym):
    d = iq.data.yf_daily(sym)
    return dict(zip(d["date"].to_list(), d["close"].to_list()))


def _series():
    """{kind: {t: 开仓日前一交易日收盘为止的 X}}；rv 与实盘同一个定义（unified.rv_prev → strategy.rv20）。"""
    vix = _closes("^VIX")
    days = sorted(vix)
    return {"vix": {b: vix[a] for a, b in zip(days, days[1:])}, "rv": U.rv_prev()}


X = _series()


def sizer(kind, band, train):
    if kind == "none":
        return None
    xs = X[kind]
    tau = float(np.median([v for t, v in xs.items() if train[0] <= t <= train[1]]))
    lo, hi = band

    def size(t, eq, peak):
        v = xs.get(t)
        return 1.0 if v is None else min(max(tau / v, lo), hi)
    size.tau = tau
    return size


def run(w, mode, cal, size, slip=0.5, cap=25_000, flt=None):
    scen, caps = LS["tail_of"](mode)
    return U.run(w, scen, caps, slip, cap, cal=cal, size=size, trade_filter=flt)


def stats(eq):
    s = LS["stats_of"](eq)
    v = eq["equity"].to_numpy()
    r = v[1:] / v[:-1] - 1
    return dict(cagr=s["cagr"], dd=s["dd"], calmar=s["cagr"] / -s["dd"], sharpe=s["sharpe"], worst_day=float(r.min()),
                worst_m=s["worst_m"], ret=float(v[-1] - 1))


def robust(w, mode, size, eq, done):
    cal = LS["cal_of"](*B.FULL)
    best = max(done, key=lambda x: x[1] * x[0].total)[0]
    key = (best.t0, best.info["stream"])
    a = stats(run(w, mode, cal, size, flt=lambda x: (x.t0, x.info["stream"]) != key)[0])
    e = eq.with_columns(wk=pl.col("date").dt.truncate("1w")).group_by("wk", maintain_order=True).agg(pl.col("equity").last())
    v = np.concatenate([[1.0], e["equity"].to_numpy()])
    w0 = e["wk"][int(np.argmax(v[1:] / v[:-1]))]
    from datetime import timedelta
    b = stats(run(w, mode, cal, size, flt=lambda x: not (w0 <= x.t0 < w0 + timedelta(days=7)))[0])
    return dict(drop_trade=a["calmar"], drop_week=b["calmar"])


def tails(label, w, mode, size):
    """同 u_long_select.tail_job，只是带 size。"""
    import u_readme as UR
    cal = LS["cal_of"](*B.FULL)
    eq, done, sym = run(w, mode, cal, size)
    v = eq["equity"].to_numpy() * 25_000
    prev = dict(zip(cal, np.concatenate([[25_000], v[:-1]])))
    drops = LS["TAIL_DROPS"]
    scen = [(x, x) for x in drops]
    return [dict(label=label, wd=wd, drop=d, v=x)
            for wd in (0, 3, 4) for d, x in zip(drops, UR.book_worst(done, cal, U.spot(), sym, scen, prev, wd))]


def main():
    sp = B.specs()["M_L"]
    full_cal = LS["cal_of"](*B.FULL)
    hold_cal = LS["cal_of"](*LS["HOLD"])
    wf, full, tl = [], [], []
    for kind in KINDS:
        for band in (BANDS if kind != "none" else (None,)):
            for k, mode in B.LEV:
                name = f"{kind}{'' if band is None else f'[{band[0]:g},{band[1]:g}]'}×{k:g}"
                g, worst = 1.0, 0.0
                for f in ("F1", "F2", "F3"):
                    sz = sizer(kind, band, TRAIN[f])
                    eq, done, _ = run(B.scaled(sp[f], k), mode, LS["cal_of"](*B.FOLDS[f][1]), sz)
                    s = stats(eq)
                    wf.append(dict(label=name, fold=f, n=len(done), **s))
                    g, worst = g * (1 + s["ret"]), min(worst, s["dd"])
                w = B.scaled(sp["FINAL"], k)
                sz = sizer(kind, band, TRAIN["FINAL"])
                eq, done, _ = run(w, mode, full_cal, sz)
                s = stats(eq)
                h = stats(run(w, mode, hold_cal, sz)[0])
                yr = eq.with_columns(y=pl.col("date").dt.year()).group_by("y", maintain_order=True).agg(pl.col("equity").last())
                yv = np.concatenate([[1.0], yr["equity"].to_numpy()])
                row = dict(label=name, n=len(done), **s, hold_cagr=h["cagr"], hold_dd=h["dd"], wf_growth=g, wf_worst_dd=worst,
                           tau=getattr(sz, "tau", None), **robust(w, mode, sz, eq, done),
                           **{f"y{a}": float(b) for a, b in zip(yr["y"], yv[1:] / yv[:-1] - 1)})
                full.append(row)
                tl += tails(name, w, mode, sz)
                print(f"{name:16s} L {s['cagr'] * 100:6.1f}% / {s['dd'] * 100:6.1f}%  Calmar {s['calmar']:.2f}  Sharpe {s['sharpe']:.2f}"
                      f"  保留 {h['cagr'] * 100:6.1f}% / {h['dd'] * 100:5.1f}%  滚动 ×{g:.2f} / {worst * 100:.1f}%"
                      f"  去一笔 {row['drop_trade']:.2f} 一周 {row['drop_week']:.2f}  {len(done)} 笔", flush=True)
    out = iq.HERE / "out"
    pl.DataFrame(wf).write_csv(out / "s18_wf.csv")
    pl.DataFrame(full).write_csv(out / "s18_full.csv")
    t = pl.DataFrame(tl)
    t.write_csv(out / "s18_tail.csv")
    print(t.filter(pl.col("drop").is_in([0.03, 0.12])).group_by("label", "drop").agg(pl.col("v").min().round(3))
          .pivot(on="drop", index="label", values="v").sort("label"))


if __name__ == "__main__":
    main()
