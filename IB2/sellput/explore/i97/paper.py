"""#97 记录 9（第 5 轮 S4 之二）：IWMW 系纸上交易 / 小额实盘的验证工具，默认档 IWMWG60（用户 2026-10-13 定，--variant 可换 IWMW）。不连券商，只做两件事：
  ticket  某一天 IWMW 会下的单：时刻、腿、张数、限价（与回测同一套代码，scripts.live 的 PlanBroker）。
          要的数据：该天 IWM 的 1 分钟报价与日线（data/extra/theta/raw/IWM、data/yf）；实盘当天先下载当天数据再跑。
  compare 把实际成交（CSV）和回测同一天同一条流的成交对比：每张少收多少、占权利金多少，以及成交率。
在 IB2/ 下运行：
  python -B sellput/explore/i97/paper.py ticket 2026-09-18 --equity 25000 [--c 0.3] [--variant IWMW]
  python -B sellput/explore/i97/paper.py compare my_fills.csv [--c 0.3] [--variant IWMW]
实际成交 CSV 的列（模板 paper_fills_template.csv）：date,tag,qty,net,filled_at。net 是组合净价、卖出收钱为负（同框架约定），
没成交的单 qty 写 0。--c 是尾部预算上限（记录 17 的风险上限表），默认 0.5。"""
import argparse
import sys
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))

from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.live import PlanBroker, plan  # noqa: E402
from scripts.plugin.weekday import LISTED, WeekdaySpreads  # noqa: E402
from strategy.iwmw import VARIANTS  # noqa: E402

START = LISTED[1] - timedelta(days=4)
DEFAULT = "IWMWG60"
WARMUP = timedelta(days=120)          # IWMWG60 的周五门槛要前一交易日为止 61 个收盘（60 日已实现波动）


def strategy(c: float, variant: str = DEFAULT):
    class Paper(WeekdaySpreads):
        VARIANTS = {f"{variant} c={c}": replace(VARIANTS[variant], cap_c=c)}
    return Paper(f"{variant} c={c}")


class TicketBroker(PlanBroker):
    """在 PlanBroker 之上，把每一张提交的单（不论历史上有没有成交）都记下限价与张数。"""
    def submit(self, order, good_till=None):
        self.orders.append(dict(at=self.now, action="submit", tag=order.tag, qty=order.qty, kind=order.kind,
                                limit=order.limit, good_till=good_till, legs=order.legs))
        return super().submit(order, good_till)


def ticket(day: date, equity: float, c: float, variant: str = DEFAULT) -> list[dict]:
    import scripts.live as live
    st = strategy(c, variant)
    m = load_market([st], (day - WARMUP, day + timedelta(days=7)))
    live.PlanBroker, orig = TicketBroker, live.PlanBroker
    try:
        out = plan(st, m, day, equity)
    finally:
        live.PlanBroker = orig
    for o in out:
        legs = "；".join(f"{'卖' if x.ratio < 0 else '买'} IWM {x.contract.expiration} {x.contract.strike:g}P" for x in o["legs"])
        px = o.get("limit", o.get("net"))
        print(f"{o['at']:%Y-%m-%d %H:%M}  {o['action']:8s} {o['tag']}  {o['qty']} 组  {legs}  "
              f"{'限价' if o.get('kind') == 'limit' else '净价'} {px:+.2f}  挂到 {o.get('good_till') or ''}")
    return out


def compare(path: Path, c: float, variant: str = DEFAULT) -> pl.DataFrame:
    me = pl.read_csv(path, try_parse_dates=True)
    st = strategy(c, variant)
    a, b = me["date"].min(), me["date"].max()
    m = load_market([st], (min(a, START) - WARMUP, b + timedelta(days=7)))
    bt = backtest(st, m, spec.CAPITAL, (START, b + timedelta(days=7))).trades
    bt = (bt.group_by("id", maintain_order=True).agg(pl.col("tag").first(), pl.col("opened").first(), pl.col("qty").first(),
                                                    pl.col("open_net").first())
          .with_columns(pl.col("opened").dt.date().alias("date")))
    j = me.join(bt.select("date", "tag", pl.col("qty").alias("bt_qty"), pl.col("open_net").alias("bt_net")),
                on=["date", "tag"], how="left")
    j = j.with_columns(((pl.col("net") - pl.col("bt_net")) * 100).alias("slip_per_contract"),
                       ((pl.col("net") - pl.col("bt_net")) / -pl.col("bt_net")).alias("slip_of_credit"))
    filled = j.filter(pl.col("qty") > 0)
    print(j)
    print(f"回测有单 {j['bt_net'].is_not_null().sum()} 次，实际成交 {filled.height} 次；"
          f"已成交的每组少收中位 ${filled['slip_per_contract'].median() or 0:.2f}（占回测权利金 {filled['slip_of_credit'].median() or 0:.1%}）")
    return j


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("ticket")
    t.add_argument("day", type=date.fromisoformat)
    t.add_argument("--equity", type=float, default=spec.CAPITAL)
    t.add_argument("--c", type=float, default=0.5)
    t.add_argument("--variant", default=DEFAULT)
    k = sub.add_parser("compare")
    k.add_argument("csv", type=Path)
    k.add_argument("--c", type=float, default=0.5)
    k.add_argument("--variant", default=DEFAULT)
    a = ap.parse_args()
    if a.cmd == "ticket":
        ticket(a.day, a.equity, a.c, a.variant)
    else:
        compare(a.csv, a.c, a.variant)


if __name__ == "__main__":
    main()
