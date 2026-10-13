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
from datetime import date, time

from scripts import spec
from scripts.plugin.weekday import LISTED, VOL, Tier, WeekdaySpreads, xname

W = {"iwm_mon1_d25_w2": 0.4115, "iwm_fri2_d25_w2": 0.4864}
SCEN = tuple((d, d) for d in (0.02, 0.03, 0.04, 0.047, 0.06, 0.08, 0.10, 0.12))      # IWM 同跌（第二个数是 SPY，账上没有 SPY）
CORE = Tier(W, 0.50, scen=SCEN, entry=(0.5, False), stop=3.0, fill=False)
MON, FRI = W["iwm_mon1_d25_w2"], W["iwm_fri2_d25_w2"]

# ---- #97：一条规则覆盖各标的，IWMW 是它在 IWM 上的特例（结果见 RESULT2.md）----
# 和标的有关的量都按 k = 标的 / IWM 截至前一交易日的 20 日已实现波动逐日换算（Tier.adapt，机制在 plugin）：
#   宽度 = 2% × k，尾部情景里该标的跌幅 = IWM 情景 × k，到期买回带 = 0.25% × k；IWM 的 k ≡ 1。
#   比例、上限 c 按"每组最大亏损占权益"算：宽度随 k 变，张数自动按 1/k 变，在波动上等风险；
#   限价按各自盘口价差、停损按各自权利金，本来就随标的变；VIX、VIX / VIX3M、FOMC 是市场状态（IWMW 对 IWM 用的也是 S&P 的 VIX），照用。
# 到期结构按各标的的挂牌事实：规则本体是"周五 → 周二、周一 → 周二，持有到期"，只在该标的周二每周到期挂牌后开（TUE；
#   IWM 由 fill = False 按 plugin 的 LISTED 管）。没有周二每周到期的标的不适用本体，另列两种结构扩展（不在 IWMW 的规则里：
#   套到 IWM 上，挂牌前也会开仓）：只有周五每周到期 → 周五开下周五到期、持有 2 个交易日在周二收盘平（"F"）；
#   有周一、没有周二 → 周五 → 周一（"M"）。挂牌日 = 到期日清单里"此后每周都有"的起点（sellput/explore/xasset_w/listing.py）。
# 开仓时刻按数据：IWM / SOXL / SOXX 13:30，SPY / QQQ 15:50（QQQ 只有 15:00–16:00 的分钟报价），只有 EOD 的收盘按 EOD 盘口开。
TUE = {"IWM": LISTED[1], "QQQ": date(2022, 11, 15), "SPY": date(2022, 11, 15)}
MON_LISTED = {"GLD": date(2024, 9, 9), "SLV": date(2024, 9, 9), "TLT": date(2024, 9, 9),
              **dict.fromkeys(("NVDA", "TSLA", "AAPL", "AMZN", "GOOGL", "META", "MSFT"), date(2026, 2, 2))}
FRI_WEEKLY = {"SOXL": date(2021, 9, 17), "SOXX": date(2025, 6, 20), "EEM": date(2023, 6, 1), "XLE": date(2023, 6, 1),
              "IBIT": date(2024, 11, 22)}         # EEM / XLE 是 EOD 数据的起点（更早就有每周到期）


def rule(u: str, structure: str = "tue", **kw) -> Tier:
    """跨标的规则：structure = "tue"（本体）/ "fri" / "mon"（扩展）；kw 覆盖 Tier 字段（如 adapt=False 的照搬拆解）。"""
    if structure == "tue":
        legs, extra = {(0, 1): MON, (4, 2): FRI}, dict(listed={u: {1: TUE[u]}})
    elif structure == "fri":
        legs, extra = {(4, 5): FRI}, dict(hold=2)
    else:
        legs, extra = {(4, 1): FRI}, dict(listed={u: {0: MON_LISTED[u]}})
    return replace(CORE, weights={xname(u, wd, h): w for (wd, h), w in legs.items()}, **{"adapt": True, **extra, **kw})


VARIANTS = {"IWMW": rule("IWM"),
            # 记录 86 的逐步拆解：IWMWVT = 现行档去掉 SPY 两条流与 iwm_mon2；IWMWV = 再换成 IWM 同跌情景；IWMW = 再去掉波动倍数
            "IWMWV": replace(CORE, vol=VOL),
            "IWMWVT": replace(CORE, vol=VOL, scen=Tier({}).scen)}
# #97 记录 4 P2 / P3：日历精细化（Tier.cal）——长周末周五 → 周二也开、周五休市改周四开到下周二、半天市 12:30 开 / 12:50 到期检查
VARIANTS["IWMWC"] = replace(VARIANTS["IWMW"], cal=True)
# #97 记录 11：限价开仓分段让价（Tier.entry_steps）——先挂中间价，没成交再挂现行的 k = 0.5，挂单总时长不变（13:30–13:59）
VARIANTS["IWMWS"] = replace(VARIANTS["IWMW"], entry_steps=((0.0, time(13, 44)), (0.5, time(13, 59))))
VARIANTS["IWMWS3"] = replace(VARIANTS["IWMW"], entry_steps=((0.0, time(13, 39)), (0.25, time(13, 49)), (0.5, time(13, 59))))   # 邻域：三段
# #97 记录 14：周五门槛换成 IWM 已实现波动（Tier.rv_gate）——前一交易日 IWM 20 日 RV ≥ 28% 就不开，周一流照查现行门槛
VARIANTS["IWMWG"] = replace(VARIANTS["IWMW"], rv_gate=(20, 0.28))
VARIANTS["IWMWG60"] = replace(VARIANTS["IWMW"], rv_gate=(60, 0.26))      # 同一机制换 60 日窗

XV, XNOTES, XSTART, XGROUPS = {}, {}, {}, {}


def _add(group: str, name: str, tier: Tier, note: str, start: date):
    XV[name], XNOTES[name], XSTART[name] = tier, note, max(start, spec.S0)
    XGROUPS.setdefault(group, []).append(name)


for u in ("QQQ", "SPY"):
    _add(u, f"{u}W", rule(u), "规则本体：周五 → 周二 + 周一 → 周二，按 k 动态换算", TUE[u])
    _add(u, f"{u}WR", rule(u, adapt=False), "同上，照搬 IWMW 的数、不换算（拆解）", TUE[u])
for u, a in FRI_WEEKLY.items():
    _add("F", f"{u}WF", rule(u, "fri"), "扩展 F：周五 → 下周五、周二收盘平，按 k 动态换算", a)
for u, a in MON_LISTED.items():
    _add("M", f"{u}WM", rule(u, "mon"), "扩展 M：周五 → 周一，按 k 动态换算", a)
VARIANTS |= XV


class IWMW(WeekdaySpreads):
    VARIANTS = VARIANTS


STRATEGY = IWMW
