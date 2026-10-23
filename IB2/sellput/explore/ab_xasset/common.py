"""A/B 档参数的跨标的稳健性验证（ab_xasset）：公共层。

问题：A5 / B4 的每条流（标的 × 开仓星期几 × 到期 h × 短腿 |Δ| × 宽度 × 出场）和三道门槛（VIX ≤ 30、周五 VIX/VIX3M < 1、
持有期含 FOMC 不开）都是在 IWM / SPY 的同一段样本上选的。这里把**同一套参数原样**放到别的高流动性期权上，
看它们在别处是不是也落在平台上，而不是只在 IWM 上是尖峰。不重新选参，不合成任何价格。

标的（都要有周一 / 周二 / 周三到期才能复现 A/B 的流；只挂周五的 DIA、XLK、HYG 等无法检验）：
  每天到期、全段 2023-06 →：IWM（参照）、SPY、QQQ、SPXW、RUTW（只下了 7 天内到期，h ≤ 2 与周五→周五）
  一 / 三 / 五到期、2024-07 →：GLD、TLT、SLV
  一 / 三 / 五到期、2026-02 →：AAPL、AMZN、META、MSFT、GOOGL、NVDA、TSLA（个股；持有期含财报的单另行剔除）
数据：ThetaData 免费档期权 EOD（download/thetadl.py），标的结算价与 VIX 族用 hive yf_daily 已有日线（只在缺文件时经 download/yfdata.py 下载）。
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
OPT = HERE.parent / "opt"
OUT = HERE / "out"
for _p in (OPT, HERE.parent):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import windows as W  # noqa: E402

import data  # noqa: E402  （先导入：设置 download/ 路径）
import polars as pl  # noqa: E402
import yfdata  # noqa: E402

# 路径面板：免费档（2023-06 起）在 out/（入库）；THETADATA_TIER=value 读 2020 起的长 EOD，面板放 long/（可从数据重建，不入库）
LONG = HERE / "long"
PANELS = OUT if data.TIER == "free" else LONG

_REAL_YF = yfdata.yf_daily


def yf_daily(ticker: str, start: str = "1990-01-01") -> pl.DataFrame:
    """已有日线只读（不按 mtime 刷新，保证与 opt/ 既有结果同一份输入）；缺文件才经 download/yfdata.py 下载。"""
    k = ticker.replace('^', '_')
    return data.hive.read("yf_daily", k) if data.hive.files("yf_daily", k) else _REAL_YF(ticker, start)


data.yf_daily = yf_daily          # 必须在导入 chain / books / signals 之前替换
import chain  # noqa: E402
chain.yf_daily = yf_daily
import books  # noqa: E402
books.yf_daily = yf_daily
import signals  # noqa: E402
signals.yf_daily = yf_daily

import strategy as S  # noqa: E402

P0_END, CUT = date(2023, 12, 31), W.IS_END
# 面板的开仓日建到最后开仓日为止；免费档的入库 U 面板（out/）锁在原终点，重建不改旧 U 数字
END = W.LAST_OPEN if data.TIER != "free" else date(2026, 9, 24)
FOMC_PATCH = date(2023, 6, 14)     # events.parquet 漏掉的历史决议日（opt/b2_gate_research/gate_lib.py）

# 标的 → (Book 的 max_dte, 起始日)。max_dte 取能覆盖 h ≤ 6 个交易日的最小值（RUTW 只下了 7 天）。
UNIVERSE = {
    "IWM": (14, None), "SPY": (14, None), "QQQ": (14, None), "SPXW": (14, None), "RUTW": (7, None),
    "GLD": (14, date(2024, 7, 1)), "TLT": (14, date(2024, 7, 1)), "SLV": (14, date(2024, 7, 1)),
    **{s: (14, date(2026, 1, 1)) for s in ("AAPL", "AMZN", "META", "MSFT", "GOOGL", "NVDA", "TSLA")},
}
GROUP = {"IWM": "ref", "SPY": "ref", "QQQ": "index", "SPXW": "index", "RUTW": "index",
         "GLD": "macro", "TLT": "macro", "SLV": "macro",
         **{s: "stock" for s in ("AAPL", "AMZN", "META", "MSFT", "GOOGL", "NVDA", "TSLA")}}
STOCKS = tuple(s for s, g in GROUP.items() if g == "stock")

# 面板网格：每个开仓星期几只建 A/B 用到的 h 与安慰剂（周二、周三）
H_BY_WD = {0: (1, 2), 1: (1, 2), 2: (1, 2), 3: (1, 6), 4: (1, 2, 5)}
DELTAS = (0.10, 0.15, 0.20, 0.25, 0.30, 0.40)
WIDTHS = (0.01, 0.02, 0.04, 0.08, 0.12)
# 扩展网格（只在长面板里另建 panel_<SYM>_x，u_long_refine 的 wide 变体用）：更远价外、更宽
DELTAS_X = (0.05, 0.07)
WIDTHS_X = (0.16, 0.20)

# A5 / B4 的流：(开仓星期几, h, Δ, 宽度, 止盈)。IWM 流的参数原样搬到别的标的。
AB_STREAMS = {n: (s.weekday, s.h, s.delta, s.width, s.tp) for n, s in S.STREAMS.items()
              if n in set(S.TIERS["A5"]) | set(S.TIERS["B4"])}


def seg(t: date) -> str:
    return "P0" if t <= P0_END else ("DEV" if t <= CUT else "REP")


def fomc_days() -> frozenset:
    return frozenset(S.fomc_days() | {FOMC_PATCH})


def sig() -> dict:
    from final import _sig
    return _sig()


def earnings() -> dict:
    """个股财报日：sym -> [日期]（hive yf_earnings）。yf_earnings 已按用户决定删除（2026-10-23），个股的跨财报剔除跑不了。"""
    raise FileNotFoundError("yf_earnings 已删（2026-10-23）：ab_xasset 个股的财报剔除没有数据来源")
    e = data.hive.read("yf_earnings")
    out: dict = {}
    for s, d in e.select("sym", "d").iter_rows():
        out.setdefault(s, []).append(d)
    return out
