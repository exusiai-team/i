"""S19：把 V 系的波动定仓放进选档里重选（`u_long_select` 的 `ivol` 变体），看比例会不会因此换得更好。

问题：V 系（S18）用的是 L 系不定仓时选出的比例，只在事后乘定仓倍数。爬山的约束是训练段回撤 ≥ −D，
定仓把 2022 那段慢跌的回撤压浅之后，同一个 D 下本该能放更多比例给收益高的流；不重选就拿不到这部分。

方法（跑之前定，看结果之后不改）：
  选档   M_LV = `U_VARIANT=wide+eff+stop2+grade+ivol U_EXEC=L python -B ../ab_xasset/u_long_select.py r3`：与 M_L 只差爬山时
         每次评估都带 ivol 定仓（clip(τ / rv, 0.5, 1.5)，τ = 该折训练段 rv 中位数），结构（第 1 步）不受影响。
  对照   V(M_L) = 现行 V 系；V(M_LV) = 新选的比例 + 同一定仓；V(M_mix) = 两者各折比例逐流平均（不另调）。各 × 1 / 1.5 / 2，尾部上限同 S16 / S18。
  评估   同 S18（`s18_invvol` 的 sizer / run / robust / tails）：向前滚动 3 折（各折自己的比例与 τ）、L 全段、保留段、逐年、
         同跌 3% / 12%、去最好一笔 / 一周；另加 6 个条件（slip 0.5 / 1.0 × $25k / $100k / $1M）的 L 全段 Calmar。
  进步   同杠杆对 V 系：L 全段 Calmar 更高，且向前滚动连乘不更低、最差一折回撤不更深；准入同 README（L Calmar 高于第五名）。
输出 out/s19_{wf,full,tail}.csv。用法（intraday 目录，先跑上面的选档）：THETADATA_TIER=value python -B s19_vsel.py
"""
import polars as pl

import iq
import s18_invvol as V

B, LS, U = V.B, V.LS, V.U
METHODS = {"M_L": "_L", "M_LV": "+ivol_L"}
BAND = (0.5, 1.5)


def specs():
    out = {m: {f: B.picks(t)[f"{f}|稳健"]["w"] for f in B.ORDER} for m, t in METHODS.items()}
    out["M_mix"] = {f: B.mean_w([out["M_L"][f], out["M_LV"][f]]) for f in B.ORDER}
    return out


def main():
    sp = specs()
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
            conds = {}
            for slip, cap in U.CONDS:
                c = V.stats(V.run(w, mode, full_cal, sz, slip, cap)[0])
                conds[f"calmar_{slip:g}_{cap // 1000}k"] = c["calmar"]
            yr = eq.with_columns(y=pl.col("date").dt.year()).group_by("y", maintain_order=True).agg(pl.col("equity").last())
            yv = [1.0] + yr["equity"].to_list()
            row = dict(label=name, n=len(done), **s, hold_cagr=h["cagr"], hold_dd=h["dd"], wf_growth=g, wf_worst_dd=worst,
                       **V.robust(w, mode, sz, eq, done), **conds,
                       **{f"y{a}": yv[i + 1] / yv[i] - 1 for i, a in enumerate(yr["y"])}, w=str(w))
            full.append(row)
            tl += V.tails(name, w, mode, sz)
            cv = list(conds.values())
            print(f"{name:12s} L {s['cagr'] * 100:6.1f}% / {s['dd'] * 100:6.1f}%  Calmar {s['calmar']:.2f}  Sharpe {s['sharpe']:.2f}"
                  f"  保留 {h['cagr'] * 100:6.1f}% / {h['dd'] * 100:5.1f}%  滚动 ×{g:.2f} / {worst * 100:.1f}%"
                  f"  去一笔 {row['drop_trade']:.2f} 一周 {row['drop_week']:.2f}  6 条件 {min(cv):.2f}–{max(cv):.2f}  {len(done)} 笔", flush=True)
    out = iq.HERE / "out"
    pl.DataFrame(wf).write_csv(out / "s19_wf.csv")
    pl.DataFrame(full).write_csv(out / "s19_full.csv")
    t = pl.DataFrame(tl)
    t.write_csv(out / "s19_tail.csv")
    print(t.filter(pl.col("drop").is_in([0.03, 0.12])).group_by("label", "drop").agg(pl.col("v").min().round(3))
          .pivot(on="drop", index="label", values="v").sort("label"))
    for f in B.ORDER:
        print(f, "M_LV", sp["M_LV"][f])


if __name__ == "__main__":
    main()
