"""#97 记录 11（第 5 轮 S3）：分段让价 IWMWS / IWMWS3 对 IWMW 的逐笔拆解——变好或变差落在哪几笔、是成交价、成交与否还是张数。
同一 Market、挂牌起 $25k 框架回测；按 (流, 开仓日) 配对。
在 IB2/ 下运行：python -B sellput/explore/i97/steps.py，输出 logs/steps.log。"""
import sys
from datetime import timedelta
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))

from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.evaluate.metrics import summary  # noqa: E402
from scripts.plugin import registry  # noqa: E402
from scripts.plugin.weekday import LISTED  # noqa: E402

LOGS = Path(__file__).parent / "logs"
WIN = (LISTED[1] - timedelta(days=4), spec.DATA_END)


def per_trade(r) -> pl.DataFrame:
    return (r.trades.group_by("id", maintain_order=True)
            .agg(pl.col("tag").first(), pl.col("opened").first(), pl.col("qty").first(), pl.col("open_net").first(),
                 pl.col("risk").first(), pl.col("pnl").sum())
            .with_columns(pl.col("opened").dt.date().alias("d0"), pl.col("opened").dt.time().alias("t"))
            .select("tag", "d0", "t", "qty", "open_net", "risk", "pnl"))


def main():
    log = (LOGS / "steps.log").open("w", encoding="utf-8")

    def say(s=""):
        print(s, flush=True)
        log.write(s + "\n")

    names = ("IWMW", "IWMWS", "IWMWS3")
    res = {}
    for n in names:                       # 各用各的分钟快照缓存（合在一起加载会按时刻并集另建一份）
        st = registry.get(n)
        res[n] = backtest(st, load_market([st]), spec.CAPITAL, WIN)
    base = per_trade(res["IWMW"])
    for n in names[1:]:
        r = res[n]
        s0, s1 = summary(res["IWMW"]), summary(r)
        say(f"## {n} 对 IWMW（挂牌起 $25k）：{s1['cagr']:.1%} / {s1['maxdd']:.1%} / {s1['calmar']:.2f} 对 "
            f"{s0['cagr']:.1%} / {s0['maxdd']:.1%} / {s0['calmar']:.2f}；限价没成交 "
            f"{r.events.filter(pl.col('kind') == 'limit_unfilled').height} 次（同一单分段的每段各记一次）")
        j = base.join(per_trade(r), on=["tag", "d0"], how="full", suffix="_n", coalesce=True)
        both = j.filter(pl.col("qty").is_not_null() & pl.col("qty_n").is_not_null())
        only_b = j.filter(pl.col("qty_n").is_null())
        only_n = j.filter(pl.col("qty").is_null())
        fri = both.filter(pl.col("tag") == "iwm_fri2_d25_w2")
        better = fri.filter(pl.col("open_net_n") < pl.col("open_net") - 1e-9)
        say(f"- 两边都开的 iwm_fri2 {fri.height} 笔：成交价更好（多收）{better.height} 笔，每组平均多收 "
            f"${(-(better['open_net_n'] - better['open_net']) * 100).mean() or 0:.2f}；"
            f"按两边各自张数的盈亏差合计 ${(fri['pnl_n'] - fri['pnl']).sum():,.0f}")
        worse = fri.filter(pl.col("open_net_n") > pl.col("open_net") + 1e-9)
        say(f"- 成交价更差（少收）{worse.height} 笔：第一段没成交、到下一段按那时的报价重挂，价格已经走掉")
        say(f"- 只有 IWMW 开了的单（分段版没成交）{only_b.height} 笔，IWMW 在这些单上合计 ${only_b['pnl'].sum():,.0f}：")
        for x in only_b.sort("d0").iter_rows(named=True):
            say(f"    {x['d0']} {x['tag']} {x['qty']} 组 盈亏 ${x['pnl']:,.0f}（单位风险 {x['pnl'] / (x['risk'] * x['qty']):+.1%}）")
        say(f"- 只有 {n} 开了的单 {only_n.height} 笔，合计 ${only_n['pnl_n'].sum():,.0f}")
        for x in only_n.sort("d0").iter_rows(named=True):
            say(f"    {x['d0']} {x['tag']} {x['qty_n']} 组 盈亏 ${x['pnl_n']:,.0f}")
        say()
    log.close()


if __name__ == "__main__":
    main()
