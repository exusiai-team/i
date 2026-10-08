"""G03：平仓门槛逐笔比较——所有 ≥ 2 天持有的格子（IWM/SPY × 开仓星期 × H × Δ × 宽度），VIX ≤ 30 才开，slip 0.5。

每笔在第 k 个收盘（1 ≤ k < H）按规则决定平或拿；平仓收入 = mid − 0.5 × 半价差，再扣佣金；拿到到期 = 结算内在价值。
ror = 盈亏 / 开仓最大亏损。按格子先求均值，再在格子间汇总（每个格子等权），P0 / DEV / REP 分开。
第二部分回答"赚到 x% 以后还拿不拿"：第一次赚到 x% 的那个收盘，继续拿到期比当场平多赚多少（按剩余交易日分组）。
输出 out/g03_cells.parquet、out/g03_hold_value.parquet。
"""
from __future__ import annotations

from datetime import date

import numpy as np
import polars as pl

from g_lib import OUT, panel, vix_ok

SLIP = 0.5
P0_END, CUT = date(2023, 12, 31), date(2025, 9, 24)


def seg(t):
    return "P0" if t <= P0_END else ("DEV" if t <= CUT else "REP")


def arrays(p):
    m, h = p["m"], p["h"]
    cost0 = m[0] + SLIP * h[0]
    credit = -cost0
    W = (p["Ks"] - p["Kl"]) * 100
    close = m - SLIP * h
    tl = p["tl"].astype(float)
    sd = p["iv"] * np.sqrt(np.maximum(tl, 1) / 252)
    z = np.log(p["F"] / p["Ks"]) / np.where(sd > 0, sd, np.nan)
    return dict(cost0=cost0, credit=credit, W=W, close=close, gain=(close - cost0) / credit, tl=tl, z=z, dS=p["dS"],
                elapsed=np.arange(len(m)) / p["H"], rr=-close / np.maximum(W + close, 1e-9))


RULES = {"hold": None}
for x in (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9):
    RULES[f"tp{int(x*100)}"] = (lambda x: lambda a: a["gain"] >= x)(x)
for y in (1.0, 2.0):
    RULES[f"sl{int(y*100)}"] = (lambda y: lambda a: a["gain"] <= -y)(y)
for d in (0.5, 0.6):
    RULES[f"d{int(d*100)}"] = (lambda d: lambda a: a["dS"] >= d)(d)
for z0 in (0.5, 1.0):
    RULES[f"z<{z0}"] = (lambda z0: lambda a: a["z"] < z0)(z0)
for r in (0.02, 0.05, 0.10):
    RULES[f"rr{int(r*100)}"] = (lambda r: lambda a: a["rr"] <= r)(r)
for dd in (0.2, 0.3, 0.4):
    RULES[f"ahead{int(dd*100)}"] = (lambda dd: lambda a: a["gain"] - a["elapsed"] >= dd)(dd)
for x in (0.5, 0.7, 0.8):
    # 用户的直觉：还有好几天时赚够就平；只剩最后 1 天且离行权价远（z ≥ 1）就拿到期，近了就平
    RULES[f"tp{int(x*100)}|last"] = (lambda x: lambda a: ((a["gain"] >= x) & (a["tl"] >= 2)) | ((a["tl"] == 1) & ~(a["z"] >= 1.0)))(x)
    RULES[f"tp{int(x*100)}+z<0.5"] = (lambda x: lambda a: (a["gain"] >= x) | (a["z"] < 0.5))(x)
    RULES[f"tp{int(x*100)}+sl200"] = (lambda x: lambda a: (a["gain"] >= x) | (a["gain"] <= -2.0))(x)


def outcome(p, a, rule):
    """返回 (ror, 持有交易日)。"""
    n = len(p["m"])
    risk = a["W"] + a["cost0"]
    fee = p["fee"]
    if rule is not None and n > 1:
        hit = np.asarray(rule(a), bool)[1:n]
        if hit.any():
            k = int(np.argmax(hit)) + 1
            return (a["close"][k] - a["cost0"] - 2 * fee) / risk, k
    return (p["final"] - a["cost0"] - fee) / risk, p["H"]


