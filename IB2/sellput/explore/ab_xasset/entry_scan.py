"""开仓门槛的长历史预筛：只用 ^RUT / VIX 族真实日线（2006-07 → 2023-05，期权回测从没用过这段），不碰期权损益。

问题：README 旧口径年化更高，是因为 2024-04 前周一→周二"被迫"没开（数据缺口），恰好躲过 2024-02-13。
这不是选择能力；但如果有一个事前可知的信号能挡住这类周，精选开仓确实能提升策略。这里先在长历史上找信号，再拿去期权样本（U 口径）检验。

窗口（开仓日收盘 → 到期日收盘，与流一致；现行门槛照旧先过一遍）
  fri_mon  周五 → 周一（VIX ≤ 30，VIX/VIX3M < 1）       iwm_fri1 / iwm_fri1_w4
  fri_tue  周五 → 周二（同上）                          iwm_fri2
  mon_tue  周一 → 周二（VIX ≤ 30）                      iwm_mon1 / iwm_mon1_w4
  mon_wed  周一 → 周三（VIX ≤ 30，持有期无 FOMC）       iwm_mon2
特征（开仓日收盘可知）：vix、ts = VIX/VIX3M、vix9d/vix、vvix、skew、rut 1 / 5 日涨跌、rut 相对 20 日均线、rv10 / vix、vix 1 / 5 日变化。
门槛形式：特征 > 上 q 分位 或 < 下 q 分位 就不开，q ∈ {10%, 20%}（分位按长历史全段该窗口的开仓日算）。
目标：窗口内 ^RUT 跌 ≥ 2%（事件多，检验力够）与 ≥ 3% 的频率。
事先定的入选条件（两半都要成立，H1 = 2006-07 → 2014-12，H2 = 2015-01 → 2023-05）：
  被挡的那组跌 ≥ 2% 的频率 ≥ 2 × 留下那组，且被挡那组在每半至少有 3 次跌 ≥ 2%。
输出 out/entry_scan.csv（全部格子）。
"""
from __future__ import annotations

from datetime import date

import numpy as np
import polars as pl

import common as C

A, MID, B = date(2006, 7, 1), date(2014, 12, 31), date(2023, 5, 31)
WINDOWS = {"fri_mon": (4, 1, "ts"), "fri_tue": (4, 2, "ts"), "mon_tue": (0, 1, ""), "mon_wed": (0, 2, "fomc")}


def series():
    px = {}
    for s in ("^RUT", "^VIX", "^VIX3M", "^VIX9D", "^VVIX", "^SKEW"):
        d = C.yf_daily(s).sort("date")
        px[s] = dict(zip(d["date"].to_list(), d["close"].to_list()))
    days = sorted(set(px["^RUT"]) & set(px["^VIX"]) & set(px["^VIX3M"]))
    return px, days


def build() -> pl.DataFrame:
    px, days = series()
    rut = np.array([px["^RUT"][d] for d in days])
    vix = np.array([px["^VIX"][d] for d in days])
    lr = np.diff(np.log(rut), prepend=np.nan)
    fomc = C.fomc_days()
    rows = []
    for w, (wd0, h, need) in WINDOWS.items():
        for i in range(25, len(days) - h):
            d0, d1 = days[i], days[i + h]
            if not (A <= d0 <= B) or d0.weekday() != wd0 or (d1 - d0).days != h + 2 * ((wd0 + h) // 5):
                continue
            ts = vix[i] / px["^VIX3M"][d0]
            if vix[i] > 30 or (need == "ts" and ts >= 1) or (need == "fomc" and any(d0 < f <= d1 for f in fomc)):
                continue
            g = lambda s: px[s].get(d0, np.nan)  # noqa: E731
            rows.append(dict(window=w, d0=d0, half="H1" if d0 <= MID else "H2", ret=rut[i + h] / rut[i] - 1,
                             vix=vix[i], ts=ts, v9=g("^VIX9D") / vix[i], vvix=g("^VVIX"), skew=g("^SKEW"),
                             r1=rut[i] / rut[i - 1] - 1, r5=rut[i] / rut[i - 5] - 1, ma20=rut[i] / rut[i - 20:i].mean() - 1,
                             rvv=np.std(lr[i - 9:i + 1]) * np.sqrt(252) * 100 / vix[i],
                             dv1=vix[i] / vix[i - 1] - 1, dv5=vix[i] / vix[i - 5] - 1))
    return pl.DataFrame(rows)


FEATS = ("vix", "ts", "v9", "vvix", "skew", "r1", "r5", "ma20", "rvv", "dv1", "dv5")


def scan(df: pl.DataFrame) -> pl.DataFrame:
    out = []
    for w in WINDOWS:
        x = df.filter(pl.col("window") == w)
        for f in FEATS:
            v = x[f].to_numpy()
            ok = ~np.isnan(v)
            for side in ("hi", "lo"):
                for q in (0.10, 0.20):
                    thr = float(np.quantile(v[ok], 1 - q if side == "hi" else q))
                    block = (v > thr) if side == "hi" else (v < thr)
                    row = dict(window=w, feat=f, side=side, q=q, thr=thr)
                    for hf in ("H1", "H2", "ALL"):
                        m = ok & ((x["half"].to_numpy() == hf) if hf != "ALL" else True)
                        r = x["ret"].to_numpy()
                        for k, lim in (("d2", -0.02), ("d3", -0.03)):
                            hit = r <= lim
                            nb, nk = (m & block).sum(), (m & ~block).sum()
                            eb, ek = (hit & m & block).sum(), (hit & m & ~block).sum()
                            row[f"{hf}_{k}_blk"] = int(eb)
                            row[f"{hf}_{k}_rr"] = (eb / nb) / (ek / nk) if nb and nk and ek else np.inf if eb else 0.0
                        row[f"{hf}_n_blk"] = int((m & block).sum())
                    row["pass"] = bool(all(row[f"{hf}_d2_rr"] >= 2 and row[f"{hf}_d2_blk"] >= 3 for hf in ("H1", "H2")))
                    out.append(row)
    return pl.DataFrame(out)


def main():
    df = build()
    df.write_parquet(C.OUT / "entry_scan_days.parquet")
    s = scan(df)
    s.write_csv(C.OUT / "entry_scan.csv")
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(260)
    print(df.group_by("window", "half").agg(pl.len(), (pl.col("ret") <= -0.02).sum().alias("d2"), (pl.col("ret") <= -0.03).sum().alias("d3")).sort("window", "half"))
    print(s.filter(pl.col("pass")).select("window", "feat", "side", "q", pl.col("thr").round(4), "ALL_n_blk",
                                         *[pl.col(f"{h}_d2_rr").round(2) for h in ("H1", "H2", "ALL")],
                                         *[pl.col(f"{h}_d3_rr").round(2) for h in ("H1", "H2", "ALL")], "ALL_d2_blk", "ALL_d3_blk"))


if __name__ == "__main__":
    main()
