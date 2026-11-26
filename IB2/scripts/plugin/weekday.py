"""按星期几的 put 价差（IWM / SPY 周度期权）：R / I / L / E / V / VS / VSC / VC / IWMW 各系共用的机制，策略文件只给参数（Tier）。
全部是策略细则，可以改，改了在 RESULT.md 写明。

一条流 = 标的 × 开仓星期几 × 到期（开仓后第 h 个交易日）× 短腿 |Δ| × 宽度（长腿 = 短腿行权价 − 宽度 × 远期）× 出场，见 STREAMS。
  开仓    IWM 流 13:30、SPY 流 15:50，用该分钟的链（截至该分钟的最后有效报价）选腿、市价成交；那天没有分钟报价就改到收盘用 EOD 盘口开。
          Tier.entry = (k, chase)（#41 记录 36）：盘中开仓改限价单，限价 = 中间价净价 + k × (对手价净价 − 中间价净价)，
          挂到 LIMIT_TILL（IWM 13:59、SPY 15:59），真实报价触及才成交；chase = 没成交时在 CHASE_AT（IWM 14:00、SPY 收盘 EOD）
          按同样的腿和张数市价补单。收盘开仓（RUTW 补位、改到收盘的单）与全部平仓仍是市价。
          IWM 周一 / 周三到期 2021-10、周二到期 2024-04 才挂牌，此前 (wd, h) ∈ FILL_SLOTS 的流改开同参数的 RUTW（收盘、EOD）；
          Tier.fill = False（#41 记录 78）只做 IWM：挂牌前这些流不开；Tier.alt（#41 记录 82）给了替身流的，挂牌前改开替身
          （同一时刻、原流的比例与额度位置，如 iwm_fri2 → IWM 自己的周五 → 周一 iwm_fri1_d25_w2）。
  门槛    VIX ≤ 30；周五开的流另要 VIX / VIX3M < 1（Tier.ts）；持有 ≥ 2 天的流持有期 (开仓日, 到期日] 内没有 FOMC 决议日；
          中间夹休市的长间隔不做（到期日跨度 > normal_gap）。盘中开仓用前一交易日收盘值，收盘开仓用当天收盘值。
  定仓    张数 = floor(比例 × 波动倍数 × 上一交易日收盘权益 / 每组最大亏损)；波动倍数 = τ / (IWM、SPY 前一日 20 日已实现波动的平均)，
          夹在 [下限, 上限]（Tier.vol；不设为 1）。再受两道上限：在场亏损（框架的 MAX_INPLAY）与尾部预算（设了上限的星期开仓时，
          Tier.scen 每个同跌情景下 在场仓位 + 今天已开 + 本单的到期内在价值 ≥ −上限 × 权益；不计当天到期的仓位）。
          上限：Tier.cap_c 分级（周一、周四、周五查），或 Tier.caps 按星期直接给；都没给就不设尾部预算。
          Tier.cap_vol = (thr, hi)：跌幅 ≤ thr 的情景上限再 × clip(τ / 波动, 1, hi)（平静时放宽小跌情景）。
          同一天的额度顺序 = 开仓时刻先后，同一时刻按 Tier.weights 列出的顺序。
  出场    持有 ≥ 2 天的流：开仓日之后、到期日之前的收盘，平仓成本 ≥ (1 + stop) × 权利金就整组平（Tier.stop_mid：按中间价判断）；
          有 tp 的流赚到 tp 比例就平。
          到期日 15:50：远期在两行权价之间或离短腿 < 0.25% 时只买回短腿（避免实物交割；没有分钟报价时改到收盘按收盘价判断）；
          RUTW 现金交割，不买回。其余持有到期，框架按内在价值现金交割。
          Tier.hold（#97）：开仓后满 hold 个交易日的收盘整组平（只有周五到期的标的用来只吃周末那段），长腿没有买价就只买回短腿；
          FOMC 门槛只看到那天。
  其它标的（#97，IWMW 跨标的检验）：流的标的可以是 XSYMS 里的任一个。开仓时刻见 ENTRY，没列的只有 EOD、收盘开；
          尾部情景的参考价另加这些标的；Tier.listed 按标的给挂牌日。
          Tier.adapt：k = 标的 / IWM 截至前一交易日的 20 日已实现波动（逐日），宽度、尾部情景里该标的的跌幅、到期买回带都 × k；
          IWM 自己 k ≡ 1，所以 IWMW 是这条规则在 IWM 上的特例。比例、上限按每组最大亏损占权益算，宽度随 k 变时张数自动按 1/k 变；
          限价按各自盘口、停损按各自权利金，本来就随标的变；VIX / 期限结构 / FOMC 是市场状态，所有标的照用。

写一个新档：在 IB2/strategy/<名字>.py 里给 VARIANTS = {变体名: Tier(...)}，STRATEGY = 继承 WeekdaySpreads、VARIANTS = VARIANTS 的类。"""
from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import lru_cache

import numpy as np

from scripts import spec
from scripts.engine.contract import Leg, OptionContract, Order, max_loss
from scripts.engine.fill import executable_net
from scripts.engine.market import SPLITS, Need, day_number, from_day_number
from scripts.plugin.base import Strategy
from scripts.plugin.greeks import forward_from_cols, implied_vol, put_delta


@dataclass(frozen=True)
class Stream:
    name: str
    sym: str
    weekday: int          # 0 = 周一 … 4 = 周五
    h: int                # 到期 = 开仓后第 h 个交易日
    delta: float          # 短腿 |Δ|
    width: float          # 长腿 = 短腿行权价 − width × F
    tp: float | None      # 止盈（赚到权利金的比例）
    stop: float | None    # 收盘停损（亏损 ≥ stop × 权利金）


def _s(name, sym, wd, h, d, w, tp=None, stop=2.0):
    return name, Stream(name, sym, wd, h, d, w, tp, stop)


