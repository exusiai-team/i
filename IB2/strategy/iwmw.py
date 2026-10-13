"""IWMW（IWM 周末溢价）：现行最优档 VS15M5XRS3IM1W2 去掉与本质无关的部分，只留 IWM 周末波动率溢价这一件事（#41 记录 86）。

本质（记录 74–83）：周五卖 IWM 周二到期的 put 价差，收周末那两天定价偏高的时间价值；张数由尾部预算决定
（同跌情景下在场仓位的到期亏损 ≤ 分级上限 × 权益），不由比例决定。
  iwm_fri2_d25_w2   周五 13:30 → 周二，Δ 0.25，宽 2%     主力：已了结盈利的 85% 以上
  iwm_mon1_d25_w2   周一 13:30 → 周二，Δ 0.25，宽 2%     周一用 iwm_fri2 剩下的预算，同一个周二到期
其余照现行档：VIX ≤ 30、周五另要 VIX / VIX3M < 1、持有期内没有 FOMC；IWM 限价开仓（中间价 + 0.5 × 半个对手价差，挂到 13:59）；
收盘停损 3 倍权利金；到期日 15:50 离短腿 < 0.25% 只买回短腿；IWM 周二到期挂牌（2024-04-23）前不开、不用 RUTW 补位。

去掉的（逐步拆解见记录 86）：
  - SPY 两条流 spy_fri2 / spy_fri5：挂牌后基本中性（记录 80）；
  - iwm_mon2_d10_w8：每单位预算的溢价约 0（记录 75），全段已了结 +$3.5k；
  - 混合 IWM / SPY 的尾部情景：只剩 IWM 同跌 2%–12%，上限 c = 0.5 分级（与现行档的 4% / 3% 卡点相同）；
  - 按 IWM、SPY 20 日波动反向定仓：iwm_fri2 的张数 99% 卡在尾部预算，这个倍数对它不起作用（记录 85）。
比例沿用现行档的数（VS1 × 1.5 后删周四流按比例回填）：只在尾部预算没卡住时起作用，例如周末没有 iwm_fri2 时的 iwm_mon1。"""
from dataclasses import replace
from datetime import date

from scripts import spec
from scripts.plugin.weekday import VOL, XK, Tier, WeekdaySpreads, xname

W = {"iwm_mon1_d25_w2": 0.4115, "iwm_fri2_d25_w2": 0.4864}
SCEN = tuple((d, d) for d in (0.02, 0.03, 0.04, 0.047, 0.06, 0.08, 0.10, 0.12))      # IWM 同跌（第二个数是 SPY，账上没有 SPY）
CORE = Tier(W, 0.50, scen=SCEN, entry=(0.5, False), stop=3.0, fill=False)

VARIANTS = {"IWMW": CORE,
            # 记录 86 的逐步拆解：IWMWVT = 现行档去掉 SPY 两条流与 iwm_mon2；IWMWV = 再换成 IWM 同跌情景；IWMW = 再去掉波动倍数
            "IWMWV": replace(CORE, vol=VOL),
            "IWMWVT": replace(CORE, vol=VOL, scen=Tier({}).scen)}

# ---- #97：IWMW 搬到其它标的（结果见 RESULT2.md）----
# 照搬 IWMW 的比例、情景、上限、门槛、限价开仓、停损；按标的适配的只有下面几项，都只由标的自身的性质定：
#   宽度 = 2% × k、尾部情景跌幅 × k（k = XK，标的 20 日已实现波动中位数 / IWM 的）；名字末尾 R = 原样 2%、IWM 跌幅（拆解）；
#   到期结构：有周二到期的照搬 fri2 + mon1；只有周五到期的开周五 → 下周五、持有 2 个交易日（周二收盘）平（hold），
#   末尾 5 = 持有到下周五到期（邻域）；有周一到期、没有周二的开周五 → 周一（fri1）；
#   挂牌日（listed）：到期日清单里"此后每周都有"的起点（sellput/explore/xasset_w/listing.py），之前不开。
#   开仓时刻按数据：SPY / QQQ 15:50（QQQ 只有 15:00–16:00 的分钟报价）、SOXL / SOXX 13:30，只有 EOD 的收盘按 EOD 盘口市价开。
FRI, MON = W["iwm_fri2_d25_w2"], W["iwm_mon1_d25_w2"]
TUE = {"QQQ": date(2022, 11, 15), "SPY": date(2022, 11, 15)}
MON_LISTED = {"QQQ": date(2021, 5, 3), "GLD": date(2024, 9, 9), "SLV": date(2024, 9, 9), "TLT": date(2024, 9, 9),
              **dict.fromkeys(("NVDA", "TSLA", "AAPL", "AMZN", "GOOGL", "META", "MSFT"), date(2026, 2, 2))}


