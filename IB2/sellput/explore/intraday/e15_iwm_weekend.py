"""E15：IWM 周五→周二周末溢价的稳定性（issue #41 记录 18，只报不判）。

E14：VS15 的收益 75%–90% 来自 iwm_fri2_d25_w2。这里看它本身与邻格是否稳定：s12_resel 的 IWM 13:30 成交表里
周五开、持有 2 天（周二到期）的全部格（Δ × 宽），过开仓门槛（union），按半年统计逐笔 rr（每 1 美元风险的收益）的均值、SR、亏损率、最坏。
同时列 RUTW 补位（挂牌前）与 IWM 真实周二到期（2024-04 起）两段。成交是现行出场（持有到期，表里的停损对 2 天流不触发于开仓日之后的唯一收盘之外）。
输出 out/e15_cells.csv（格 × 半年）、out/e15_summary.csv（格 × 段）。
用法（intraday 目录）：THETADATA_TIER=value python -B e15_iwm_weekend.py
"""
from datetime import date

import polars as pl

import isim as I
import s12_resel as S12
import s7_tiers as T

W = I.C.W
LIST = date(2024, 4, 15)


def main():
    tab = S12.table()
    rows = []
    for (key, slip), m in tab.items():
        wd, H, d, w = key
        if wd != 4 or H != 2 or slip != 0.5 or not m:
            continue
        for t0, (tr, F0) in m.items():
            if not T.gate_ok(key, t0, tr.legs[0].exp, "union"):
                continue
            rows.append(dict(delta=d, width=w, t0=t0, half=f"{t0.year}H{1 if t0.month <= 6 else 2}",
                             seg="IS" if t0 <= W.IS_END else "OOS+FWD", listed=t0 >= LIST,
                             rutw="rutw" in str(tr.info.get("stream", "")), rr=tr.total / tr.risk))
    df = pl.DataFrame(rows)
    agg = dict(n=pl.len(), rr=pl.col("rr").mean(), sr=pl.col("rr").mean() / pl.col("rr").std(), loss=(pl.col("rr") < 0).mean(),
               worst=pl.col("rr").min())
    c = df.group_by("delta", "width", "half").agg(**agg).sort("delta", "width", "half")
    s = df.group_by("delta", "width", "listed").agg(**agg).sort("delta", "width", "listed")
    c.write_csv(I.OUT / "e15_cells.csv")
    s.write_csv(I.OUT / "e15_summary.csv")
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    print(s.with_columns(pl.col(pl.Float64).round(4)))
    print(c.filter((pl.col("delta") == 0.25) & (pl.col("width") == 0.02)).with_columns(pl.col(pl.Float64).round(4)))
    print(c.filter(pl.col("half") >= "2024H1").pivot(on="half", index=["delta", "width"], values="sr").with_columns(pl.col(pl.Float64).round(2)))


if __name__ == "__main__":
    main()