# 各档用到的全部流；名字 = 标的_星期几h_d短腿Δ_w宽度%
STREAMS = dict([
    _s("iwm_fri1_d25_w20", "IWM", 4, 1, 0.25, 0.20), _s("iwm_mon1_d25_w8", "IWM", 0, 1, 0.25, 0.08),
    _s("spy_thu6_d20_w16", "SPY", 3, 6, 0.20, 0.16, 0.3), _s("iwm_fri2_d20_w2", "IWM", 4, 2, 0.20, 0.02),
    _s("spy_fri5_d20_w8", "SPY", 4, 5, 0.20, 0.08, 0.3), _s("iwm_mon2_d10_w8", "IWM", 0, 2, 0.10, 0.08),
    _s("iwm_fri2_d25_w2", "IWM", 4, 2, 0.25, 0.02), _s("spy_thu6_d40_w16", "SPY", 3, 6, 0.40, 0.16, 0.3),
    _s("spy_fri2_d15_w2", "SPY", 4, 2, 0.15, 0.02), _s("iwm_fri1_d5_w2", "IWM", 4, 1, 0.05, 0.02),
    _s("iwm_mon1_d25_w2", "IWM", 0, 1, 0.25, 0.02), _s("iwm_mon2_d10_w20", "IWM", 0, 2, 0.10, 0.20),
    _s("iwm_mon2_d5_w20", "IWM", 0, 2, 0.05, 0.20), _s("iwm_mon2_d5_w8", "IWM", 0, 2, 0.05, 0.08),
    _s("spy_fri1_d40_w16", "SPY", 4, 1, 0.40, 0.16), _s("spy_fri1_d5_w2", "SPY", 4, 1, 0.05, 0.02),
    _s("spy_thu6_d15_w16", "SPY", 3, 6, 0.15, 0.16, 0.3),
    _s("iwm_fri2_d25_w3", "IWM", 4, 2, 0.25, 0.03), _s("iwm_fri2_d25_w4", "IWM", 4, 2, 0.25, 0.04),   # #41 记录 50
    _s("iwm_mon1_d25_w4", "IWM", 0, 1, 0.25, 0.04), _s("iwm_mon2_d10_w2", "IWM", 0, 2, 0.10, 0.02),    # #41 记录 76：周一两条流改窄
    _s("iwm_mon2_d10_w4", "IWM", 0, 2, 0.10, 0.04),
    _s("iwm_fri1_d25_w2", "IWM", 4, 1, 0.25, 0.02),                                                  # #41 记录 82：iwm_fri2 挂牌前的替身
    _s("iwm_fri3_d25_w2", "IWM", 4, 3, 0.25, 0.02),                                                  # #115 记录 3：周五 → 周三
    # 旧档（C80G / B4G / B4XG / 计划 C）的流：名字不带 Δ，IWM 流 Δ 0.20；停损同上（持有 ≥ 2 天才用得上，L 口径给全部流加的 2 倍）
    _s("iwm_fri1", "IWM", 4, 1, 0.20, 0.08), _s("iwm_mon1", "IWM", 0, 1, 0.20, 0.08),
    _s("iwm_mon2", "IWM", 0, 2, 0.20, 0.02), _s("iwm_fri1_w4", "IWM", 4, 1, 0.20, 0.04),
    _s("iwm_mon1_w4", "IWM", 0, 1, 0.20, 0.04), _s("iwm_fri2", "IWM", 4, 2, 0.20, 0.04),
    _s("spy_fri1_w", "SPY", 4, 1, 0.40, 0.08), _s("spy_fri5", "SPY", 4, 5, 0.40, 0.02, 0.3),
    _s("spy_thu6", "SPY", 3, 6, 0.30, 0.02, 0.3)])

# #97：IWMW 搬到其它标的。各标的的流都按 IWM 的写（Δ 0.25、宽 2%），Tier.adapt 在开仓时按标的动态换算（adapt_k）；
# 结构：周五 → 下一交易日 / 周二 / 下周五、周一 → 周二。名字 = 标的_星期几h_d25_w2（IWM 的就是 iwm_fri2_d25_w2 等已有的流）
XSYMS = ("QQQ", "SPY", "SOXL", "SOXX", "GLD", "SLV", "TLT", "EEM", "XLE", "IBIT", "NVDA", "TSLA", "AAPL", "AMZN", "GOOGL", "META", "MSFT")
_WD = ("mon", "tue", "wed", "thu", "fri")
ANCHOR = "IWM"                     # Tier.adapt 的基准标的：k ≡ 1，IWMW 原样


def xname(sym: str, wd: int, h: int) -> str:
    return f"{sym.lower()}_{_WD[wd]}{h}_d25_w2"


STREAMS |= {xname(u, wd, h): Stream(xname(u, wd, h), u, wd, h, 0.25, 0.02, None, 2.0)
            for u in XSYMS for wd, h in ((4, 1), (4, 2), (4, 5), (0, 1))}

# 尾部情景 (IWM 跌幅, SPY 跌幅)：同跌 2%–12%、IWM / SPY 分开跌（前 11 个，B3 / B4 用），
# 加 1990 年以来会开仓的窗口里最坏的 5 组真实联合跌幅
TAIL_SCEN = ((0.02, 0.02), (0.03, 0.03), (0.047, 0.047), (0.06, 0.06), (0.08, 0.08), (0.10, 0.10), (0.12, 0.12),
             (0.02, 0.01), (0.04, 0.02), (0.06, 0.03), (0.01, 0.03),
             (0.0612, 0.0687), (0.0476, 0.0388), (0.0636, 0.0628), (0.0644, 0.0422), (0.0666, 0.0376))
TAIL_WEEKDAYS = (0, 3, 4)