def main():
    cells, hv = [], []
    for sym in ("IWM", "SPY"):
        for key, trades in panel(sym).items():
            wd, H, dl, w = key
            if H < 2:
                continue
            res = {r: [] for r in RULES}
            for t0, p in trades.items():
                if not vix_ok(t0):
                    continue
                a = arrays(p)
                if a["cost0"] >= 0:
                    continue
                s = seg(t0)
                for r, f in RULES.items():
                    ror, k = outcome(p, a, f)
                    res[r].append((s, ror, k))
                # 第一次赚到 x% 的收盘：继续拿到期 vs 当场平（都按开仓最大亏损归一）
                risk = a["W"] + a["cost0"]
                for x in (0.5, 0.7, 0.8, 0.9):
                    hit = np.where(a["gain"][1:] >= x)[0]
                    if len(hit):
                        k = int(hit[0]) + 1
                        adv = (p["final"] - (a["close"][k] - p["fee"])) / risk
                        hv.append((sym, wd, H, dl, w, s, x, int(a["tl"][k]), float(a["z"][k]), adv))
            for r, v in res.items():
                if not v:
                    continue
                d = pl.DataFrame(v, schema=["seg", "ror", "k"], orient="row")
                row = dict(sym=sym, wd=wd, H=H, delta=dl, width=w, rule=r, n=d.height,
                           mean=d["ror"].mean(), worst=d["ror"].min(), hold=d["k"].mean())
                for sg in ("P0", "DEV", "REP"):
                    x = d.filter(pl.col("seg") == sg)["ror"]
                    row[sg] = x.mean() if x.len() else np.nan
                    row[sg + "_n"] = x.len()
                cells.append(row)
    c = pl.DataFrame(cells)
    c.write_parquet(OUT / "g03_cells.parquet")
    h = pl.DataFrame(hv, schema=["sym", "wd", "H", "delta", "width", "seg", "x", "tl", "z", "adv"], orient="row")
    h.write_parquet(OUT / "g03_hold_value.parquet")

    # 汇总 1：每条规则相对"持有到期"的改善（逐格子差值，再在格子间取中位数 / 胜率）；只看 IS 段都 ≥ 20 笔的格子
    base = c.filter(pl.col("rule") == "hold").select("sym", "wd", "H", "delta", "width", pl.col("P0").alias("b0"),
                                                      pl.col("DEV").alias("b1"), pl.col("REP").alias("b2"))
    j = c.join(base, on=["sym", "wd", "H", "delta", "width"]).filter((pl.col("P0_n") >= 15) & (pl.col("DEV_n") >= 40))
    j = j.with_columns((pl.col("P0") - pl.col("b0")).alias("d0"), (pl.col("DEV") - pl.col("b1")).alias("d1"),
                       (pl.col("REP") - pl.col("b2")).alias("d2"))
    summ = (j.group_by("sym", "rule").agg(pl.len().alias("cells"), pl.col("d0").median().alias("ΔP0"), pl.col("d1").median().alias("ΔDEV"),
                                          ((pl.col("d0") > 0) & (pl.col("d1") > 0)).mean().alias("两段都好"),
                                          pl.col("d2").median().alias("ΔREP"), pl.col("hold").mean().alias("持有天"))
            .sort("sym", "ΔDEV", descending=[False, True]))
    with pl.Config(tbl_rows=80, tbl_width_chars=200, float_precision=4):
        print("== 各规则相对持有到期的 mean ror 改善（格子中位数；两段都好 = P0、DEV 都改善的格子比例）")
        print(summ)
        print("\n== 第一次赚到 x% 时，继续拿到期比当场平多赚多少（ror，IS 段，按剩余交易日）")
        hh = h.filter(pl.col("seg") != "REP").with_columns(pl.col("tl").clip(1, 6).alias("tl"))
        print(hh.group_by("sym", "x", "tl").agg(pl.len().alias("n"), pl.col("adv").mean().alias("拿的均值"),
                                                pl.col("adv").quantile(0.01).alias("拿的1%分位"), (pl.col("adv") < -0.2).mean().alias("拿后再亏>20%ML"))
              .sort("sym", "x", "tl"))


if __name__ == "__main__":
    main()
