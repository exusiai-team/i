"""yfinance 长历史日线的转引入口（实现见 IB2/download/yfdata.py；yf 只留 hive yf_daily，2026-10-23）：
  yfraw(sym) → yf_daily 原样（OHLC 按拆股调整过、不还原；^VIX 读 _VIX），只读不联网。原 yf_raw 与 yf_daily 重合日逐值相同。
  要当时真实成交价用 yfdata.daily(sym)。"""
import sys
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "download"))
from yfdata import daily  # noqa: E402

yfraw = partial(daily, splits={})