@dataclass(frozen=True)
class Tier:
    weights: dict                         # 流名 → 单笔比例（额度顺序 = 列出顺序）
    cap_c: float | None = None            # 尾部上限 c（分级，见 cap_table；TAIL_WEEKDAYS 开仓时查）
    vol: tuple | None = None              # (τ, 下限, 上限)：按 IWM / SPY 20 日已实现波动反向定仓
    cap_vol: tuple | None = None          # (thr, hi)：平静时放宽跌幅 ≤ thr 的情景上限
    scen: tuple = TAIL_SCEN               # 尾部情景
    caps: dict | None = None              # 星期几 → 各情景上限；给了就不用 cap_c，没列的星期不查。两个都没给 = 不设尾部预算
    ts: bool = True                       # 周五开的流要 VIX / VIX3M < 1
    stop: float | None | str = "stream"   # 收盘停损倍数：STREAM_STOP = 用各流自己的，None = 不设
    stop_mid: bool = False                # True = 用中间价的平仓成本判断是否触发停损（成交仍按对手价）
    entry: tuple | None = None            # (k, chase)：盘中开仓改限价单（entry_limit），挂到 LIMIT_TILL；chase = 没成交在 CHASE_AT 市价补单。None = 市价
    entry_confirm: tuple[int, int] = (0, 1)  # 限价开仓：穿价 tick 数、连续有效报价分钟数
    fill: bool = True                    # IWM 挂牌前开 RUTW 补位；False = 只做 IWM，挂牌前不开（fill_sym，#41 记录 78）
    alt: dict | None = None               # 流名 → 替身流名：fill = False 时挂牌前改开替身，同比例、同额度位置（alt_of，#41 记录 82）
    adapt: bool = False                   # 按标的动态换算（#97，adapt_k）：宽度、尾部情景跌幅、到期买回带 × k；基准标的 k ≡ 1。False = 照旧
    listed: dict | None = None           # 标的 → {到期星期几: 挂牌日}：到期早于挂牌日不开（listed_ok，#97）。None = 不查
    hold: int | None = None               # 持有这么多个交易日后收盘整组平（hold_due，#97：只有周五到期的标的只吃周末那段）。None = 不设
    rv_gate: tuple | None = None          # (n, thr)：周五开的流不查现行门槛（VIX、VIX / VIX3M、FOMC），改成 IWM 截至前一交易日的 n 日已实现波动 < thr
                                          # 才开（rv_gate_ok，#97 记录 14）；周一流照查现行门槛。None = 照旧
    cap_phase: tuple | None = None        # (τ, 高且回落倍数, 低且回落倍数)：IWM 截至前一交易日 RV20 ≥ τ 且 RV5 ≤ RV20（波动高、在回落）时
                                          # 当天各情景尾部上限 × 前者，RV20 < τ 且 RV5 ≤ RV20（平静、还在变平静）时 × 后者，RV5 > RV20（扩张）不动
                                          # （phase_caps，#121 IWM.md 6.4）。None = 照旧
    cap_phase_days: tuple | None = None   # cap_phase 只乘这些星期几（开仓当天）的上限，其余星期原样（#121 IWM.md 6.4：阶段溢价只在周末流上）。None = 每天
    calm_delta: tuple | None = None       # (Δ, 星期几)：cap_phase 的低且回落阶段，这些星期几开的流改用 Δ 选短腿、上限不乘低且回落倍数
                                          # （calm_delta_of，#121 IWM.md 6.4：平静时 IV 低，Δ0.25 的短腿离现价太近）。None = 照旧
    phase_ref: int | None = None          # n：cap_phase 的高低改按 RV20 ≥ τ × RVn 分（τ 是比值），不用绝对阈值
                                          # （phase_line，#121 IWM.md 6.4：绝对 τ 是刀刃）。None = 按绝对 τ
    run_gate: tuple | None = None         # (n, z, 星期几)：IWM 截至前一交易日的 n 日涨幅 ÷（20 日日 σ × √n）> z 时，这些星期几开的流不开
                                          # （run_z / run_gate_ok，#121 第10轮：急涨后 IV 被压、Δ0.25 短腿离现价太近）。None = 照旧


STREAM_STOP = "stream"


def entry_at(s: Stream) -> time:
    """这条流的开仓时刻：按标的的 ENTRY；只有 EOD 的标的收盘开（spec.MARKET_CLOSE）。"""
    return ENTRY.get(s.sym, spec.MARKET_CLOSE)


def listed_ok(sym: str, E: date, listed: dict | None) -> bool:
    """Tier.listed：到期 E 那个星期几在 sym 上已挂牌（此后每周都有）；没列的标的、星期几不限。"""
    return E >= (listed or {}).get(sym, {}).get(E.weekday(), date.min)


def rv20(dates: list, closes: np.ndarray, splits=()) -> float:
    """最后 21 个收盘的 20 日已实现波动（年化，ddof = 1，同 _realized_vol）。closes 是还原拆股后的成交价（market.SPLITS），
    这里按拆股比例换回连续价格，免得拆股那天算成一次暴跌 / 暴涨。"""
    c = np.asarray(closes[-21:], dtype=float).copy()
    d = dates[-21:]
    for day, r in splits:
        c[[x < day for x in d]] /= r
    x = np.diff(np.log(c))
    return float(np.sqrt(np.var(x, ddof=1) * 252))


def rv_n(dates: list, closes: np.ndarray, n: int, splits=()) -> float | None:
    """最后 n + 1 个收盘的 n 日已实现波动（年化，ddof = 1）；拆股处理同 rv20。收盘不够 n + 1 个为 None。"""
    if len(closes) < n + 1:
        return None
    c = np.asarray(closes[-(n + 1):], dtype=float).copy()
    d = dates[-(n + 1):]
    for day, r in splits:
        c[[x < day for x in d]] /= r
    x = np.diff(np.log(c))
    return float(np.sqrt(np.var(x, ddof=1) * 252))


def rv_gate_ok(s: Stream, tier: Tier, rv: float | None) -> bool | None:
    """Tier.rv_gate：周五开的流按 IWM 已实现波动 rv 判（< 阈值才开，算不出不开）；其它流或不设的档为 None（照查现行门槛）。"""
    if tier.rv_gate is None or s.weekday != 4:
        return None
    return rv is not None and rv < tier.rv_gate[1]


def run_z(dates: list, closes: np.ndarray, n: int, splits=()) -> float | None:
    """最后 n 日的对数涨幅 ÷（最后 20 日的日收益 σ × √n），σ 的口径同 rv20（ddof = 1）；拆股处理同 rv20。
    收盘不够 max(n, 20) + 1 个为 None。"""
    m = max(n, 20) + 1
    if len(closes) < m:
        return None
    c = np.asarray(closes[-m:], dtype=float).copy()
    d = dates[-m:]
    for day, r in splits:
        c[[x < day for x in d]] /= r
    x = np.diff(np.log(c))
    return float(np.log(c[-1] / c[-1 - n]) / (np.std(x[-20:], ddof=1) * math.sqrt(n)))


def run_gate_ok(s: Stream, tier: Tier, z: float | None) -> bool:
    """Tier.run_gate：列出的星期几开的流，z > 阈值就不开；算不出、没列的星期几、不设的档照开。"""
    g = tier.run_gate
    if g is None or s.weekday not in g[2] or z is None:
        return True
    return z <= g[1]


def adapt_k(rv_sym: float, rv_anchor: float) -> float:
    """Tier.adapt 的换算倍数 k = 标的 / 基准（IWM）截至前一交易日的 20 日已实现波动；基准自己由调用方直接给 1。"""
    return rv_sym / rv_anchor


def hold_due(i_today: int, i_open: int, hold: int | None) -> bool:
    """Tier.hold：开仓后已过 hold 个交易日（按交易日历的序号）。"""
    return hold is not None and i_today - i_open >= hold


def iwm_only(tier: Tier) -> bool:
    """全部流（含替身流）都只开 IWM、不开 RUTW 补位：这样的档只要 IWM 的期权数据。"""
    names = list(tier.weights) + list((tier.alt or {}).values())
    return not tier.fill and all(STREAMS[n].sym == "IWM" for n in names)


