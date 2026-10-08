"""G15：EEM / SLV / XLE / GLD / TLT 的 put 价差有没有周末（或其它星期几）效应，能不能给 IWM 周末流做分散。

每格（开仓星期 × H × Δ × 宽度，VIX ≤ 30，slip 0.5）两种出场：持有到期；周五开的 H ≥ 2 在周一收盘平（k = 1）。
稳健 = P0、DEV 均值都 > 0 且 IS t > 2。对稳健格子算它与 iwm_fri1 同一周末 ror 的相关系数（重叠周末）。"""
from __future__ import annotations

from datetime import date

import numpy as np
import polars as pl

from g_lib import panel, vix_ok

P0_END, CUT = date(2023, 12, 31), date(2025, 9, 24)
seg = lambda t: "P0" if t <= P0_END else ("DEV" if t <= CUT else "REP")


def ror_hold(p, slip=0.5):
    c0 = p["m"][0] + slip * p["h"][0]
    if c0 >= 0:
        return None
    return (p["final"] - c0 - p["fee"]) / ((p["Ks"] - p["Kl"]) * 100 + c0)


def ror_k1(p, slip=0.5):
    c0 = p["m"][0] + slip * p["h"][0]
    if c0 >= 0 or len(p["m"]) < 2:
        return None
    return (p["m"][1] - slip * p["h"][1] - c0 - 2 * p["fee"]) / ((p["Ks"] - p["Kl"]) * 100 + c0)


iwm = {t: ror_hold(p) for t, p in panel("IWM")[(4, 1, 0.20, 0.08)].items()}
rows = []
for sym in ("EEM", "SLV", "XLE", "GLD", "TLT"):
    for (wd, H, dl, w), d in panel(sym).items():
        for ex, f in (("hold", ror_hold), ("mon_close", ror_k1)):
            if ex == "mon_close" and not (wd == 4 and H >= 2):
                continue
            v = [(t, seg(t), f(p)) for t, p in d.items() if vix_ok(t)]
            v = [x for x in v if x[2] is not None]
            if len(v) < 30:
                continue
            r = np.array([x[2] for x in v]); s = np.array([x[1] for x in v])
            isr = r[s != "REP"]
            corr = np.nan
            if wd == 4:
                pairs = [(x[2], iwm[x[0]]) for x in v if x[0] in iwm and iwm[x[0]] is not None]
                if len(pairs) > 20:
                    a = np.array(pairs); corr = np.corrcoef(a[:, 0], a[:, 1])[0, 1]
            rows.append(dict(sym=sym, wd=wd, H=H, delta=dl, width=w, exit=ex, n=len(r), mean=r.mean(), worst=r.min(),
                             P0=r[s == "P0"].mean() if (s == "P0").any() else np.nan, DEV=r[s == "DEV"].mean(),
                             REP=r[s == "REP"].mean() if (s == "REP").any() else np.nan,
                             t_is=isr.mean() / isr.std(ddof=1) * np.sqrt(len(isr)) if isr.std() > 0 else np.nan, corr_iwm=corr))
c = pl.DataFrame(rows)
c.write_parquet("out/g15_etf.parquet")
with pl.Config(tbl_rows=80, tbl_width_chars=220, float_precision=4):
    print("== 每个标的 × 星期 × 出场：格子数、mean 中位数、稳健格子数")
    rb = (pl.col("P0") > 0) & (pl.col("DEV") > 0) & (pl.col("t_is") > 2)
    print(c.group_by("sym", "wd", "exit").agg(pl.len().alias("格子"), pl.col("mean").median().alias("mean中位"), rb.sum().alias("稳健"),
                                              pl.col("REP").median().alias("REP中位")).sort("sym", "wd", "exit"))
    print("\n== 稳健格子")
    print(c.filter(rb).sort("t_is", descending=True).head(30))
