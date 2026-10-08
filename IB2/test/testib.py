from ib_async import *

# util.startLoop()  # Required for notebooks
ib = IB()
ib.connect("localhost", port=4002,clientId=2)  # Gateway
# Socket port：4002（Paper）或 4001（Live）
ib.reqMarketDataType(1)  # 1 = Live, 2 = Frozen, 3 = Delayed, 4 = Delayed-Frozen

# ib.reqMarketDataType(3)
# account = ib.managedAccounts()[0]
# summary = ib.accountSummary(account)
# for item in summary:
#     print(f"{item.tag}: {item.value}")
from dataclasses import dataclass, field, replace, asdict, fields
from typing import Optional, Literal, Any
from datetime import datetime, date
from zoneinfo import ZoneInfo

import polars as pl

TZ = ZoneInfo("US/Eastern")

opt = Option("QQQ", "20281215", 700.0, "C", "SMART", "100", "USD")
o = ib.qualifyContracts(opt)[0]
print(o)
wts = "BID"
dfs = []
for wts in ["BID"]:
    bars_opt = ib.reqHistoricalData(
        o,
        endDateTime=datetime(2026,9,2,tzinfo=TZ),  # '' = 当前时间
        durationStr="1 D",  # 过去1天
        barSizeSetting="5 mins",  # 秒K线 # 最低5 secs
        whatToShow=wts,  # 成交价
        # MIDPOINT = (bid + ask) / 2
        # TRADES数据已调整成分拆分，但未调整股息。
        # ADJUSTED_LAST数据已根据拆分和股息进行了调整
        useRTH=True,  # 仅常规交易时段
        # useRTH=False,  # 包含盘前盘后
        formatDate=1,  # 1 = US/Eastern，2 = UTC
        timeout=0,  # Python 3.14 + notebook/nest_asyncio 下避免 asyncio.wait_for 兼容性报错
    )

    if not bars_opt:
        print(f"[warn] {wts} 无数据返回（检查 Error 162 行情权限/会话 IP 冲突）")
        continue

    # 只要close
    dfs.append(pl.from_dicts(bars_opt).select("date",pl.col("close").alias(f"{wts.lower()}")))

output = pl.concat(dfs, how="align") if dfs else pl.DataFrame()
ib.disconnect()
print(output)
