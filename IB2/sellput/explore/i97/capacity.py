"""#97 记录 9（第 5 轮 S4 之一）：容量与成交假设的敏感性——回测"报价触及就全部成交"放到实盘会差多少。只报不判。
1) 容量上限（事后近似）：每笔张数 ≤ 开仓那一分钟最优一档盘口量的 1 / 3 倍，或 ≤ 开仓当天全天成交量的 10% / 25%
   （盘口量与成交量取两腿较小者，来自记录 5 P7 的 logs/p7_capacity_<本金>.parquet）。
   做法：按开仓先后逐笔重定张数 q' = min(q × E'(开仓前) / E(开仓前), 上限)，即先按新净值等比例缩放（尾部预算 ∝ 权益），再截上限；
   每天的盈亏按在场仓位的 Σ(q' × 每组最大亏损) / Σ(q × 每组最大亏损) 等比例缩放。IWMW 同时在场的单最多两笔，近似误差小。
2) 成交确认：限价单要穿过限价 1 个价位才算成交（Tier.entry_confirm = (1, 1)）、或连续 2 分钟可成交（(0, 2)），框架重跑。
挂牌起（2024-04-19 → DATA_END），$25k 与 $1M。在 IB2/ 下运行：python -B sellput/explore/i97/capacity.py，输出 logs/capacity.log。"""
import sys
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))

from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.evaluate.metrics import summary  # noqa: E402
from scripts.plugin.weekday import LISTED, WeekdaySpreads  # noqa: E402
from strategy.iwmw import VARIANTS  # noqa: E402

LOGS = Path(__file__).parent / "logs"
START = LISTED[1] - timedelta(days=4)
WIN = (START, spec.DATA_END)
RULES = {"原样": None, "≤ 1 倍盘口": ("size", 1.0), "≤ 3 倍盘口": ("size", 3.0),
         "≤ 10% 全天成交量": ("vol", 0.10), "≤ 25% 全天成交量": ("vol", 0.25)}


class Fill(WeekdaySpreads):
    VARIANTS = {"IWMW": VARIANTS["IWMW"], "IWMW 穿价 1 tick": replace(VARIANTS["IWMW"], entry_confirm=(1, 1)),
                "IWMW 连续 2 分钟": replace(VARIANTS["IWMW"], entry_confirm=(0, 2))}


def stats(eq: np.ndarray, dates, cap: float) -> tuple:
    v = np.concatenate([[cap], eq])
    yrs = ((dates[-1] - dates[0]).days + 1) / spec.YEAR_DAYS
    cagr = (v[-1] / cap) ** (1 / yrs) - 1
    dd = float(np.min(v / np.maximum.accumulate(v) - 1))
    return cagr, dd, cagr / -dd if dd < 0 else float("inf")


def capped(r, cap_tab: pl.DataFrame, rule) -> tuple:
    """按上限重定张数后的逐日净值（近似，见文件头）。返回 (净值数组, 被截的笔数比例)。"""
    t = (r.trades.group_by("id", maintain_order=True)
         .agg(pl.col("tag").first(), pl.col("opened").first(), pl.col("closed").max(), pl.col("qty").first(), pl.col("risk").first())
         .with_columns(pl.col("opened").dt.date().alias("d0"), pl.col("closed").dt.date().alias("d1"))
         .join(cap_tab.select("tag", "d0", "size", "vol"), on=["tag", "d0"], how="left"))
    dates = r.equity["date"].to_list()
    old = np.concatenate([[r.capital], r.equity["equity"].to_numpy()])
    pos = {d: i for i, d in enumerate(dates)}
    new = np.empty_like(old)
    new[0] = r.capital
    qn, hit = {}, 0
    tr = t.sort("opened").iter_rows(named=True)
    trades = list(tr)
    for i, d in enumerate(dates):
        for x in trades:
            if x["d0"] == d and x["id"] not in qn:
                q = x["qty"] * new[i] / old[i]                              # 开仓前（上一交易日收盘）的净值比
                if rule is not None and x[rule[0]] is not None:
                    lim = max(1.0, x[rule[0]] * rule[1])
                    if q > lim:
                        q, hit = lim, hit + 1
                qn[x["id"]] = max(1.0, np.floor(q))
        live = [x for x in trades if x["d0"] <= d <= x["d1"]]
        a = sum(x["qty"] * x["risk"] for x in live)
        b = sum(qn[x["id"]] * x["risk"] for x in live)
        pnl = old[i + 1] - old[i]
        new[i + 1] = new[i] + (pnl * b / a if a > 0 else pnl)
    return new[1:], hit / max(len(trades), 1)


def main():
    LOGS.mkdir(exist_ok=True)
    log = (LOGS / "capacity.log").open("w", encoding="utf-8")

    def say(s=""):
        print(s, flush=True)
        log.write(s + "\n")

    sts = {n: Fill(n) for n in Fill.VARIANTS}
    m = load_market([sts["IWMW"]])
    say("## 1) 容量上限（事后近似，挂牌起）")
    say("| 本金 | 规则 | 年化 / 回撤 / Calmar | 被截的单 |")
    say("|---|---|---|---|")
    for cap in (spec.CAPITAL, spec.CAPITAL_BIG):
        r = backtest(sts["IWMW"], m, cap, WIN)
        tab = pl.read_parquet(LOGS / f"p7_capacity_{cap}.parquet")
        for name, rule in RULES.items():
            eq, hit = capped(r, tab, rule)
            c, d, k = stats(eq, r.equity["date"].to_list(), cap)
            say(f"| ${cap:,.0f} | {name} | {c:.1%} / {d:.1%} / {k:.1f} | {hit:.0%} |")
    say("\n## 2) 成交确认的敏感性（框架重跑，挂牌起 $25k）")
    say("| 成交规则 | 年化 / 回撤 / Calmar | 成交笔数 | 限价没成交 |")
    say("|---|---|---|---|")
    for n, st in sts.items():
        r = backtest(st, m, spec.CAPITAL, WIN)
        s = summary(r)
        say(f"| {n} | {s['cagr']:.1%} / {s['maxdd']:.1%} / {s['calmar']:.1f} | {r.trades['id'].n_unique()} | "
            f"{r.events.filter(pl.col('kind') == 'limit_unfilled').height} |")
    log.close()


if __name__ == "__main__":
    main()
