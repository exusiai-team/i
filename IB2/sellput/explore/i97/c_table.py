"""#97 记录 17：风险上限 c 的完整选择表（用户要求"给出更多的选择"），IWMW 与 IWMWG60 各一张，c = 0.05 … 1.0。
c 是尾部预算上限（cap_table）：IWM 同跌 x% 时，在场仓位的到期亏损 ≤ c × min(1, √(x / 12%)) × 权益。每一档报：
  - 周五单的在场最大亏损（价差全亏时）占权益的中位：一个周末最多押上多少；
  - 同跌 3% / 12% 的在场亏损（IS，stress.same_drop，与 evaluate 同口径）；
  - 2022 真实压力：替身流（挂牌前周五 → 周一，记录 8）全段跑一遍，2022-06-10 周末、替身段最差一周；
  - 2022-01-03 → DATA_END 的年化 / 回撤 / Calmar 与逐年（同一条替身流净值上截取，按比例与 $25k 起步相同）；
  - 挂牌起（2024-04-19 →）$25k 的年化 / 回撤 / Calmar（与记录 8 / 15 同口径）。
在 IB2/ 下运行：python -B sellput/explore/i97/c_table.py，输出 logs/c_table.log 与 logs/c_table.parquet。"""
import sys
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))

from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.evaluate import stress  # noqa: E402
from scripts.evaluate.metrics import summary  # noqa: E402
from scripts.plugin.weekday import LISTED, WeekdaySpreads  # noqa: E402
from strategy.iwmw import VARIANTS  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
from risk_cap import weekend, worst_week  # noqa: E402

LOGS = Path(__file__).parent / "logs"
START = LISTED[1] - timedelta(days=4)
PRE = (LISTED[0], START - timedelta(days=1))
Y0 = date(2022, 1, 3)
CS = (0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50, 0.60, 0.70, 0.80, 1.00)
ALT = {"iwm_fri2_d25_w2": "iwm_fri1_d25_w2"}
BASES = ("IWMW", "IWMWG60")
FRI = ("iwm_fri2_d25_w2", "iwm_fri1_d25_w2")


class Sweep(WeekdaySpreads):
    VARIANTS = {f"{b}|{c}|{a}": replace(VARIANTS[b], cap_c=c, alt=ALT if a else None) for b in BASES for c in CS for a in (0, 1)}


def slice_stats(eq: pl.DataFrame, a: date) -> tuple[dict, dict]:
    """同一条净值从 a 起截取（按比例，等同 $25k 从 a 起步）：年化、回撤、Calmar 与逐年收益。"""
    prev = eq.filter(pl.col("date") < a)["equity"]
    e0 = float(prev[-1]) if prev.len() else float(spec.CAPITAL)
    x = eq.filter(pl.col("date") >= a)
    v = np.concatenate([[e0], x["equity"].to_numpy()])
    yrs = (x["date"][-1] - a).days / 365.25
    cagr = (v[-1] / v[0]) ** (1 / yrs) - 1
    dd = float(np.min(v / np.maximum.accumulate(v) - 1))
    y = x.with_columns(pl.col("date").dt.year().alias("y")).group_by("y", maintain_order=True).agg(pl.col("equity").last())
    ye = y["equity"].to_list()
    per = {yy: b / c - 1 for yy, b, c in zip(y["y"].to_list(), ye, [e0] + ye[:-1])}
    return dict(cagr=cagr, dd=dd, calmar=cagr / -dd if dd < 0 else float("inf")), per


def risk_frac(r) -> float:
    """周五单在场最大亏损 ÷ 开仓前一日权益的中位。"""
    eq = dict(zip(r.equity["date"].to_list(), [float(r.capital)] + [float(x) for x in r.equity["equity"].to_list()[:-1]]))
    t = (r.trades.filter(pl.col("tag").is_in(FRI)).group_by("id").agg(pl.col("opened").first(), pl.col("qty").first(), pl.col("risk").first())
         .with_columns(pl.col("opened").dt.date().alias("d0")))
    x = [q * k / eq[d] for d, q, k in zip(t["d0"].to_list(), t["qty"].to_list(), t["risk"].to_list()) if d in eq]
    return float(np.median(x)) if x else float("nan")


def main():
    LOGS.mkdir(exist_ok=True)
    log = (LOGS / "c_table.log").open("w", encoding="utf-8")

    def say(s=""):
        print(s, flush=True)
        log.write(s + "\n")

    sts = {k: Sweep(k) for k in Sweep.VARIANTS}
    m = load_market([sts["IWMW|0.5|1"]])
    rows = []
    for b in BASES:
        for c in CS:
            st, sa = sts[f"{b}|{c}|0"], sts[f"{b}|{c}|1"]
            full = backtest(st, m, spec.CAPITAL, "FULL")
            lst = backtest(st, m, spec.CAPITAL, (START, spec.DATA_END))
            ra = backtest(sa, m, spec.CAPITAL, "FULL")
            sd = stress.same_drop(full.until(spec.IS_END), m.close, window=spec.WINDOWS["IS"])
            s22, per = slice_stats(ra.equity, Y0)
            sl = summary(lst)
            rows.append(dict(base=b, c=c, bet=risk_frac(ra), sd3=sd[0.03], sd12=sd[0.12], big=weekend(ra, date(2022, 6, 10), date(2022, 6, 13)),
                             pw=worst_week(ra, *PRE)[0], c22=s22["cagr"], dd22=s22["dd"], cal22=s22["calmar"],
                             lc=sl["cagr"], ld=sl["maxdd"], lcal=sl["calmar"], **{f"y{k}": v for k, v in per.items()}))
            say(f"{b} c = {c} 完成")
    df = pl.DataFrame(rows)
    df.write_parquet(LOGS / "c_table.parquet")
    pct = lambda x: "不开" if x == 0 else f"{x:+.1%}"
    for b in BASES:
        say(f"\n## {b}")
        say("| c | 每个周末押上（全亏时占权益，中位） | 假想同跌 3% / 12% | 2022-06-10 周末 | 替身段最差一周 | 2022 至今 年化 / 回撤 / Calmar | "
            "2022 | 2023 | 2024 | 2025 | 2026（到 9 月） | 挂牌起 年化 / 回撤 / Calmar |")
        say("|---|---|---|---|---|---|---|---|---|---|---|---|")
        for r in df.filter(pl.col("base") == b).iter_rows(named=True):
            say(f"| {r['c']:.2f} | {r['bet']:.1%} | {r['sd3']:+.1%} / {r['sd12']:+.1%} | {pct(r['big'])} | {r['pw']:+.1%} | "
                f"{r['c22']:.1%} / {r['dd22']:.1%} / {r['cal22']:.1f} | "
                + " | ".join(f"{r[f'y{y}']:+.0%}" for y in range(2022, 2027))
                + f" | {r['lc']:.1%} / {r['ld']:.1%} / {r['lcal']:.1f} |")
    log.close()


if __name__ == "__main__":
    main()
