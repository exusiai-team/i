"""S22：选档的开仓位加 SPY 周五→周二（持有到期 + 收盘 2 倍停损），看周末溢价在 SPY 上再多开一条能否在 V 系上进步。

问题：V 系 / L 系的收益大半来自 IWM 周五→周二（Δ0.25 宽 2%，2024–2026 每年 $3.7 万–15 万，L15 $25k），
同一个周末溢价在 SPY 上只有周五→周一（1 天）和周五→下周五两个开仓位。SPY 2022-11 起每天都有到期，周五→周二从那时起就能做，
但选档的 7 个开仓位里没有它。只靠一条 IWM 流吃周末溢价，回撤和收益都集中在罗素一个标的上。

方法（跑之前定，看结果之后不改）：
  成交   `l_spy1550.py build` 的 SPY 15:50 成交表加周五→周二（35 格 wide 网格，规则 cs_2.0，门槛 union 同其它 SPY 流）；
         尾部预算的 SPY 基准价只用原来 3 个开仓位的远期，V 系的数字不变。
  选档   M_LS = `U_VARIANT=wide+eff+stop2+grade+sf2 U_EXEC=L python -B ../ab_xasset/u_long_select.py r3`：
         只多一个开仓位（排在额度顺序最后），其余与 M_L 相同；没有合格格子（训练段 < 25 笔或年化 ≤ 0）就不用。
  对照   M_L（V 系的比例）对 M_LS，各 × 1 / 1.5 / 2，尾部上限同 S16；定仓两种：不定仓（L 系口径）与 V 系定仓（rv20，clip 0.5–1.5）。
  评估   同 S18–S21：向前滚动（各折自己的比例与 τ）、L 全段、保留段、6 个条件 Calmar、同跌、去最好一笔 / 一周。
  进步   V(M_LS) 同杠杆对 V(M_L)：L 全段 Calmar 更高，且向前滚动连乘不更低、最差一折回撤不更深。
输出 out/s22_{wf,full,tail}.csv。用法（intraday 目录，先 l_spy1550.py build 与上面的选档）：THETADATA_TIER=value python -B s22_sf2.py
"""
import polars as pl

import iq
import s18_invvol as V

B, LS, U = V.B, V.LS, V.U
_G = LS["_register"].__globals__              # s16_lsel 用不带 sf2 的变体载入选档，这里补登记 sf2 的流
_G["SLOTS"] = _G["SLOTS"] + (("sf2", "SPY", 4, 2, None),)
_G["_register"]()
METHODS = {"M_L": "_L", "M_LS": "+sf2_L"}
SIZES = ("none", "rv")
BAND = (0.5, 1.5)


def main():
    sp = {m: {f: B.picks(t)[f"{f}|稳健"]["w"] for f in B.ORDER} for m, t in METHODS.items()}
    full_cal, hold_cal = LS["cal_of"](*B.FULL), LS["cal_of"](*LS["HOLD"])
    wf, full, tl = [], [], []
    for size in SIZES:
        for lab, per in sp.items():
            for k, mode in B.LEV:
                name = f"{'V' if size == 'rv' else 'L'}({lab})×{k:g}"
                g, worst = 1.0, 0.0
                for f in ("F1", "F2", "F3"):
                    eq, done, _ = V.run(B.scaled(per[f], k), mode, LS["cal_of"](*B.FOLDS[f][1]), V.sizer(size, BAND, V.TRAIN[f]))
                    s = V.stats(eq)
                    wf.append(dict(label=name, fold=f, n=len(done), **s))
                    g, worst = g * (1 + s["ret"]), min(worst, s["dd"])
                w = B.scaled(per["FINAL"], k)
                sz = V.sizer(size, BAND, V.TRAIN["FINAL"])
                eq, done, _ = V.run(w, mode, full_cal, sz)
                s = V.stats(eq)
                h = V.stats(V.run(w, mode, hold_cal, sz)[0])
                conds = {f"calmar_{slip:g}_{cap // 1000}k": V.stats(V.run(w, mode, full_cal, sz, slip, cap)[0])["calmar"] for slip, cap in U.CONDS}
                yr = eq.with_columns(y=pl.col("date").dt.year()).group_by("y", maintain_order=True).agg(pl.col("equity").last())
                yv = [1.0] + yr["equity"].to_list()
                pnl = {}
                for x, q in done:
                    pnl[x.info["stream"]] = pnl.get(x.info["stream"], 0.0) + q * x.total
                row = dict(label=name, n=len(done), **s, hold_cagr=h["cagr"], hold_dd=h["dd"], wf_growth=g, wf_worst_dd=worst,
                           **V.robust(w, mode, sz, eq, done), **conds,
                           **{f"y{a}": yv[i + 1] / yv[i] - 1 for i, a in enumerate(yr["y"])}, w=str(w),
                           pnl=str({n: round(v) for n, v in sorted(pnl.items(), key=lambda kv: -kv[1])}))
                full.append(row)
                tl += V.tails(name, w, mode, sz)
                cv = list(conds.values())
                print(f"{name:12s} L {s['cagr'] * 100:6.1f}% / {s['dd'] * 100:6.1f}%  Calmar {s['calmar']:.2f}  Sharpe {s['sharpe']:.2f}"
                      f"  保留 {h['cagr'] * 100:6.1f}% / {h['dd'] * 100:5.1f}%  滚动 ×{g:.2f} / {worst * 100:.1f}%"
                      f"  去一笔 {row['drop_trade']:.2f} 一周 {row['drop_week']:.2f}  6 条件 {min(cv):.2f}–{max(cv):.2f}  {len(done)} 笔", flush=True)
    out = iq.HERE / "out"
    pl.DataFrame(wf).write_csv(out / "s22_wf.csv")
    pl.DataFrame(full).write_csv(out / "s22_full.csv")
    t = pl.DataFrame(tl)
    t.write_csv(out / "s22_tail.csv")
    print(t.filter(pl.col("drop").is_in([0.03, 0.12])).group_by("label", "drop").agg(pl.col("v").min().round(3))
          .pivot(on="drop", index="label", values="v").sort("label"))
    for f in B.ORDER:
        print(f, "M_LS", sp["M_LS"][f])


if __name__ == "__main__":
    main()
