"""财报事件原始期权盘口 → data/extra 的 hive option_events/underlying=<SYM>/year=<入场年>/：每个事件 1 次请求，保留全部 SDK 字段。

事件表 sellput/explore/earn/_events.parquet（列 sym, d, when, entry, exit）是固定的、只读的研究输入，只在本机：
盘后（≥16:00）公布：入场 = 公布日收盘，出场 = 下一交易日收盘；盘前（<9:30）公布：入场 = 前一交易日收盘，出场 = 公布日收盘。
这里不生成、不更新事件表，只按它下载事件期权。
"""
from __future__ import annotations

import sys

from paths import EXTRA, IB2
from thetadl import Downloader, SingleSession, make_client, plan_events

OUT = EXTRA
EVENTS = IB2 / "sellput" / "explore" / "earn" / "_events.parquet"


def main():
    if not EVENTS.exists():
        raise SystemExit(f"事件表不存在：{EVENTS}（事件表是固定的只读输入，本脚本不生成它）")
    jobs = plan_events(EVENTS, {"max_dte": 21, "right": "both"}, OUT)
    if all(job.done() for job in jobs):
        return 0
    with SingleSession():
        stats = Downloader(make_client(), log=lambda s: print(s, flush=True)).run(jobs)
    return 1 if stats["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