def stream_stop(s: Stream, tier: Tier) -> float | None:
    """这条流在这一档用的收盘停损倍数。"""
    return s.stop if tier.stop == STREAM_STOP else tier.stop


def scale(w: dict, k: float) -> dict:
    """× k 档：比例 = round(min(1, rf × k), 4)。"""
    return {n: round(min(1.0, rf * k), 4) for n, rf in w.items()}
VOL = (0.1763, 0.5, 1.5)
# #97：QQQ 只有 15:00–16:00 的分钟报价，同 SPY 15:50 开；SOXL / SOXX 有全天的，同 IWM 13:30；没列的标的只有 EOD，收盘开
ENTRY = {"IWM": time(13, 30), "SPY": time(15, 50), "QQQ": time(15, 50), "SOXL": time(13, 30), "SOXX": time(13, 30)}
EXPIRY_CHECK = time(15, 50)
LIMIT_TILL = {"IWM": time(13, 59), "SPY": time(15, 59), "QQQ": time(15, 59), "SOXL": time(13, 59), "SOXX": time(13, 59)}
CHASE_AT = {"IWM": time(14, 0), "SPY": spec.MARKET_CLOSE}        # 没成交时市价补单的时刻（SPY 收盘用 EOD 盘口）；#97 的档不补单
RAW_DTE = {"SOXL": 45, **dict.fromkeys(("NVDA", "TSLA", "AAPL", "AMZN", "GOOGL", "META", "MSFT"), 14)}   # 原始 option-eod 文件的 dte，没列 = 50
EXPIRY_BAND = 0.0025
VIX_MAX, TS_MAX = 30.0, 1.0
FILL_SLOTS = {(4, 1), (0, 1), (0, 2), (4, 2)}
LISTED = {0: date(2021, 10, 18), 1: date(2024, 4, 23), 2: date(2021, 10, 13)}     # IWM 各到期星期几的周度期权挂牌日
INDEX_FOR = {"IWM": "RUTW"}
CASH_INDEX = {"RUTW": "^RUT"}                                   # 现金交割，到期不买回
FOMC = frozenset(date.fromisoformat(d) for d in (
    "2020-01-29 2020-03-18 2020-04-29 2020-06-10 2020-07-29 2020-09-16 2020-11-05 2020-12-16 2021-01-27 2021-03-17 "
    "2021-04-28 2021-06-16 2021-07-28 2021-09-22 2021-11-03 2021-12-15 2022-01-26 2022-03-16 2022-05-04 2022-06-15 "
    "2022-07-27 2022-09-21 2022-11-02 2022-12-14 2023-02-01 2023-03-22 2023-05-03 2023-06-14 2023-07-26 2023-09-20 "
    "2023-11-01 2023-12-13 2024-01-31 2024-03-20 2024-05-01 2024-06-12 2024-07-31 2024-09-18 2024-11-07 2024-12-18 "
    "2025-01-29 2025-03-19 2025-05-07 2025-06-18 2025-07-30 2025-09-17 2025-10-29 2025-12-10 2026-01-28 2026-03-18 "
    "2026-04-29 2026-06-17 2026-07-29 2026-09-16 2026-10-28 2026-12-09 2027-01-27 2027-03-17 2027-04-28 2027-06-09 "
    "2027-07-28 2027-09-15 2027-10-27 2027-12-08").split())
_FOMC_SORTED = sorted(FOMC)


# ---- 纯函数（单测覆盖）----
def cap_table(c: float, scen=TAIL_SCEN) -> tuple:
    """分级上限：c × min(1, sqrt(max(IWM 跌幅, SPY 跌幅) / 12%))。"""
    return tuple(c * min(1.0, (max(a, b) / 0.12) ** 0.5) for a, b in scen)


def calm_caps(caps: tuple, tier: Tier, rv: float, scen=TAIL_SCEN) -> tuple:
    """Tier.cap_vol = (thr, hi)：跌幅 ≤ thr 的情景上限 × clip(τ / rv, 1, hi)；没设就原样返回。"""
    if tier.cap_vol is None:
        return caps
    thr, hi = tier.cap_vol
    g = min(max(tier.vol[0] / rv, 1.0), hi)
    return tuple(c * (g if max(a, b) <= thr + 1e-9 else 1.0) for c, (a, b) in zip(caps, scen))


def phase_line(tier: Tier, ref: float | None) -> float | None:
    """cap_phase 的高低分界：τ；Tier.phase_ref 给了就是 τ × RVn（ref），ref 算不出为 None。"""
    tau = tier.cap_phase[0]
    if tier.phase_ref is None:
        return tau
    return None if ref is None else tau * ref


def phase_caps(caps: tuple, tier: Tier, rv20: float | None, rv5: float | None, weekday: int | None = None,
               ref: float | None = None) -> tuple:
    """Tier.cap_phase = (τ, up, down)：波动在回落（rv5 ≤ rv20）时，rv20 ≥ 分界（phase_line）各情景上限 × up、低于 × down；
    扩张、没设或算不出原样返回。Tier.cap_phase_days 给了就只在这些星期几乘。"""
    if tier.cap_phase is None or rv20 is None or rv5 is None or rv5 > rv20:
        return caps
    if tier.cap_phase_days is not None and weekday not in tier.cap_phase_days:
        return caps
    line = phase_line(tier, ref)
    if line is None or calm_delta_of(tier, rv20, rv5, weekday, ref) is not None:
        return caps
    _, up, down = tier.cap_phase
    g = up if rv20 >= line else down
    return tuple(c * g for c in caps)


def calm_delta_of(tier: Tier, rv20: float | None, rv5: float | None, weekday: int | None, ref: float | None = None) -> float | None:
    """Tier.calm_delta：cap_phase 的低且回落阶段（rv20 < 分界且 rv5 ≤ rv20）、在所列星期几时返回改用的 Δ；否则 None。"""
    if tier.calm_delta is None or tier.cap_phase is None or rv20 is None or rv5 is None:
        return None
    line = phase_line(tier, ref)
    d, days = tier.calm_delta
    return d if line is not None and weekday in days and rv5 <= rv20 < line else None


