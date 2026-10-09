"""S24：选档的爬山目标改成"去掉最好一年"，看 VS 系的领先能不能不再集中在一年里。

问题（第 3 轮复盘）：VS15 对 V15 的领先几乎全在 2023（+84.8% 对 +43.4%），保留段反而更差（115.8% / −13.0% 对 131.5% / −9.3%）。
爬山目标是训练段年化，一年特别好的比例组合就能赢；F2 / F3 / 终选的训练段都含 2024 或 2025 这种 IWM 周五→周二的大年。

方法（跑之前定，看结果之后不改）：
  选档   M_LST = `U_VARIANT=wide+eff+stop2+grade+sf2+trim U_EXEC=L python -B ../ab_xasset/u_long_select.py r3`：与 VS 的选档（M_LS）只差爬山目标——
         训练段各自然年收益连乘、再除掉最好一年的 (1 + 收益)；约束（训练段回撤 ≥ −D）、结构、起点、种子都不变。
  对照   V(M_LS)（VS1 / VS15 与 × 2）对 V(M_LST)，× 1 / 1.5 / 2，尾部上限同 S16，定仓同 V 系（rv20，clip 0.5–1.5）。
  进步   同杠杆对 V(M_LS)：① L 全段 Calmar 更高；② 向前滚动连乘不更低、最差一折回撤不更深；③ 保留段 Calmar 不更低；
         ④ 2021–2026 至少 4 年的年收益不低于基准。× 2 另对 V2（现行 × 2 最佳）。
输出 out/s24_{wf,full,tail}.csv。用法（intraday 目录，先跑上面的选档）：THETADATA_TIER=value python -B s24_trim.py
"""
import polars as pl

import iq
import s22_sf2 as S22          # 载入选档并补登记 sf2 的流

V, B, LS, U = S22.V, S22.B, S22.LS, S22.U
METHODS = {"M_L": "_L", "M_LS": "+sf2_L", "M_LST": "+sf2+trim_L"}
BAND = (0.5, 1.5)


def main():
    sp = {m: {f: B.picks(t)[f"{f}|稳健"]["w"] for f in B.ORDER} for m, t in METHODS.items()}
    full_cal, hold_cal = LS["cal_of"](*B.FULL), LS["cal_of"](*LS["HOLD"])
    wf, full, tl = [], [], []
    for lab, per in sp.items():
        for k, mode in B.LEV:
            name = f"V({lab})×{k:g}"
            g, worst = 1.0, 0.0
            for f in ("F1", "F2", "F3"):
                eq, done, _ = V.run(B.scaled(per[f], k), mode, LS["cal_of"](*B.FOLDS[f][1]), V.sizer("rv", BAND, V.TRAIN[f]))
                s = V.stats(eq)
                wf.append(dict(label=name, fold=f, n=len(done), **s))
                g, worst = g * (1 + s["ret"]), min(worst, s["dd"])
            w = B.scaled(per["FINAL"], k)
            sz = V.sizer("rv", BAND, V.TRAIN["FINAL"])
            eq, done, _ = V.run(w, mode, full_cal, sz)
            s = V.stats(eq)
            h = V.stats(V.run(w, mode, hold_cal, sz)[0])
            conds = {f"calmar_{slip:g}_{cap // 1000}k": V.stats(V.run(w, mode, full_cal, sz, slip, cap)[0])["calmar"] for slip, cap in U.CONDS}
            yr = eq.with_columns(y=pl.col("date").dt.year()).group_by("y", maintain_order=True).agg(pl.col("equity").last())
            yv = [1.0] + yr["equity"].to_list()
            pnl = {}
            for x, q in done:
                pnl[x.info["stream"]] = pnl.get(x.info["stream"], 0.0) + q * x.total
            row = dict(label=name, n=len(done), **s, hold_cagr=h["cagr"], hold_dd=h["dd"], hold_calmar=h["calmar"], wf_growth=g,
                       wf_worst_dd=worst, **V.robust(w, mode, sz, eq, done), **conds,
                       **{f"y{a}": yv[i + 1] / yv[i] - 1 for i, a in enumerate(yr["y"])}, w=str(w),
                       pnl=str({n: round(v) for n, v in sorted(pnl.items(), key=lambda kv: -kv[1])}))
            full.append(row)
            tl += V.tails(name, w, mode, sz)
            cv = list(conds.values())
            print(f"{name:13s} L {s['cagr'] * 100:6.1f}% / {s['dd'] * 100:6.1f}%  Calmar {s['calmar']:.2f}  Sharpe {s['sharpe']:.2f}"
                  f"  保留 {h['cagr'] * 100:6.1f}% / {h['dd'] * 100:5.1f}% ({h['calmar']:.2f})  滚动 ×{g:.2f} / {worst * 100:.1f}%"
                  f"  去一笔 {row['drop_trade']:.2f} 一周 {row['drop_week']:.2f}  6 条件 {min(cv):.2f}–{max(cv):.2f}  {len(done)} 笔", flush=True)
    out = iq.HERE / "out"
    pl.DataFrame(wf).write_csv(out / "s24_wf.csv")
    f = pl.DataFrame(full)
    f.write_csv(out / "s24_full.csv")
    t = pl.DataFrame(tl)
    t.write_csv(out / "s24_tail.csv")
    print(f.select("label", *[pl.col(c).round(3) for c in f.columns if c.startswith("y20")]))
    print(t.filter(pl.col("drop").is_in([0.03, 0.12])).group_by("label", "drop").agg(pl.col("v").min().round(3))
          .pivot(on="drop", index="label", values="v").sort("label"))
    for fo in B.ORDER:
        print(fo, "M_LST", sp["M_LST"][fo])


if __name__ == "__main__":
    main()
