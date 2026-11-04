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
# #97 记录 14：周五门槛换成 IWM 已实现波动（Tier.rv_gate）——前一交易日 IWM 20 日 RV ≥ 28% 就不开，周一流照查现行门槛
VARIANTS["IWMWG"] = replace(VARIANTS["IWMW"], rv_gate=(20, 0.28))
VARIANTS["IWMWG60"] = replace(VARIANTS["IWMW"], rv_gate=(60, 0.26))      # 同一机制换 60 日窗
# #115：全程只开替身流 iwm_fri1（周五 → 周一，同 Δ、同宽度、用 iwm_fri2 的比例），不开周一 → 周二；
#   IWM 周一到期 2021-10-18 挂牌起就是同一套规则，用来逐年看更长年份（含 2022 熊市）的稳健性。F1 = 只开周五 → 周一
for _b in ("IWMWG60", "IWMW"):
    VARIANTS[_b + "F1"] = replace(VARIANTS[_b], weights={"iwm_fri1_d25_w2": FRI})
# F2 = 只开周五 → 周二（iwm_fri2），不开周一 → 周二：周一流不再加仓，周五仓照 IWMWG60 的比例与尾部预算
VARIANTS["IWMWG60F2"] = replace(VARIANTS["IWMWG60"], weights={"iwm_fri2_d25_w2": FRI})
# FB = 只在周二到期挂牌前用替身流（Tier.alt），挂牌后照 IWMWG60：F1 的最大回撤（2024-08-05）在挂牌后，原档同一周末赚钱
VARIANTS["IWMWG60FB"] = replace(VARIANTS["IWMWG60"], alt={"iwm_fri2_d25_w2": "iwm_fri1_d25_w2"})
# #115 记录 3：F1 的大亏都在周一收盘结算在恐慌低点，同一周末周五 → 周二多一天权利金、吃到周二反弹，多数反而赚钱。
#   周二到期挂牌前没有周五 → 周二，改开周五 → 周三（IWM 周三到期 2021-10-13 起）：F3 持有到期，F3H 周二收盘整组平（Tier.hold）
VARIANTS["IWMWG60F3"] = replace(VARIANTS["IWMWG60"], weights={"iwm_fri3_d25_w2": FRI})
VARIANTS["IWMWG60F3H"] = replace(VARIANTS["IWMWG60F3"], hold=2)
# 满仓考察：FULL = 去掉尾部预算、两条流比例都取 1，张数只受框架在场上限（最大亏损合计 ≤ 权益）卡；
#   NT = 只去掉尾部预算、比例照旧（拆解：看两道卡各自起多大作用）
VARIANTS["IWMWG60NT"] = replace(VARIANTS["IWMWG60"], cap_c=None)
VARIANTS["IWMWG60FULL"] = replace(VARIANTS["IWMWG60NT"], weights=dict.fromkeys(VARIANTS["IWMWG60"].weights, 1.0))
# #121 IWM.md 6.4：尾部上限按 RV20 / τ 线性缩放（6.3，T158–T160 已否，代码已删）的失败出在波动扩张时加了仓
#   （2024-08-02 RV5 > RV20）。按波动所处阶段定倍数（Tier.cap_phase），τ = IS 里周五流开仓前 RV20 的中位数 0.184：
#   RV20 ≥ τ 且 RV5 ≤ RV20（高、在回落）三段都是每单位风险收益最高、最差单最浅 → × 1.5；RV20 < τ 且回落（越来越平静）
#   是 OOS 与挂牌前亏损集中处（IS 不差）→ × 0.5；扩张不动。RVC = 主变体，RVCU = 只放宽（拆解），FBRVC = 套到含 2022 的 FB
PHASE = (0.184, 1.5, 0.5)
VARIANTS["IWMWG60RVC"] = replace(VARIANTS["IWMWG60"], cap_phase=PHASE)
VARIANTS["IWMWG60RVCU"] = replace(VARIANTS["IWMWG60"], cap_phase=PHASE[:2] + (1.0,))
VARIANTS["IWMWG60FBRVC"] = replace(VARIANTS["IWMWG60FB"], cap_phase=PHASE)
# #121 IWM.md 6.4：阶段溢价只在周五流上（FB 周一流"高且回落"IS 15 笔亏 3、OOS 10 笔亏 5，均值 2.3% / 0.2%），
#   倍数只乘周五的上限（Tier.cap_phase_days）。周一上限不动，而它查的是在场全部仓位，周五仓放大时周一流自动让出额度
VARIANTS["IWMWG60RVC5"] = replace(VARIANTS["IWMWG60RVC"], cap_phase_days=(4,))
VARIANTS["IWMWG60FBRVC5"] = replace(VARIANTS["IWMWG60FBRVC"], cap_phase_days=(4,))
#   RVCD：低且回落的周五不减半，改用 Δ0.20 选短腿（Tier.calm_delta）。平静时 IV 低，Δ0.25 的短腿离现价太近，慢跌就穿；
#   FB 诊断（temp/r6/delta_phase.py）里这一阶段周五流 Δ0.20 的逐笔合计在 IS / OOS / 挂牌前都高于 Δ0.25 减半（29 / 7.7 / 13.8 对 18 / 2.2 / 7.8）。周一照 RVC
VARIANTS["IWMWG60RVCD"] = replace(VARIANTS["IWMWG60RVC"], calm_delta=(0.20, (4,)))
VARIANTS["IWMWG60FBRVCD"] = replace(VARIANTS["IWMWG60FBRVC"], calm_delta=(0.20, (4,)))
# #121 IWM.md 6.4：RVC 的绝对 τ 是刀刃（τ 换 0.16 / 0.21 全不成立）。高低改按 RV20 相对自己的 RV60 分（Tier.phase_ref），分界取自然的 1，
#   不拟合：FB 诊断里周五流"RV20 ≥ RV60 且回落"在分界 0.9 / 1.0 / 1.1 下三段都最好、最差单最浅。倍数照 RVC 的 1.5 / 0.5（事先定，不扫）
VARIANTS["IWMWG60RVR"] = replace(VARIANTS["IWMWG60"], cap_phase=(1.0, 1.5, 0.5), phase_ref=60)
VARIANTS["IWMWG60FBRVR"] = replace(VARIANTS["IWMWG60FB"], cap_phase=(1.0, 1.5, 0.5), phase_ref=60)
# 同杠杆对照（IWM.md 6.5）：c 统一放大到与候选同年化，用来检验阶段定仓是不是只是加杠杆。C55 配 RVC，FBC555 配 FBRVC，FBC51 配 FBRVR
VARIANTS["IWMWG60C55"] = replace(VARIANTS["IWMWG60"], cap_c=0.55)
VARIANTS["IWMWG60FBC555"] = replace(VARIANTS["IWMWG60FB"], cap_c=0.555)
VARIANTS["IWMWG60FBC51"] = replace(VARIANTS["IWMWG60FB"], cap_c=0.51)
# #121 第10轮（亏损单逐笔）：大亏一半出在急涨之后的平静回调（2026-05-15、08-14、2025-12-26、12-12、05-05）。急涨后 IV 被压，
#   Δ0.25 的短腿离现价更近，回调却没跟着变小。研究面（temp/r9/diag.parquet，2021-10 起）上开仓前 5 日涨幅 ÷（20 日日 σ × √5）> 1 的单
#   IS / OOS / 挂牌前 / 挂牌后、周五流 / 周一流都是每单位 ≈ 0、亏损率 20–36%（其余 0.06–0.09、约 10%）。
#   事先定：分界取自然的 1σ，不扫。Z = 主变体（两条流都查），FBZ = 套到 FB，ZF = 只查周五（拆解），Z15 = 分界 1.5σ（邻域）
VARIANTS["IWMWG60Z"] = replace(VARIANTS["IWMWG60"], run_gate=(5, 1.0, (4, 0)))
VARIANTS["IWMWG60FBZ"] = replace(VARIANTS["IWMWG60FB"], run_gate=(5, 1.0, (4, 0)))
VARIANTS["IWMWG60ZF"] = replace(VARIANTS["IWMWG60"], run_gate=(5, 1.0, (4,)))
VARIANTS["IWMWG60Z15"] = replace(VARIANTS["IWMWG60"], run_gate=(5, 1.5, (4, 0)))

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
