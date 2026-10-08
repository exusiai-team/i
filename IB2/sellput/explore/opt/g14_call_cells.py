"""G14：call 价差 / put 价差逐笔格子（持有到期，VIX ≤ 30，slip 0.5）。每格：笔数、mean ror、t、P0 / DEV / REP 均值、最差、亏损比例。
稳健格子 = P0、DEV 均值都 > 0 且 IS t > 2（只用 IS 判定；REP 只看不选）。输出 out/g14_cells.parquet。"""
from __future__ import annotations

import pickle
from datetime import date

import numpy as np
import polars as pl

from g_lib import OUT, panel, vix_ok

P0_END, CUT = date(2023, 12, 31), date(2025, 9, 24)


def seg(t):
    return "P0" if t <= P0_END else ("DEV" if t <= CUT else "REP")


def ror(p, slip=0.5):
    cost0 = p["m"][0] + slip * p["h"][0]
    if cost0 >= 0:
        return None
    risk = abs(p["Ks"] - p["Kl"]) * 100 + cost0
    return (p["final"] - cost0 - p["fee"]) / risk


def cells(rows, sym, right):
    by = {}
    for p in rows:
        if p["H"] not in (1, 2, 3, 5) or not vix_ok(p["t0"]):
            continue
        r = ror(p)
        if r is not None:
            by.setdefault((p["wd"], p["H"], p["delta"], p["width"]), []).append((seg(p["t0"]), r))
    out = []
    for (wd, H, dl, w), v in by.items():
        s = np.array([x[0] for x in v]); r = np.array([x[1] for x in v])
        isr = r[s != "REP"]
        row = dict(sym=sym, right=right, wd=wd, H=H, delta=dl, width=w, n=len(r), mean=r.mean(), worst=r.min(), lose=(r < 0).mean(),
                   t_is=isr.mean() / isr.std(ddof=1) * np.sqrt(len(isr)) if len(isr) > 5 and isr.std() > 0 else np.nan)
        for sg in ("P0", "DEV", "REP"):
            x = r[s == sg]
            row[sg] = x.mean() if len(x) else np.nan
            row[sg + "_n"] = len(x)
        out.append(row)
    return out


if __name__ == "__main__":
    allc = []
    for sym in ("IWM", "SPY", "QQQ"):
        allc += cells(pickle.loads((OUT / f"g13_{sym}.pkl").read_bytes()), sym, "C")
    for sym in ("IWM", "SPY"):
        rows = [p for d in panel(sym).values() for p in d.values()]
        allc += cells(rows, sym, "P")
    c = pl.DataFrame(allc)
    c.write_parquet(OUT / "g14_cells.parquet")
    robust = c.filter((pl.col("P0") > 0) & (pl.col("DEV") > 0) & (pl.col("t_is") > 2) & (pl.col("P0_n") >= 10))
    with pl.Config(tbl_rows=120, tbl_width_chars=220, float_precision=4):
        print("== 按 标的 × 方向 × 开仓星期 × H 汇总：稳健格子数 / 格子数，稳健格子里 mean ror 中位数")
        g = c.group_by("sym", "right", "wd", "H").agg(pl.len().alias("格子"), pl.col("mean").median().alias("全部格子mean中位"))
        rg = robust.group_by("sym", "right", "wd", "H").agg(pl.len().alias("稳健"), pl.col("mean").median().alias("稳健mean中位"),
                                                             pl.col("REP").median().alias("稳健REP中位"))
        print(g.join(rg, on=["sym", "right", "wd", "H"], how="left").sort("sym", "right", "wd", "H"))
        print("\n== call 侧稳健格子（按 IS t 排序，前 40）")
        print(robust.filter(pl.col("right") == "C").sort("t_is", descending=True).head(40)
              .select("sym", "wd", "H", "delta", "width", "n", "mean", "P0", "DEV", "REP", "t_is", "worst", "lose"))
