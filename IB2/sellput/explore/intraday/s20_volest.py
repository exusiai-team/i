"""S20：V 系的波动估计换一种（窗口长短、取快慢两者较大、EWMA），并按向前滚动在训练段挑，看能否比固定 20 日更好。

问题：V 系（S18）用 IWM、SPY 20 日已实现波动的平均。20 日对 2022 年那种逐渐升温的熊市够用，但对 2024-08、2025-04 这种
从平静里突然爆出来的冲击反应慢（冲击后的一两周倍数还是 1 以上）；60 日更稳但更迟钝。没比过就不知道 20 日是不是碰巧合适。

方法（跑之前定，看结果之后不改）：
  比例   S20_PICKS（缺省 "_L" = M_L，即 V 系的比例；S19 在选档里带定仓重选的 M_LV 没赢，"+ivol_L" 只作核对）各折与终选的稳健，
         × 1 / 1.5 / 2，尾部上限同 S16。
  估计   X(t) 只用开仓日前一交易日收盘及以前；IWM、SPY 各算一个再取平均，年化 √252：
           rv10 / rv20 / rv60   最近 10 / 20 / 60 个对数收益的标准差
           fast                 max(rv5, rv20)（冲击后立刻降仓，平静时同 rv20）
           ewma                 RiskMetrics λ = 0.94 的 EWMA 方差开方（从 2015 年起递推）
         倍数 clip(τ / X, 0.5, 1.5)，τ = 训练段 X 的中位数（每种估计各自算）。
  挑选   wf：每折在训练段（从 $25k 起）按 Calmar 挑一种估计，用到该折测试段；终选在整个选参段上挑。
  评估   同 S18 / S19：向前滚动、L 全段、保留段、6 个条件 Calmar、同跌、去最好一笔 / 一周。
  进步   同杠杆对 V 系（rv20 那一行）：L 全段 Calmar 更高，且向前滚动连乘不更低、最差一折回撤不更深。
输出 out/s20_{wf,full,pick}.csv。用法（intraday 目录）：THETADATA_TIER=value python -B s20_volest.py
"""
import math
import os
from datetime import date

import numpy as np
import polars as pl

import iq
import s18_invvol as V

B, LS, U = V.B, V.LS, V.U
TAG = os.environ.get("S20_PICKS", "_L")
KINDS = ("rv10", "rv20", "rv60", "fast", "ewma")
BAND = (0.5, 1.5)


def _lr(sym):
    d = iq.data.yf_daily(sym).sort("date")
    ds, c = d["date"].to_list(), np.log(np.array(d["close"].to_list(), dtype=float))
    return ds, np.diff(c)            # lr[i] = ds[i + 1] 收盘的收益


def _series():
    """{kind: {t: X}}，X 只用 t 前一交易日收盘及以前。"""
    per = {k: {} for k in KINDS}
    for sym in ("IWM", "SPY"):
        ds, lr = _lr(sym)
        var, lam = None, 0.94
        for i in range(61, len(ds)):
            past = lr[:i - 1]        # 到 ds[i - 1] 收盘为止的收益
            sd = {n: float(np.std(past[-n:], ddof=1) * math.sqrt(252)) for n in (5, 10, 20, 60)}
            if ds[i] >= date(2015, 1, 1):
                r = past[-1]
                var = r * r if var is None else lam * var + (1 - lam) * r * r
            x = dict(rv10=sd[10], rv20=sd[20], rv60=sd[60], fast=max(sd[5], sd[20]),
                     ewma=None if var is None or ds[i] < date(2015, 4, 1) else math.sqrt(var * 252))
            for k, v in x.items():
                if v is not None:
                    per[k].setdefault(ds[i], []).append(v)
    return {k: {t: sum(v) / 2 for t, v in d.items() if len(v) == 2} for k, d in per.items()}


X = _series()


def sizer(kind, train):
    xs = X[kind]
    tau = float(np.median([v for t, v in xs.items() if train[0] <= t <= train[1]]))
    lo, hi = BAND
    return lambda t, eq, peak: min(max(tau / xs[t], lo), hi) if t in xs else 1.0


def main():
    sp = {f: B.picks(TAG)[f"{f}|稳健"]["w"] for f in B.ORDER}
    full_cal, hold_cal = LS["cal_of"](*B.FULL), LS["cal_of"](*LS["HOLD"])
    wf, full, picks = [], [], []
    for k, mode in B.LEV:
        # 每折、终选在训练段按 Calmar 挑估计
        chosen = {}
        for f in B.ORDER:
            w = B.scaled(sp[f], k)
            sc = {kind: V.stats(V.run(w, mode, LS["cal_of"](*V.TRAIN[f]), sizer(kind, V.TRAIN[f]))[0])["calmar"] for kind in KINDS}
            chosen[f] = max(KINDS, key=lambda x: sc[x])
            picks.append(dict(lev=k, fold=f, pick=chosen[f], **{f"train_{x}": v for x, v in sc.items()}))
        for lab in KINDS + ("wf",):
            name = f"{lab}×{k:g}"
            g, worst = 1.0, 0.0
            for f in ("F1", "F2", "F3"):
                kind = chosen[f] if lab == "wf" else lab
                eq, done, _ = V.run(B.scaled(sp[f], k), mode, LS["cal_of"](*B.FOLDS[f][1]), sizer(kind, V.TRAIN[f]))
                s = V.stats(eq)
                wf.append(dict(label=name, fold=f, kind=kind, n=len(done), **s))
                g, worst = g * (1 + s["ret"]), min(worst, s["dd"])
            kind = chosen["FINAL"] if lab == "wf" else lab
            w = B.scaled(sp["FINAL"], k)
            sz = sizer(kind, V.TRAIN["FINAL"])
            eq, done, _ = V.run(w, mode, full_cal, sz)
            s = V.stats(eq)
            h = V.stats(V.run(w, mode, hold_cal, sz)[0])
            conds = {f"calmar_{slip:g}_{cap // 1000}k": V.stats(V.run(w, mode, full_cal, sz, slip, cap)[0])["calmar"] for slip, cap in U.CONDS}
            row = dict(label=name, kind=kind, n=len(done), **s, hold_cagr=h["cagr"], hold_dd=h["dd"], wf_growth=g, wf_worst_dd=worst,
                       **V.robust(w, mode, sz, eq, done), **conds)
            full.append(row)
            cv = list(conds.values())
            print(f"{name:8s} [{kind}] L {s['cagr'] * 100:6.1f}% / {s['dd'] * 100:6.1f}%  Calmar {s['calmar']:.2f}  Sharpe {s['sharpe']:.2f}"
                  f"  保留 {h['cagr'] * 100:6.1f}% / {h['dd'] * 100:5.1f}%  滚动 ×{g:.2f} / {worst * 100:.1f}%"
                  f"  去一笔 {row['drop_trade']:.2f} 一周 {row['drop_week']:.2f}  6 条件 {min(cv):.2f}–{max(cv):.2f}  {len(done)} 笔", flush=True)
    out = iq.HERE / "out"
    pl.DataFrame(wf).write_csv(out / "s20_wf.csv")
    pl.DataFrame(full).write_csv(out / "s20_full.csv")
    pl.DataFrame(picks).write_csv(out / "s20_pick.csv")
    print(pl.DataFrame(picks))


if __name__ == "__main__":
    main()
