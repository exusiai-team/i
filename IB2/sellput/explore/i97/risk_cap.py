"""#97 记录 8（第 5 轮 S1）：IWMW 的风险上限 c 扫描——按"能承受的最坏一个周末亏多少"选档的对照表。不判进步，是风险偏好的选择。
c 是尾部预算的上限（cap_table：IWM 同跌 x% 时在场仓位的到期亏损 ≤ c × min(1, √(x / 12%)) × 权益），现行 c = 0.5。
每一档报：
  - 同跌 3% / 12% 的在场亏损（IS，框架 stress.same_drop，与 evaluate 同口径）；
  - 挂牌起（2024-04-19）、IS（挂牌起 → IS_END）、OOS 的年化 / 回撤 / Calmar，$25k；
  - 最差一笔、最差一周占权益；
  - 2022 真实压力：同一档加 Tier.alt（IWM 周二到期挂牌前，iwm_fri2 改开 IWM 自己的周五 → 周一 iwm_fri1_d25_w2，#41 记录 82–83），
    全段 $25k 跑一遍，报 2021-10 → 2024-04 那段的最差一周、2022-06-10 那个周末与最大回撤。这是样本里唯一的熊市，用真实报价。
在 IB2/ 下运行：python -B sellput/explore/i97/risk_cap.py [变体，默认 IWMW]，输出 logs/risk_cap[_变体].log 与 .parquet
（记录 15：IWMWG60 = 周五门槛换成 IWM 60 日已实现波动 < 26% 的同一张表）。"""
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
from scripts.evaluate.metrics import summary, weekly_returns  # noqa: E402
from scripts.plugin.weekday import LISTED, WeekdaySpreads  # noqa: E402
from strategy.iwmw import VARIANTS  # noqa: E402

LOGS = Path(__file__).parent / "logs"
START = LISTED[1] - timedelta(days=4)                    # 2024-04-19
PRE = (LISTED[0], START - timedelta(days=1))             # 替身流能开的那段：IWM 周一到期挂牌 2021-10-18 → 周二到期挂牌前
CS = (0.10, 0.15, 0.20, 0.25, 0.30, 0.35, 0.40, 0.50, 0.60)
ALT = {"iwm_fri2_d25_w2": "iwm_fri1_d25_w2"}
BASE = sys.argv[1] if __name__ == "__main__" and len(sys.argv) > 1 else "IWMW"   # 被 gates.py 导入时不读它的参数
TAG = "" if BASE == "IWMW" else f"_{BASE}"


def tiers():
    base = VARIANTS[BASE]
    out = {}
    for c in CS:
        out[f"c{c:.2f}"] = replace(base, cap_c=c)
        out[f"c{c:.2f}+alt"] = replace(base, cap_c=c, alt=ALT)
    return out


class Sweep(WeekdaySpreads):
    VARIANTS = tiers()


def worst_trade(r) -> float:
    """最差一笔（按笔合并部分平仓）的盈亏 ÷ 开仓前一交易日收盘权益。"""
    eq = dict(zip(r.equity["date"].to_list(), [r.capital] + r.equity["equity"].to_list()[:-1]))
    t = r.trades.group_by("id").agg(pl.col("opened").first(), pl.col("pnl").sum())
    return min((p / eq[o.date()] for o, p in zip(t["opened"].to_list(), t["pnl"].to_list()) if o.date() in eq), default=0.0)


def worst_week(r, a=None, b=None) -> tuple[float, str]:
    eq = r.equity
    w = weekly_returns(eq, r.capital)
    if a is not None:
        days = eq.with_columns(pl.col("date").dt.strftime("%G-%V").alias("week")).filter(
            (pl.col("date") >= a) & (pl.col("date") <= b))["week"].unique()
        w = w.filter(pl.col("week").is_in(days))
    if not w.height:
        return 0.0, ""
    x = w.sort("ret").row(0, named=True)
    return x["ret"], x["week"]