def _x(u: str, legs: dict, raw: bool = False, **kw) -> Tier:
    """legs：(星期几, h) → 比例。raw = 原样 2% 宽度、IWM 跌幅。"""
    k = 1.0 if raw else XK[u]
    return replace(CORE, weights={xname(u, wd, h, k): w for (wd, h), w in legs.items()}, beta=None if raw else {u: k}, **kw)


def _tue(u: str, **kw) -> dict:
    return dict(listed={u: {1: TUE[u]}}, **kw)


XV, XNOTES, XSTART, XGROUPS = {}, {}, {}, {}


def _add(group: str, name: str, tier: Tier, note: str, start: date):
    XV[name], XNOTES[name], XSTART[name] = tier, note, max(start, spec.S0)
    XGROUPS.setdefault(group, []).append(name)


for u in ("QQQ", "SPY"):
    _add(u, f"{u}W", _x(u, {(4, 2): FRI, (0, 1): MON}, **_tue(u)), "周五 → 周二 + 周一 → 周二，宽度、情景 × k", TUE[u])
    _add(u, f"{u}WR", _x(u, {(4, 2): FRI, (0, 1): MON}, raw=True, **_tue(u)), "同上，原样 2% 宽度、IWM 跌幅（拆解）", TUE[u])
    _add(u, f"{u}WF1", _x(u, {(4, 1): FRI, (0, 1): MON}, listed={u: {0: MON_LISTED.get(u, spec.S0), 1: TUE[u]}}),
         "周五 → 周一 + 周一 → 周二（邻域：周一到期挂牌更早）", MON_LISTED.get(u, spec.S0))
SOXL_WEEKLY = date(2021, 9, 17)
_add("SOXL", "SOXLW", _x("SOXL", {(4, 5): FRI}, hold=2), "周五 → 下周五，周二收盘平", SOXL_WEEKLY)
_add("SOXL", "SOXLW5", _x("SOXL", {(4, 5): FRI}), "周五 → 下周五，持有到期（邻域）", SOXL_WEEKLY)
_add("SOXL", "SOXLWR", _x("SOXL", {(4, 5): FRI}, raw=True, hold=2), "周五 → 下周五、周二收盘平，原样 2% 宽度、IWM 跌幅（拆解）", SOXL_WEEKLY)
_add("SOXX", "SOXXW", _x("SOXX", {(4, 5): FRI}, hold=2), "周五 → 下周五，周二收盘平（2025-06 前只有部分周有周五到期）", date(2025, 6, 20))
_add("SOXX", "SOXXW5", _x("SOXX", {(4, 5): FRI}), "周五 → 下周五，持有到期（邻域）", date(2025, 6, 20))
for u in ("GLD", "SLV", "TLT"):
    _add("EODM", f"{u}W", _x(u, {(4, 1): FRI}, listed={u: {0: MON_LISTED[u]}}), "周五收盘 → 周一到期（只有 EOD）", MON_LISTED[u])
for u, a in (("EEM", date(2023, 6, 1)), ("XLE", date(2023, 6, 1)), ("IBIT", date(2024, 11, 22))):
    _add("EODF", f"{u}W", _x(u, {(4, 5): FRI}, hold=2), "周五收盘 → 下周五，周二收盘平（只有 EOD）", a)
for u in ("NVDA", "TSLA", "AAPL", "AMZN", "GOOGL", "META", "MSFT"):
    _add("STK", f"{u}W", _x(u, {(4, 1): FRI}, listed={u: {0: MON_LISTED[u]}}), "周五收盘 → 周一到期（只有 EOD，2026 起）", MON_LISTED[u])
VARIANTS |= XV


class IWMW(WeekdaySpreads):
    VARIANTS = VARIANTS


STRATEGY = IWMW
