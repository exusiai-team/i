"""G18：A/B 是不是特调——四个检验，都不重新选参数。

1. 安慰剂 + 跨标的：A 的结构（0.20Δ / 宽 8%，1 天到期，VIX ≤ 30，周五加 ts < 1）原样放到 IWM / SPY / QQQ 的每个开仓星期。
   如果收益来自"周末 / 周一"这个日历机制而不是参数，应该是：三个标的的周五、周一都为正，周二到周四≈ 0。
2. 参数邻域：周五 / 周一 1 天流在 Δ × 宽度 全网格上的分布（多少格子为正、t 值），而不是只看选中的那一格。
3. 迁移组合：A 的规则、比例、倍数原样，把 IWM 换成 SPY、QQQ，或三者各 1/3。
4. 机制：期权隐含方差 / 实现方差，按持有区间（周末 vs 平日）比较。隐含 = 短腿 IV² × 日历年化时间（chain.py 的 T），
   实现 = (结算 / 开仓远期 − 1)²。周末隐含 / 实现明显高于平日 = 市场把周末当成比实际更多的方差来定价。
"""
from __future__ import annotations

from datetime import date

import numpy as np
import polars as pl

from final import _sig
from g_lib import fmt, panel, report, simulate, stream_trades, vix_ok

P0_END, CUT = date(2023, 12, 31), date(2025, 9, 24)
seg = lambda t: "P0" if t <= P0_END else ("DEV" if t <= CUT else "REP")
WD = ["周一", "周二", "周三", "周四", "周五"]


def gate(t0):
    return t0.weekday() != 4 or _sig()[t0]["ts"] < 1.0


def rors(sym, wd, H, dl, w):
    out = []
    for t0, p in panel(sym).get((wd, H, dl, w), {}).items():
        if not vix_ok(t0) or not gate(t0):
            continue
        c0 = p["m"][0] + 0.5 * p["h"][0]
        if c0 >= 0:
            continue
        out.append((t0, (p["final"] - c0 - p["fee"]) / ((p["Ks"] - p["Kl"]) * 100 + c0)))
    return out


def summarize(v):
    r = np.array([x[1] for x in v])
    s = np.array([seg(x[0]) for x in v])
    if len(r) < 10:
        return None
    t = r.mean() / r.std(ddof=1) * np.sqrt(len(r)) if r.std() > 0 else np.nan
    return dict(n=len(r), mean=r.mean(), t=t, win=(r > 0).mean(), worst=r.min(),
                **{k: (r[s == k].mean() if (s == k).any() else np.nan) for k in ("P0", "DEV", "REP")})


if __name__ == "__main__":
    pl.Config.set_tbl_rows(80); pl.Config.set_tbl_width_chars(200); pl.Config.set_float_precision(4)

    print("== 1. 安慰剂 + 跨标的：0.20Δ / 宽 8%，1 天到期（周五 = 周五→周一）")
    rows = []
    for sym in ("IWM", "SPY", "QQQ"):
        for wd in range(5):
            s = summarize(rors(sym, wd, 1, 0.20, 0.08))
            if s:
                rows.append(dict(sym=sym, 开仓=WD[wd], **s))
    print(pl.DataFrame(rows))

    print("\n== 2. 参数邻域：周五 / 周一 1 天流，Δ × 宽度 全网格")
    rows = []
    for sym in ("IWM", "SPY", "QQQ"):
        for wd in (4, 0):
            cells = [summarize(rors(sym, wd, 1, dl, w)) for (wdd, H, dl, w) in panel(sym) if wdd == wd and H == 1]
            cells = [c for c in cells if c]
            m = np.array([c["mean"] for c in cells]); t = np.array([c["t"] for c in cells])
            rep = np.array([c["REP"] for c in cells if c["REP"] == c["REP"]])
            rows.append(dict(sym=sym, 开仓=WD[wd], 格子=len(cells), 为正=(m > 0).mean(), t大于2=(t > 2).mean(),
                             mean中位=np.median(m), REP为正=(rep > 0).mean() if len(rep) else np.nan))
    print(pl.DataFrame(rows))

    print("\n== 3. 迁移组合：A 的规则 / 比例 / 倍数原样（×1.10），IWM 换成别的标的（$25k 整数张；QQQ 数据只到 2026-04）")
    base = {"fri1": (4, 1, 0.20, 0.08, 0.792), "mon1": (0, 1, 0.20, 0.08, 0.858), "mon2": (0, 2, 0.20, 0.02, 0.11)}
    thu6 = (stream_trades("SPY", 3, 6, 0.30, 0.02, lambda s: s["gain"] >= 0.3), 0.022)
    for label, syms in (("IWM（= A，不含 FOMC 规则）", {"IWM": 1.0}), ("SPY", {"SPY": 1.0}), ("QQQ", {"QQQ": 1.0}),
                        ("IWM / SPY / QQQ 各 1/3", {"IWM": 1 / 3, "SPY": 1 / 3, "QQQ": 1 / 3})):
        st = {}
        for sym, share in syms.items():
            for n, (wd, H, dl, w, rf) in base.items():
                ent = (lambda t0, p: gate(t0)) if wd == 4 else None
                st[f"{sym}_{n}"] = (stream_trades(sym, wd, H, dl, w, None, 0.5, ent), rf * share)
        st["spy_thu6"] = thu6
        print(f"   {label:26s} {fmt(report(simulate(st)[0]))}")

    print("\n== 4. 机制：隐含方差 / 实现方差（0.20Δ 短腿 IV，1 天到期，VIX ≤ 30）")
    rows = []
    for sym in ("IWM", "SPY", "QQQ"):
        for wd in range(5):
            imp, rea = [], []
            for t0, p in panel(sym).get((wd, 1, 0.20, 0.08), {}).items():
                if not vix_ok(t0) or not np.isfinite(p["iv"][0]):
                    continue
                T = (p["E"] - t0).days / 365
                imp.append(p["iv"][0] ** 2 * T)
                rea.append((p["S"] / p["F"][0] - 1) ** 2)
            if imp:
                rows.append(dict(sym=sym, 开仓=WD[wd], n=len(imp), 隐含比实现=np.mean(imp) / np.mean(rea),
                                 隐含年化波动=np.sqrt(np.mean(imp) / np.mean([(p["E"] - t0).days / 365 for t0, p in panel(sym)[(wd, 1, 0.20, 0.08)].items()])),
                                 实现日波动=np.sqrt(np.mean(rea))))
    print(pl.DataFrame(rows))