def span_dd(r, a, b) -> float:
    v = r.equity.filter((pl.col("date") >= a) & (pl.col("date") <= b))["equity"].to_numpy()
    return float(np.min(v / np.maximum.accumulate(v) - 1)) if len(v) else 0.0


def weekend(r, fri: date, mon: date) -> float:
    e = dict(zip(r.equity["date"].to_list(), r.equity["equity"].to_list()))
    return e[mon] / e[fri] - 1 if fri in e and mon in e else float("nan")


def main():
    LOGS.mkdir(exist_ok=True)
    out = (LOGS / f"risk_cap{TAG}.log").open("w", encoding="utf-8")

    def say(s=""):
        print(s, flush=True)
        out.write(s + "\n")

    sts = {n: Sweep(n) for n in Sweep.VARIANTS}
    m = load_market([sts["c0.50"]])
    rows = []
    for c in CS:
        st, alt = sts[f"c{c:.2f}"], sts[f"c{c:.2f}+alt"]
        full = backtest(st, m, spec.CAPITAL, "FULL")
        lst = backtest(st, m, spec.CAPITAL, (START, spec.DATA_END))
        oos = backtest(st, m, spec.CAPITAL, "OOS")
        sd = stress.same_drop(full.until(spec.IS_END), m.close, window=spec.WINDOWS["IS"])
        ra = backtest(alt, m, spec.CAPITAL, "FULL")
        s_l, s_o, s_is = summary(lst), summary(oos), summary(lst.until(spec.IS_END))
        ww, wk = worst_week(lst)
        pw, pk = worst_week(ra, *PRE)
        rows.append({"c": c, "同跌3%": sd[0.03], "同跌12%": sd[0.12],
                     "挂牌起年化": s_l["cagr"], "挂牌起回撤": s_l["maxdd"], "挂牌起Calmar": s_l["calmar"],
                     "IS年化": s_is["cagr"], "IS回撤": s_is["maxdd"], "OOS年化": s_o["cagr"], "OOS回撤": s_o["maxdd"],
                     "全段年化": summary(full)["cagr"], "最差一笔": worst_trade(lst), "最差一周": ww, "最差周": wk,
                     "2022周末": weekend(ra, date(2022, 6, 10), date(2022, 6, 13)),
                     "替身段最差一周": pw, "替身段最差周": pk, "替身段回撤": span_dd(ra, *PRE),
                     "替身全段年化": summary(ra)["cagr"], "替身全段回撤": summary(ra)["maxdd"]})
        say(f"c = {c:.2f} 完成")
    df = pl.DataFrame(rows)
    df.write_parquet(LOGS / f"risk_cap{TAG}.parquet")
    pct = lambda x: f"{x:+.1%}" if x is not None and np.isfinite(x) else "—"
    say("\n| c | 同跌 3% / 12%（IS） | 2022-06-10 周末（替身） | 替身段最差一周 / 回撤 | 挂牌起 年化 / 回撤 / Calmar | IS | OOS | 最差一笔 / 一周 |")
    say("|---|---|---|---|---|---|---|---|")
    for r in df.iter_rows(named=True):
        say(f"| {r['c']:.2f}{' （现行）' if r['c'] == 0.5 and BASE == 'IWMW' else ''} | {pct(r['同跌3%'])} / {pct(r['同跌12%'])} | {pct(r['2022周末'])} | "
            f"{pct(r['替身段最差一周'])}（{r['替身段最差周']}）/ {pct(r['替身段回撤'])} | "
            f"{r['挂牌起年化']:.1%} / {r['挂牌起回撤']:.1%} / {r['挂牌起Calmar']:.1f} | {r['IS年化']:.1%} / {r['IS回撤']:.1%} | "
            f"{r['OOS年化']:.1%} / {r['OOS回撤']:.1%} | {pct(r['最差一笔'])} / {pct(r['最差一周'])} |")
    out.close()


if __name__ == "__main__":
    main()
