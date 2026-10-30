"""#97：读 run.py 存下的全段成交（out/runs/<变体>），拆利润与亏损：
  每单位风险的收益 Σ盈亏 / Σ(每组最大亏损 × 组数)（IS / OOS 分开）、权利金留存 Σ盈亏 / Σ权利金、权利金厚度 cw（权利金 / 宽度）、
  胜率、最差 10 笔（盈亏 / 风险）。IWMW 一并列出作对照。输出 out/analysis.md。
用法（在 IB2/ 下）：python -B sellput/explore/xasset_w/analyze.py"""
from __future__ import annotations

import sys
from pathlib import Path

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
import polars as pl  # noqa: E402

from scripts import spec  # noqa: E402
from scripts.engine.result import Result  # noqa: E402
from strategy.iwmw import XGROUPS  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"


def frame(name: str) -> pl.DataFrame:
    t = Result.load(OUT / "runs" / name).trades
    return t.with_columns(credit=-pl.col("open_net") * 100 * pl.col("qty"), riskq=pl.col("risk") * pl.col("qty"),
                          cw=-pl.col("open_net") / (pl.col("risk") / 100 - pl.col("open_net")),
                          oos=pl.col("opened").dt.date() > spec.IS_END)


def row(name: str) -> dict:
    t = frame(name)
    out = dict(name=name, n=t.height)
    if not t.height:
        return out
    for tag, d in (("全", t), ("IS", t.filter(~pl.col("oos"))), ("OOS", t.filter(pl.col("oos")))):
        out[f"ror_{tag}"] = d["pnl"].sum() / d["riskq"].sum() if d.height else None
    out |= dict(keep=t["pnl"].sum() / t["credit"].sum(), cw=t["cw"].median(), win=(t["pnl"] > 0).mean(),
                worst=(t["pnl"] / t["riskq"]).min())
    return out


def worst(name: str, k: int = 10) -> pl.DataFrame:
    t = frame(name).with_columns(ror=(pl.col("pnl") / pl.col("riskq")).round(3))
    return t.sort("pnl").head(k).select(pl.col("opened").dt.date(), pl.col("closed").dt.date(), "qty", "open_net", "close_net",
                                         pl.col("pnl").round(0), "ror", "exit", "legs")


def main():
    names = ["IWMW"] + [n for g in XGROUPS.values() for n in g]
    rows = [row(n) for n in names if (OUT / "runs" / n).exists()]
    f = lambda x: "—" if x is None else f"{x:.1%}"
    lines = ["| 变体 | 成交 | 单位风险收益 全 / IS / OOS | 权利金留存 | cw 中位 | 胜率 | 最差一笔 / 风险 |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        if r["n"] == 0:
            lines.append(f"| {r['name']} | 0 | — | — | — | — | — |")
            continue
        lines.append(f"| {r['name']} | {r['n']} | {f(r['ror_全'])} / {f(r['ror_IS'])} / {f(r['ror_OOS'])} | {f(r['keep'])} | "
                     f"{r['cw']:.2f} | {r['win']:.0%} | {r['worst']:.0%} |")
    md = ["# #97 拆利润与亏损（全段成交）", "", *lines, ""]
    with pl.Config(tbl_rows=20, tbl_width_chars=220, fmt_str_lengths=50, tbl_formatting="MARKDOWN", tbl_hide_dataframe_shape=True,
                   tbl_hide_column_data_types=True):
        for n in [r["name"] for r in rows if r["n"]]:
            md += [f"## {n} 最差 10 笔", "", str(worst(n)), ""]
    (OUT / "analysis.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
