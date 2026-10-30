"""#97 记录 3：只比有周二每周到期的标的（IWM、SPY、QQQ）。同一个 Market 里跑 IWMW 与 SPY、QQQ 的规则本体、照搬拆解，
窗口：共同段（IWM 周二挂牌前的周五 → DATA_END，三者都有周二到期）、它的 IS / OOS 两截、全段；各段从 $25k 重新起步。
每段报 年化 / 回撤 / Calmar / Sharpe / 最差一天，单位风险收益、权利金留存、胜率、最差一笔 / 风险，各流盈亏；
共同段另按硬规矩（gate.judge，含换回 10 天）对 IWMW 判；同跌 3% / 12%（标的自身跌幅）。输出 out/compare.md。
用法（在 IB2/ 下）：python -B sellput/explore/xasset_w/compare.py"""
from __future__ import annotations

import sys
from datetime import timedelta
from pathlib import Path

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
import polars as pl  # noqa: E402

from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.evaluate import gate, stress  # noqa: E402
from scripts.evaluate.metrics import summary  # noqa: E402
from scripts.plugin import registry  # noqa: E402
from strategy.iwmw import TUE  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
NAMES = ("IWMW", "SPYW", "QQQW", "SPYWR", "QQQWR")
A0 = TUE["IWM"] - timedelta(days=4)                     # 2024-04-19：IWM 周二挂牌前的周五
WINDOWS = {"共同段": (A0, spec.DATA_END), "共同段 IS": (A0, spec.IS_END), "共同段 OOS": spec.OOS, "全段": spec.WINDOWS["FULL"]}


def trade_stats(t: pl.DataFrame) -> dict:
    if not t.height:
        return {}
    riskq = t["risk"] * t["qty"]
    credit = -t["open_net"] * 100 * t["qty"]
    return dict(ror=t["pnl"].sum() / riskq.sum(), keep=t["pnl"].sum() / credit.sum(), win=float((t["pnl"] > 0).mean()),
                worst=float((t["pnl"] / riskq).min()), n=t.height)


def by_stream(t: pl.DataFrame) -> str:
    g = (t.with_columns(pl.col("tag").str.split("~").list.first().str.slice(4, 4).alias("s"))
         .group_by("s").agg(pl.col("pnl").sum()).sort("s"))
    return "，".join(f"{s} {p / 1000:+.1f}k" for s, p in g.iter_rows())


def main():
    sts = {n: registry.get(n) for n in NAMES}
    m = load_market(list(sts.values()))
    runs = {(n, w): backtest(st, m, spec.CAPITAL, ab) for n, st in sts.items() for w, ab in WINDOWS.items()}
    md = ["# #97 记录 3：只比有周二每周到期的标的（IWM、SPY、QQQ）", "",
          f"共同段 = {A0} → {spec.DATA_END}（三者都有周二到期）；各段从 $25k 起步。", ""]
    for w in WINDOWS:
        md += [f"## {w}", "", "| 变体 | 年化 / 回撤 / Calmar | Sharpe | 最差一天 | 单位风险收益 | 权利金留存 | 胜率 | 最差一笔 / 风险 | 成交 | 各流盈亏 |",
               "|---|---|---|---|---|---|---|---|---|---|"]
        for n in NAMES:
            r = runs[(n, w)]
            s, ts = summary(r), trade_stats(r.trades)
            md.append(f"| {n} | {s['cagr']:.1%} / {s['maxdd']:.1%} / {s['calmar'] or 0:.2f} | {s['sharpe'] or 0:.2f} | "
                      f"{s['worst_day']:.1%} | {ts.get('ror', 0):.1%} | {ts.get('keep', 0):.0%} | {ts.get('win', 0):.0%} | "
                      f"{ts.get('worst', 0):.0%} | {ts.get('n', 0)} | {by_stream(r.trades)} |")
        md.append("")
    md += ["## 共同段：对 IWMW 按硬规矩（含换回 10 天）", ""]
    for n in NAMES[1:]:
        ok, why = gate.judge(runs[(n, "共同段")], runs[("IWMW", "共同段")])
        md.append(f"- {n}：{'算进步' if ok else '不算进步'}（{why}）")
    md += ["", "## 共同段：同跌情景（标的自身跌幅，周一 / 周四 / 周五收盘在场仓位）", "",
           "| 变体 | 同跌 3% | 同跌 12% |", "|---|---|---|"]
    for n in NAMES:
        tl = stress.same_drop(runs[(n, "共同段")], m.close, drops=(0.03, 0.12))
        md.append(f"| {n} | {tl[0.03]:.0%} | {tl[0.12]:.0%} |")
    yr = {n: runs[(n, "共同段")].equity.with_columns(pl.col("date").dt.year().alias("y")) for n in NAMES}
    md += ["", "## 共同段逐年收益", "", "| 变体 | " + " | ".join(str(y) for y in sorted(yr["IWMW"]["y"].unique())) + " |",
           "|---|" + "---|" * yr["IWMW"]["y"].n_unique()]
    for n in NAMES:
        e = yr[n]
        last = e.group_by("y", maintain_order=True).agg(pl.col("equity").last())
        prev = last["equity"].shift(1).fill_null(float(spec.CAPITAL))
        md.append(f"| {n} | " + " | ".join(f"{x:.1%}" for x in (last["equity"] / prev - 1).to_list()) + " |")
    OUT.mkdir(exist_ok=True)
    (OUT / "compare.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()
