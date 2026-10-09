"""S21：在 V 系的波动定仓上再叠一层 VIX 期限结构：前一交易日 VIX / VIX3M 倒挂（近月比三个月贵）就再减仓或不开。

问题：V 系看的是标的已经走出来的波动（已实现波动），对"市场开始为近期恐慌付钱、但标的还没怎么动"的阶段反应慢。
期限结构倒挂是这类阶段的标志；现行门槛只对周五流要求 VIX / VIX3M < 1（`strategy.TS_MAX`），周一、周四开的流没有。
S11 在 R1 的 IWM 流上试过按盘中期限结构跳过（逐笔每 1 美元风险的收益），没过；这里是在账户层按减仓、对全部流做，并且叠在 V 系上。

方法（跑之前定，看结果之后不改）：
  比例   M_L 各折与终选的稳健（= V 系的比例），× 1 / 1.5 / 2，尾部上限同 S16。
  定仓   当天新单倍数 = V 系倍数（S21_KIND 的波动估计，缺省 rv20，s20_volest.sizer）× g(t)；
         g = a（若前一交易日收盘 VIX / VIX3M ≥ thr）否则 1；(a, thr) ∈ {(0.5, 1.0), (0, 1.0), (0.5, 0.9), (0, 0.9)}，外加不叠（none）。
  挑选   wf：每折在训练段按 Calmar 在 5 个里挑一个，用到该折测试段；终选在整个选参段上挑。
  评估   同 S18–S20：向前滚动、L 全段、保留段、6 个条件 Calmar、去最好一笔 / 一周。
  进步   同杠杆对 V 系：L 全段 Calmar 更高，且向前滚动连乘不更低、最差一折回撤不更深。
输出 out/s21_{wf,full,pick}.csv。用法（intraday 目录）：THETADATA_TIER=value python -B s21_tsover.py
"""
import os

import polars as pl

import iq
import s20_volest as E

V, B, LS, U = E.V, E.B, E.LS, E.U
KIND = os.environ.get("S21_KIND", "rv20")
OVER = {"none": None, "a.5_t1": (0.5, 1.0), "a0_t1": (0.0, 1.0), "a.5_t.9": (0.5, 0.9), "a0_t.9": (0.0, 0.9)}


def _ts():
    """{t: 前一交易日收盘 VIX / VIX3M}。"""
    v = {r["date"]: r["close"] for r in iq.data.yf_daily("^VIX").iter_rows(named=True)}
    v3 = {r["date"]: r["close"] for r in iq.data.yf_daily("^VIX3M").iter_rows(named=True)}
    days = sorted(set(v) & set(v3))
    return {b: v[a] / v3[a] for a, b in zip(days, days[1:])}


TS = _ts()


def sizer(over, train):
    base = E.sizer(KIND, train)
    if OVER[over] is None:
        return base
    a, thr = OVER[over]
    return lambda t, eq, peak: base(t, eq, peak) * (a if TS.get(t, 0.0) >= thr else 1.0)


def main():
    sp = {f: B.picks("_L")[f"{f}|稳健"]["w"] for f in B.ORDER}
    full_cal, hold_cal = LS["cal_of"](*B.FULL), LS["cal_of"](*LS["HOLD"])
    wf, full, picks = [], [], []
    for k, mode in B.LEV:
        chosen = {}
        for f in B.ORDER:
            w = B.scaled(sp[f], k)
            sc = {o: V.stats(V.run(w, mode, LS["cal_of"](*V.TRAIN[f]), sizer(o, V.TRAIN[f]))[0])["calmar"] for o in OVER}
            chosen[f] = max(OVER, key=lambda x: sc[x])
            picks.append(dict(lev=k, fold=f, pick=chosen[f], **{f"train_{x}": v for x, v in sc.items()}))
        for lab in tuple(OVER) + ("wf",):
            name = f"{lab}×{k:g}"
            g, worst = 1.0, 0.0
            for f in ("F1", "F2", "F3"):
                o = chosen[f] if lab == "wf" else lab
                eq, done, _ = V.run(B.scaled(sp[f], k), mode, LS["cal_of"](*B.FOLDS[f][1]), sizer(o, V.TRAIN[f]))
                s = V.stats(eq)
                wf.append(dict(label=name, fold=f, over=o, n=len(done), **s))
                g, worst = g * (1 + s["ret"]), min(worst, s["dd"])
            o = chosen["FINAL"] if lab == "wf" else lab
            w = B.scaled(sp["FINAL"], k)
            sz = sizer(o, V.TRAIN["FINAL"])
            eq, done, _ = V.run(w, mode, full_cal, sz)
            s = V.stats(eq)
            h = V.stats(V.run(w, mode, hold_cal, sz)[0])
            conds = {f"calmar_{slip:g}_{cap // 1000}k": V.stats(V.run(w, mode, full_cal, sz, slip, cap)[0])["calmar"] for slip, cap in U.CONDS}
            row = dict(label=name, over=o, n=len(done), **s, hold_cagr=h["cagr"], hold_dd=h["dd"], wf_growth=g, wf_worst_dd=worst,
                       **V.robust(w, mode, sz, eq, done), **conds)
            full.append(row)
            cv = list(conds.values())
            print(f"{name:10s} [{o}] L {s['cagr'] * 100:6.1f}% / {s['dd'] * 100:6.1f}%  Calmar {s['calmar']:.2f}  Sharpe {s['sharpe']:.2f}"
                  f"  保留 {h['cagr'] * 100:6.1f}% / {h['dd'] * 100:5.1f}%  滚动 ×{g:.2f} / {worst * 100:.1f}%"
                  f"  去一笔 {row['drop_trade']:.2f} 一周 {row['drop_week']:.2f}  6 条件 {min(cv):.2f}–{max(cv):.2f}  {len(done)} 笔", flush=True)
    out = iq.HERE / "out"
    pl.DataFrame(wf).write_csv(out / "s21_wf.csv")
    pl.DataFrame(full).write_csv(out / "s21_full.csv")
    pl.DataFrame(picks).write_csv(out / "s21_pick.csv")
    print(pl.DataFrame(picks))


if __name__ == "__main__":
    main()