def normal_gap(weekday: int, h: int) -> int:
    """h 个交易日正常对应的日历天数；实际跨度更长 = 中间有休市，不开。"""
    return h + 2 * ((weekday + h) // 5)


def gate_ok(s: Stream, t0: date, E: date, vix: float | None, vix3m: float | None, ts: bool = True) -> bool:
    if vix is None or vix > VIX_MAX:
        return False
    if ts and s.weekday == 4 and not (vix3m is not None and vix3m > 0 and vix / vix3m < TS_MAX):
        return False
    if s.h >= 2 and bisect_right(_FOMC_SORTED, E) > bisect_right(_FOMC_SORTED, t0):      # (t0, E] 里有 FOMC 决议日
        return False
    return True


def vol_mult(vol: tuple | None, rv: float | None) -> float:
    if vol is None:
        return 1.0
    tau, lo, hi = vol
    return min(max(tau / rv, lo), hi)


def put_greeks(K, call, b, a, T: float, df: float):
    """某一到期的链（numpy 列，行序同链）→ (put 行权价（升序）, bid, ask, Δ, 平价远期 F)；F 算不出为 None。
    只依赖链本身，与流的 Δ、宽度无关：同一时刻同一到期的几条流共用（IV 二分是选腿的大头）。"""
    F = forward_from_cols(K, call, b, a, df)
    if not np.isfinite(F):
        return None
    p = ~call
    K, b, a = K[p], b[p], a[p]
    if not np.all(K[1:] >= K[:-1]):                           # put 按行权价排（分钟快照已排好，稳定排序即原样）
        o = np.argsort(K, kind="stable")
        K, b, a = K[o], b[o], a[o]
    good = (b > 0) & (a > b)
    iv = np.full(len(K), np.nan)
    if good.any():
        iv[good] = implied_vol(((b + a) / 2)[good] / df, F, K[good], T, False)
    return K, b, a, put_delta(F, K, T, iv), F


def pick_strikes(g, delta: float, width: float):
    """在 put_greeks 的结果上选 (短腿, 长腿) 行权价：短腿 Δ 最接近 −delta（要 bid > 0），
    长腿 = 不高于 短腿 − width × F 的最高行权价。选不出为 None。"""
    K, b, _, dl, F = g
    cand = np.isfinite(dl) & (b > 0)
    if not cand.any():
        return None
    j = np.flatnonzero(cand)[np.argmin(np.abs(dl[cand] + delta))]
    Ks = float(K[j])
    lower = K[K <= Ks - width * F + 1e-9]
    if not len(lower) or lower.max() >= Ks:
        return None
    return Ks, float(lower.max())


def _expiry_forward_cols(arr, e, df: float) -> float:
    """chain_arrays 给的链里到期 e（day_number 天数）那组的平价远期。"""
    exp, K, call, b, a = arr
    m = exp == e
    return forward_from_cols(K[m], call[m], b[m], a[m], df)


def legs_of(sym: str, E: date, Ks: float, Kl: float):
    return (Leg(OptionContract(sym, E, Ks, "P"), -1), Leg(OptionContract(sym, E, Kl, "P"), +1))


@lru_cache(maxsize=4096)
def _terms(legs) -> tuple:
    """(标的, ((比例, 行权价, 是否 put, 乘数), …))：tail_qty 的热循环里不再逐腿取对象属性。"""
    return legs[0].contract.underlying, tuple((x.ratio, x.contract.strike, x.contract.right == "P", x.contract.multiplier)
                                              for x in legs)


def _payoff(terms, spot: float) -> float:
    """= combo_payoff（同样的逐项运算与 sum，结果逐位相同）。"""
    return sum(r * (max(k - spot, 0.0) if put else max(spot - k, 0.0)) * m for r, k, put, m in terms)


def _shock(u: str, px: float, di: float, ds: float, beta: dict | None) -> float:
    d = ds if u in ("SPY", "SPXW") else di
    return px * (1 - d * beta[u]) if beta and u in beta else px * (1 - d)


def tail_qty(legs, spots: dict, book, scen, caps, equity: float, memo: dict | None = None, beta: dict | None = None) -> int | None:
    """尾部预算允许的最多组数（None = 不受限）。book = [(腿, 组数)]；spots = 标的 → 参考价；beta = 标的 → k（Tier.adapt），该标的跌幅 × k。
    memo：同一 spots 下各持仓在各情景的每组到期价值（id(腿) → (腿, {情景序号: 值})）；同一时刻开几单时，账本里旧仓的值不用重算。
    调用方保证 memo 只在 spots 不变时复用；存腿对象本身并核对 is，id 被回收复用也不会取错。"""
    out = None
    u0, mine = _terms(legs)
    if memo is None:
        bk = [(q, None, *_terms(lg)) for lg, q in book]
    else:
        bk = []
        for lg, q in book:
            e = memo.get(id(lg))
            if e is None or e[0] is not lg:
                e = memo[id(lg)] = (lg, {})
            bk.append((q, e[1], *_terms(lg)))
    shocked = None if memo is None else memo.get("shocked")
    if shocked is None or shocked[0] is not spots or shocked[1] is not scen:
        shocked = (spots, scen, [{u: _shock(u, px, di, ds, beta) for u, px in spots.items()} for di, ds in scen])
        if memo is not None:
            memo["shocked"] = shocked
    for k, (sh, c) in enumerate(zip(shocked[2], caps)):
        pay = _payoff(mine, sh[u0])
        if pay >= 0:
            continue
        if memo is None:
            have = sum(q * _payoff(t, sh[u]) for q, _, u, t in bk)
        else:
            vals = []
            for q, m, u, t in bk:
                v = m.get(k)
                if v is None:
                    v = m[k] = _payoff(t, sh[u])
                vals.append(q * v)
            have = sum(vals)
        n = math.floor((c * equity + have) / -pay + 1e-9)
        out = n if out is None else min(out, n)
    return None if out is None else max(out, 0)


def exit_signal(credit: float, cost: float, tp: float | None, stop: float | None) -> str | None:
    gain = (credit - cost) / credit
    if tp is not None and gain >= tp:
        return "tp"
    if stop is not None and gain <= -stop:
        return "stop"
    return None


def stop_hit(credit: float, cost: float, stop: float | None) -> bool:
    """收盘停损：亏损 ≥ stop × 权利金。"""
    return stop is not None and (credit - cost) / credit <= -stop


def entry_limit(legs, bid, ask, k: float) -> float | None:
    """限价 = 中间价净价 + k × (对手价净价 − 中间价净价)，按 0.01 向少收（更易成交）的方向取整；有腿缺报价为 None。"""
    nat = float(executable_net(legs, bid, ask))
    mid = sum(x.ratio * (float(b) + float(a)) / 2 for x, b, a in zip(legs, bid, ask))
    if not (math.isfinite(nat) and math.isfinite(mid)):
        return None
    return math.ceil(round((mid + k * (nat - mid)) * 100, 6)) / 100


def fill_sym(s: Stream, sym: str, E: date, fill: bool) -> str | None:
    """IWM 到期 E 那个星期几还没挂牌、且 (星期几, h) ∈ FILL_SLOTS：fill 开 RUTW 补位，否则不开（None）；其余照旧。"""
    if sym == "IWM" and E < LISTED.get(E.weekday(), date.min) and (s.weekday, s.h) in FILL_SLOTS:
        return INDEX_FOR["IWM"] if fill else None
    return sym


def alt_of(s: Stream, tier: Tier) -> Stream | None:
    """Tier.alt：s 的 IWM 到期星期几还没挂牌（fill_sym 为 None）时改开的替身流；没列为 None。"""
    n = (tier.alt or {}).get(s.name)
    return None if n is None else STREAMS[n]


def needs_buyback(Ks: float, Kl: float, F: float, band: float = EXPIRY_BAND) -> bool:
    return Kl < F < Ks * (1 + band)


# ---- 插件 ----
class WeekdaySpreads(Strategy):
    """子类给 VARIANTS = {变体名: Tier}；构造参数是变体名。"""
    VARIANTS: dict = {}

    def __init__(self, variant: str | None = None):
        variant = variant or next(iter(self.VARIANTS))
        self.name, self.params = variant, {"variant": variant}
        self.tier = self.VARIANTS[variant]
        if self.tier.alt and self.tier.fill:
            raise ValueError("Tier.alt needs fill=False (the RUTW fill would take the same slot)")
        self.streams = [STREAMS[n] for n in self.tier.weights]
        self._xsyms = tuple(dict.fromkeys(s.sym for s in self.streams if s.sym not in ("IWM", "SPY")))   # #97 的其它标的
        t = self.tier
        if t.caps is not None:
            self.caps = dict(t.caps)                             # 星期几 → 各情景上限
        elif t.cap_c is not None:
            self.caps = dict.fromkeys(TAIL_WEEKDAYS, cap_table(t.cap_c, t.scen))
        else:
            self.caps = {}
        self.reset()

    def reset(self):
        self.meta: dict[int, tuple] = {}         # 持仓 id → (流, 标的)
        self.deferred: list = []
        self.chase: list = []                    # Tier.entry 没成交、等 CHASE_AT 市价补的单
        self._checked: set = set()               # 当天 15:50 已用分钟报价判断过到期买回的持仓
        self._day = None
        self._calendar = None
        self._tail_at, self._tail_memo = None, {}
        self._delta = None

    def needs(self):
        m = (ENTRY["IWM"], ENTRY["SPY"])
        if iwm_only(self.tier):              # 只做 IWM 的档不要 SPY / RUTW 的链：尾部参考价里的 SPY 退回前一日收盘，账上没有它的仓位
            return {"IWM": Need(14, m)}
        out = {"IWM": Need(14, m), "SPY": Need(14, m), "RUTW": Need(10, ())}
        for u in self._xsyms:                 # 开仓与到期日 15:50 的分钟快照；只有 EOD 的标的不要分钟
            out[u] = Need(14, tuple(sorted({ENTRY[u], EXPIRY_CHECK})) if u in ENTRY else (), RAW_DTE.get(u, 50))
        return out

    def tickers(self):
        return ("^VIX", "^VIX3M", "^IRX", "^RUT", "IWM", "SPY")

    def times(self, day):
        if self.tier.entry is not None and self.tier.entry[1]:
            return ENTRY["IWM"], CHASE_AT["IWM"], ENTRY["SPY"], spec.MARKET_CLOSE
        return ENTRY["IWM"], ENTRY["SPY"], spec.MARKET_CLOSE

    # ---- 当天的公共量（只依赖行情的走 view.cached，跨回测、跨策略复用）----
    def _start_day(self, bt):
        v, t = bt.view, bt.now.date()
        self._day, self.deferred, self.chase, self._checked = t, [], [], set()
        if self._calendar is None:
            self._calendar = v.calendar()                        # 休市安排事先公布，整段取一次
        cal = self._calendar
        self._i = bisect_left(cal, t)
        self._prev = cal[self._i - 1] if self._i > 0 else None
        rv = v.cached(("weekday.rv",), lambda: self._realized_vol(v, t)) if self.tier.vol is not None else None
        self._mult = vol_mult(self.tier.vol, rv)
        caps = self.caps.get(t.weekday())
        self._caps = None if caps is None else calm_caps(caps, self.tier, rv, self.tier.scen)    # None = 今天不查尾部预算
        self._delta = None                                                                         # None = 用流自己的 Δ
        if self.tier.cap_phase is not None and self._prev is not None:
            rv20, rv5 = self._iwm_rv(v, self._prev, 20), self._iwm_rv(v, self._prev, 5)
            ref = None if self.tier.phase_ref is None else self._iwm_rv(v, self._prev, self.tier.phase_ref)
            if self._caps is not None:
                self._caps = phase_caps(self._caps, self.tier, rv20, rv5, t.weekday(), ref)
            self._delta = calm_delta_of(self.tier, rv20, rv5, t.weekday(), ref)
        self._k, self._beta = {}, None
        if self.tier.adapt:
            for u in dict.fromkeys(s.sym for s in self.streams):
                self._k[u] = 1.0 if u == ANCHOR else v.cached(("weekday.k", u), lambda u=u: self._adapt_k(v, t, u))
            self._beta = {u: k for u, k in self._k.items() if u != ANCHOR} or None

    @staticmethod
    def _adapt_k(v, t: date, u: str) -> float | None:
        """Tier.adapt：截至前一交易日，标的与基准的 20 日已实现波动之比；日线不足 21 天为 None（不开）。"""
        rv = []
        for x in (u, ANCHOR):
            h = v.history(x, upto=t - timedelta(days=1)).tail(21)
            if h.height < 21:
                return None
            rv.append(rv20(h["date"].to_list(), h["close"].to_numpy(), SPLITS.get(x, ())))
        return adapt_k(*rv)

    @staticmethod
    def _realized_vol(v, t: date) -> float:
        """IWM、SPY 截至前一交易日的 20 日已实现波动（年化）的平均。"""
        lr = []
        for u in ("IWM", "SPY"):
            c = v.closes(u, upto=t - timedelta(days=1))[-21:]     # date < t
            x = np.diff(np.log(c))
            lr.append(float(np.sqrt(np.var(x, ddof=1) * 252)))
        return sum(lr) / len(lr)

    def _gate_rv(self, v, gday: date) -> float | None:
        """Tier.rv_gate：IWM 截至 gday（含）的 n 日已实现波动。"""
        return self._iwm_rv(v, gday, self.tier.rv_gate[0])

    @staticmethod
    def _iwm_rv(v, gday: date, n: int) -> float | None:
        """IWM 截至 gday（含）的 n 日已实现波动（rv_gate、cap_phase 共用）。"""
        def f():
            h = v.history(ANCHOR, upto=gday).tail(n + 1)         # 只转最后 n + 1 行（整段 to_list 是 O(历史长度)）
            return rv_n(h["date"].to_list(), h["close"].to_numpy(), n, SPLITS.get(ANCHOR, ()))
        return v.cached(("weekday.gate_rv", n, gday), f)

    @staticmethod
    def _run_z(v, gday: date, n: int) -> float | None:
        """Tier.run_gate：IWM 截至 gday（含）的 n 日标准化涨幅（run_z）。"""
        def f():
            h = v.history(ANCHOR, upto=gday).tail(max(n, 20) + 1)
            return run_z(h["date"].to_list(), h["close"].to_numpy(), n, SPLITS.get(ANCHOR, ()))
        return v.cached(("weekday.run_z", n, gday), f)

    @staticmethod
    def _rate(v, day) -> float:
        """day 及以前最后一个 ^IRX 收盘（年化）。"""
        def f():
            h = v.history("^IRX", upto=day)
            return float(h["close"][-1]) / 100 if h.height else 0.04
        return v.cached(("weekday.rate", day), f)

    def _E(self, s: Stream):
        cal, i = self._calendar, self._i
        if len(cal) <= i + s.h:
            return None
        E = cal[i + s.h]
        return E if (E - cal[i]).days <= normal_gap(s.weekday, s.h) else None

    def _spots(self, bt, at: time | None) -> dict:
        """尾部情景的参考价：盘中用该分钟最近到期的平价远期，收盘用当天收盘价；RUTW 用 ^RUT 按 IWM 同比例换算。"""
        # 缓存跨策略复用：有其它标的的档另算一份
        return bt.view.cached(("weekday.spots", at) + ((self._xsyms,) if self._xsyms else ()),
                              lambda: self._spots_at(bt, at))

    def _spots_at(self, bt, at: time | None) -> dict:
        v, t = bt.view, bt.now.date()
        out = {}
        for u in ("IWM", "SPY") + self._xsyms:
            px = None
            if at is not None:
                arr = v.chain_arrays(u, at)
                if arr is not None:
                    e0 = arr[0].min()                              # 最近到期（天数）
                    T = max((datetime.combine(from_day_number(e0), spec.MARKET_CLOSE) - bt.now).total_seconds(), 60) / 86400 / 365
                    px = _expiry_forward_cols(arr, e0, math.exp(-self._rate(v, self._prev or t) * T))
                    px = px if np.isfinite(px) else None
            if px is None:
                day = t if at is None else self._prev
                px = v.close(u, day) if day else None
            out[u] = px
        prev = self._prev
        rut, iwm = (v.close("^RUT", prev), v.close("IWM", prev)) if prev else (None, None)
        if rut and iwm and out.get("IWM"):
            out["RUTW"] = rut * out["IWM"] / iwm
        return out

    def _book(self, today: date):
        return [(p.legs, p.qty) for p in self._bt.book.positions.values() if p.expiration > today]

    # ---- 回调 ----
    def on_time(self, bt):
        self._bt = bt
        t, at = bt.now.date(), bt.now.time()
        if self._day != t:
            self._start_day(bt)
        if at == EXPIRY_CHECK:
            self._expiry(bt, minute=True)
        for s in self.streams:
            if s.weekday == t.weekday() and entry_at(s) == at:
                self._open(bt, s, None if at == spec.MARKET_CLOSE else at)      # 收盘开 = 用 EOD 盘口
        if at == CHASE_AT["IWM"] and self.chase:
            self._chase(bt, "IWM")
        if at == spec.MARKET_CLOSE:
            self._expiry(bt, minute=False)
            self._chase(bt, "SPY")
            for s, sym, w in self.deferred:
                self._open(bt, s, None, sym, w)
            self._exits(bt)

    def _open(self, bt, s: Stream, at: time | None, sym: str | None = None, weight: float | None = None):
        """weight：替身流（Tier.alt）用原流的比例；None = 取 Tier.weights[s.name]。"""
        v, t = bt.view, bt.now.date()
        weight = self.tier.weights[s.name] if weight is None else weight
        E = self._E(s)
        if E is None:
            return
        sym0 = sym or s.sym
        sym = fill_sym(s, sym0, E, self.tier.fill)
        if sym is None:
            alt = alt_of(s, self.tier)
            if alt is not None:
                self._open(bt, alt, at, None, weight)
            return
        if sym != sym0:
            if at is not None:
                self.deferred.append((s, sym, weight))
                return
        if not listed_ok(sym, E, self.tier.listed):
            return
        gday = self._prev if at is not None else t
        Eg = E if self.tier.hold is None else min(E, self._calendar[self._i + self.tier.hold])    # FOMC 只看实际持有到哪天
        if gday is None:
            return
        ok = rv_gate_ok(s, self.tier, self._gate_rv(v, gday) if self.tier.rv_gate else None)
        if ok is None:
            ok = gate_ok(s, t, Eg, v.close("^VIX", gday), v.close("^VIX3M", gday), self.tier.ts)
        if not ok:
            return
        if self.tier.run_gate is not None and not run_gate_ok(s, self.tier, self._run_z(v, gday, self.tier.run_gate[0])):
            return
        width = s.width
        if self.tier.adapt and sym != ANCHOR:
            k = self._k.get(sym)
            if k is None:
                return
            width = s.width * k
        # 选腿只依赖此刻的行情与流的参数（不依赖权益、持仓），按 (标的, 到期, Δ, 宽度) 跨回测、跨策略复用
        delta = s.delta if self._delta is None else self._delta          # Tier.calm_delta
        pick = v.cached(("weekday.pick", sym, E, delta, width, gday),
                        lambda: self._pick(v, sym, E, delta, width, at, gday))
        if pick == "defer":
            self.deferred.append((s, sym, weight))       # 当天没有分钟报价：改到收盘用 EOD 盘口
            return
        if pick is None:
            return
        legs, net = pick
        risk = max_loss(legs, net)
        qty = math.floor(weight * self._mult * bt.prev_equity / risk + 1e-9)
        book = bt.book
        qty = min(qty, math.floor((spec.MAX_INPLAY * book.equity() - book.inplay()) / risk + 1e-9))
        if self._caps is not None:
            spots = self._spots(bt, at)
            if any(spots.get(u) is None for u in ("IWM", "SPY", sym)):
                return
            if self._tail_at != (bt.now, at):                     # spots 按 (时刻, at) 定，换了就清 memo
                self._tail_at, self._tail_memo = (bt.now, at), {}
            cap = tail_qty(legs, spots, self._book(t), self.tier.scen, self._caps, bt.prev_equity, self._tail_memo, self._beta)
            if cap is not None:
                qty = min(qty, cap)
        if qty < 1:
            return
        tag = s.name if sym == s.sym else f"{s.name}~{sym.lower()}"
        if self.tier.entry is not None and at is not None:
            k, chase = self.tier.entry
            bid, ask = v.quotes([x.contract for x in legs], at)
            lim = entry_limit(legs, bid, ask, k)
            if lim is not None:
                f = bt.submit(Order(legs, qty, "limit", lim, tag, confirm=self.tier.entry_confirm), good_till=LIMIT_TILL[sym])
                unfilled = f is None and bt.events and bt.events[-1]["kind"] == "limit_unfilled"
                if f is not None:
                    self.meta[max(bt.book.positions)] = (s, sym)
                elif chase and unfilled:
                    self.chase.append((s, sym, legs, qty, tag))
                return
        f = bt.submit(Order(legs, qty, tag=tag))
        if f is not None:
            pid = max(bt.book.positions)
            self.meta[pid] = (s, sym)

    def _chase(self, bt, sym: str):
        """Tier.entry 的限价单没成交：在 CHASE_AT 按同样的腿和张数下市价单（在场上限照常由框架查）。"""
        keep = []
        for s, u, legs, qty, tag in self.chase:
            if u != sym:
                keep.append((s, u, legs, qty, tag))
                continue
            if bt.submit(Order(legs, qty, tag=tag)) is not None:
                self.meta[max(bt.book.positions)] = (s, u)
        self.chase = keep

    def _greeks(self, v, sym: str, E: date, at: time | None, gday: date):
        """此刻到期 E 的 put_greeks；"defer" = 盘中没有该到期的分钟报价；None = 算不出远期。几条流共用一份。"""
        arr = v.chain_arrays(sym, at)
        if arr is not None:
            exp, K, call, b, a = arr
            m = exp == day_number(E)
            arr = (K[m], call[m], b[m], a[m]) if m.any() else None
        if at is not None:
            if arr is None:
                return "defer"
            T = max((datetime.combine(E, spec.MARKET_CLOSE) - v.now).total_seconds(), 60) / 86400 / 365
        else:
            if arr is None:
                return None
            T = max((E - v.today).days, 0.5) / 365
        return put_greeks(*arr, T, math.exp(-self._rate(v, gday) * T))

    def _pick(self, v, sym: str, E: date, delta: float, width: float, at: time | None, gday: date):
        """此刻为到期 E 选 put 价差并按对手价算净价。返回 (腿, 净价)；"defer" = 盘中没有该到期的分钟报价；None = 不开。"""
        g = v.cached(("weekday.greeks", sym, E, gday), lambda: self._greeks(v, sym, E, at, gday))
        if g is None or isinstance(g, str):
            return g
        ks = pick_strikes(g, delta, width)
        if ks is None:
            return None
        K, b, a = g[0], g[1], g[2]
        j = [np.flatnonzero(K == k)[-1] for k in ks]                 # 同一行权价重复时取链里最后一行
        legs = legs_of(sym, E, *ks)
        net = float(executable_net(legs, b[j], a[j]))
        if not np.isfinite(net) or net >= 0:
            return None
        return legs, net

    def _exits(self, bt):
        t = bt.now.date()
        for pid, p in list(bt.book.positions.items()):
            s, sym = self.meta.get(pid, (None, None))
            if s is None or p.expiration <= t or p.opened.date() >= t or len(p.legs) != 2:
                continue
            if hold_due(self._i, bisect_left(self._calendar, p.opened.date()), self.tier.hold):
                if bt.close(pid, kind="hold") is None:          # 长腿 bid = 0 卖不出：只买回短腿，长腿任其到期作废
                    short = next(x for x in p.legs if x.ratio < 0)
                    bt.close(pid, kind="hold_short", legs=(Leg(short.contract, +1),))
                continue
            bid, ask = bt.view.quotes([x.contract for x in p.legs])
            cost = float(executable_net(tuple(Leg(x.contract, -x.ratio) for x in p.legs), bid, ask))
            if not np.isfinite(cost):
                continue
            credit = -p.open_net
            why = exit_signal(credit, cost, s.tp, None)
            if why is None:
                c = cost
                if self.tier.stop_mid:
                    c = sum(-x.ratio * (float(b) + float(a)) / 2 for x, b, a in zip(p.legs, bid, ask))
                if np.isfinite(c) and stop_hit(credit, c, stream_stop(s, self.tier)):
                    why = "stop"
            if why:
                bt.close(pid, kind=why)

    @staticmethod
    def _expiry_forward(v, u: str) -> float | None:
        """到期日 15:50 当天到期那组的平价远期；没有分钟报价或算不出为 None。"""
        arr = v.chain_arrays(u, EXPIRY_CHECK)
        if arr is None:
            return None
        F = _expiry_forward_cols(arr, day_number(v.today), 1.0)
        return F if np.isfinite(F) else None

    def _expiry(self, bt, minute: bool):
        t = bt.now.date()
        for pid, p in list(bt.book.positions.items()):
            if p.expiration != t or len(p.legs) != 2 or (not minute and pid in self._checked):
                continue
            short = next(x for x in p.legs if x.ratio < 0)
            long_ = next(x for x in p.legs if x.ratio > 0)
            u = short.contract.underlying
            if u in CASH_INDEX:
                continue
            if minute:
                F = bt.view.cached(("weekday.expiry_fwd", u), lambda: self._expiry_forward(bt.view, u))
                if F is None:
                    continue
                self._checked.add(pid)
            else:
                F = bt.view.close(u, t)
                if F is None:
                    continue
            k = self._k.get(u) if self.tier.adapt and u != ANCHOR else None
            if needs_buyback(short.contract.strike, long_.contract.strike, F, EXPIRY_BAND if k is None else EXPIRY_BAND * k):
                bt.close(pid, kind="buyback" if minute else "buyback_eod", legs=(Leg(short.contract, +1),))
