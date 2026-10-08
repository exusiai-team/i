"""定稿：IWM/SPY 按星期几的 put 价差组合（只用真实期权 EOD 回测，见 f15–f17、g01–g12）。

每条流 = (标的, 开仓星期几, 到期 = 之后第 h 个交易日, 短腿 |Δ|, 长腿 = 短腿 − 宽度×F, 出场规则)，
只在开仓当天收盘 VIX ≤ 30 时开；中间夹节假日的长间隔不做（例：周五开、周一休市 → 不开）。
周五开的流另加期限结构门槛：开仓当天收盘 VIX / VIX3M ≥ 1（倒挂）不开（g06–g11）。
持有 ≥ 2 个交易日的流：持有期内有 FOMC 决议日不开（g17）。
单笔最大亏损 = rf × 当前权益；所有在场最大亏损合计 ≤ 100% 权益（按列出顺序抢额度）。

唯一口径 U（2026-10-08 起，ab_xasset/unified.py：IWM 周二到期挂牌前用 RUTW 补位、完整 FOMC 日历、扣到期买回短腿成本；$25k、slip 0.5）：
  C80G 稳健（默认）112.4% / −10.0%；B4G 进取（默认）214.8% / −18.1%；B4XG 放大（可选）268.1% / −20.8%；
  对照 B4 239.0% / −34.6%、B4X 300.2% / −39.3%、C 170.6% / −25.4%、C80 123.6% / −20.1%、A5 108.3% / −29.7%。
  下面各档的数字是旧口径（不含挂牌缺口、不扣到期成本）下的选参记录。

档位（原始比例只用 2023-06→2025-09-24 选出，倍数 SCALE 也按 IS 选；2025-09-25→2026-09 为样本外；$25k 整数张、无利息、slip 0.5）：
  A 稳健：125.5% / −11.6%；对手价 117.0% / −11.7%；样本外 REP 172% / −8.8%；$1M 132.7% / −11.9%
  A5 稳健（推荐）：A × 0.94 + iwm_fri2 吃 A 自己尾部预算的余量：129.8% / −10.9%；12 个条件年化、回撤、Sharpe 都优于 A（r2_cstruct/）
  A4    ：A 的 IWM 1 天流改宽 4%、同张数：124.4% / −11.7%；IWM 跳 −8% 时周末 −41%、周一 −55%（A 是 −68%、−84%）
  C 中间：A4 的结构、重仓周末：195.0% / −13.8%；对手价 181.0% / −13.7%；样本外 REP 236% / −7.6%；$1M 200.5% / −13.8%
  B 进取：230.6% / −19.6%；对手价 209.9% / −21.0%；样本外 REP 272% / −10.3%；$1M 219.3% / −19.7%
  B2 进取：236.2% / −16.8%；对手价 218.8% / −16.8%；样本外 REP 305% / −10.0%；$1M 255.1% / −17.1%
  B4 进取（推荐）：B3 + iwm_fri2 吃尾部预算余量：271.9% / −17.2%；对手价 252.1% / −17.8%；REP 368%；$1M 271.7% / −16.8%
  B3 进取：B2 × 1.14 + 持仓尾部预算：263.3% / −16.9%；对手价 246.3% / −16.9%；REP 359%；$1M 265.3% / −16.8%
  B4L 可选稳健：B4 的 iwm_fri1_w4 / iwm_mon2 做 0.15/0.20/0.25Δ 阶梯 + 细网格尾部不劣于 B4：271.5% / −17.4%；Sharpe 12/12 高于 B4；
        权重扰动的邻域里 Calmar 10% 分位高 5–8%（r1_robust/）
  C80 可选稳健：C × 0.80（README 回撤与 A5 对齐）：137.8% / −11.0%；补上 IWM 周二到期缺口后 128.7% / −19.9%（A5 116.2% / −30.2%；$100k / $1M 8 个条件中位）
尾部（到期损益公式，不是模拟，u03_tail_tiers.py）：跳 −3% 时 A 周末 −19%、周一 −27%；C 周末 −33%、周一 −23%；B 周末 −43%、周一 −25%。
VIX ≤ 30 时 IWM 2000 年以来最差一跳 −4.7%（sellput/README.md 二.3）。

跨标的验证（explore/ab_xasset/，参数原样搬到 SPY、QQQ、SPXW、RUTW、GLD、TLT、SLV 与 7 只大型股的真实 EOD 盘口）：
  周末流（周五→周一 / 周二）在 5 个权益指数上都显著；周一→周二最弱（同指数 RUTW 配对日只有 IWM 的 2/3，QQQ ≈ 0）；
  0.20Δ 只在罗素（IWM、RUTW）上接近 Calmar 高点，标普 / 纳指在 0.10–0.15Δ，> 0.20Δ 处处更差；GLD / TLT / SLV 与个股没有这个溢价。
  IWM 的周二到期 2024-04 才挂牌：iwm_mon1、iwm_mon1_w4、iwm_fri2 在此前一笔都没有，回测没见过 2024-02-13（CPI，^RUT −3.96% / IWM −4.11%）。
  用 RUTW 真实盘口补上这段，A5 / B4 的 $1M 回撤从 −11% / −17% 变成 −30% / −35%（ab_xasset/gapfill.py）。
上面的年化都没扣到期日处理（IBKR 规则，见 EXPIRY_BAND）的成本。按到期日真实收盘盘口计，$25k、slip 0.5 时
  A5 123.0%、C80 133.0%、C 186.8%、B4 260.7%、B4X 331.1%，回撤基本不变（ab_xasset/expiry_rule.py，MIN_0.25%）。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Stream:
    name: str
    sym: str
    weekday: int          # 0=周一 … 4=周五
    h: int                # 到期 = 开仓后第 h 个交易日
    delta: float          # 短腿 |Δ|
    width: float          # 长腿 = 短腿行权价 − width × F
    tp: float | None      # 止盈（赚到权利金的比例）；None = 持有到期

    @property
    def ts_gate(self) -> bool:
        """周五开的流（跨周末）要过期限结构门槛。"""
        return self.weekday == 4

    @property
    def fomc_gate(self) -> bool:
        """持有 ≥ 2 个交易日的流：持有期内有 FOMC 决议日就不开（g17）。"""
        return self.h >= 2


STREAMS = {
    "iwm_fri1": Stream("iwm_fri1", "IWM", 4, 1, 0.20, 0.08, None),     # 周五 → 周一到期（周末衰减）
    "iwm_mon1": Stream("iwm_mon1", "IWM", 0, 1, 0.20, 0.08, None),     # 周一 → 周二到期
    "iwm_mon2": Stream("iwm_mon2", "IWM", 0, 2, 0.20, 0.02, None),     # 周一 → 周三到期
    "iwm_fri1_w4": Stream("iwm_fri1_w4", "IWM", 4, 1, 0.20, 0.04, None),   # A4：同张数、宽 4%（远端尾部封顶）
    "iwm_mon1_w4": Stream("iwm_mon1_w4", "IWM", 0, 1, 0.20, 0.04, None),
    "iwm_fri2": Stream("iwm_fri2", "IWM", 4, 2, 0.20, 0.04, None),         # 周五 → 周二到期（B4：只吃尾部预算的余量）
    # B4L 行权价阶梯：iwm_fri1_w4 / iwm_mon2 的短腿另开 0.15Δ、0.25Δ 两档（其余同原流）
    "iwm_fri1_w4_d15": Stream("iwm_fri1_w4_d15", "IWM", 4, 1, 0.15, 0.04, None),
    "iwm_fri1_w4_d25": Stream("iwm_fri1_w4_d25", "IWM", 4, 1, 0.25, 0.04, None),
    "iwm_mon2_d15": Stream("iwm_mon2_d15", "IWM", 0, 2, 0.15, 0.02, None),
    "iwm_mon2_d25": Stream("iwm_mon2_d25", "IWM", 0, 2, 0.25, 0.02, None),
    "spy_fri1_w": Stream("spy_fri1_w", "SPY", 4, 1, 0.40, 0.08, None),
    "spy_fri5": Stream("spy_fri5", "SPY", 4, 5, 0.40, 0.02, 0.3),
    "spy_fri8": Stream("spy_fri8", "SPY", 4, 8, 0.40, 0.02, 0.3),
    "spy_thu6": Stream("spy_thu6", "SPY", 3, 6, 0.30, 0.02, 0.3),
    "spy_thu8": Stream("spy_thu8", "SPY", 3, 8, 0.30, 0.02, 0.3),
}

# 权重：f15–f17 在 P0+DEV 上选出的原始比例 × 档位倍数（g17：加了 FOMC 规则后回撤变小，按 IS 回撤不超过原档选倍数）
_A0 = {"iwm_fri1": 0.72, "iwm_mon1": 0.78, "iwm_mon2": 0.10, "spy_thu6": 0.02}
_A40 = {"iwm_fri1_w4": 0.357, "iwm_mon1_w4": 0.399, "iwm_mon2": 0.10, "spy_thu6": 0.02}   # 宽 4%、同张数（g05、g12）
_B0 = {"iwm_fri1": 0.80, "iwm_mon1": 0.74, "iwm_mon2": 0.16, "spy_fri1_w": 0.18, "spy_fri5": 0.15,
       "spy_thu6": 0.08, "spy_thu8": 0.02}     # spy_fri8（0.08）在 $25k 整数张下周五额度已满、从未成交，删掉
SCALE = {"A": 1.10, "A4": 1.10, "B": 0.90}
TIERS = {name: {n: round(rf * SCALE[name], 4) for n, rf in w.items()} for name, w in (("A", _A0), ("A4", _A40), ("B", _B0))}
# C 中间档（g26）：只用 A4 的结构、重仓周末（周末溢价最厚）；在"每个跳空幅度的周末 / 周一亏损都不超过 B、IS 回撤不超过 B"的约束下
# 取 IS 年化最高的一组。额度顺序：周五在前。
TIERS["C"] = {"iwm_fri1_w4": 0.60, "iwm_mon1_w4": 0.30, "iwm_mon2": 0.144, "spy_thu6": 0.072}
# B2 进取档（g27）：C 的 IWM 宽 4% 流 + 少量宽 8% 流 + B 的 SPY 流，成对爬山（尾部处处不超过 B、$1M 的 IS 各项不差于 B）
# 得到的比例 × 1.05。额度顺序：周五 IWM、周五 SPY、周一、周四。
_B2 = {"iwm_fri1": 0.10, "iwm_fri1_w4": 0.52, "spy_fri1_w": 0.03, "spy_fri5": 0.07,
       "iwm_mon1": 0.06, "iwm_mon1_w4": 0.30, "iwm_mon2": 0.144, "spy_thu6": 0.032}
TIERS["B2"] = {n: round(rf * 1.05, 4) for n, rf in _B2.items()}
# B3 进取档（b3/select_k.py）：B2 × 1.14 + 持仓尾部预算（tail.py）。周五、周一开新单时，存续旧仓 + 今天已下新单 + 本单
# 在 TAIL_SCEN 每个 (IWM 跌幅, SPY 跌幅) 下的到期内在价值 ≥ −上限 × 权益，超出就削张数。
# 上限 = B2 同一开仓日（周五 = 周末组，含周四开的仓；周一）在 12 个回测条件里账本出现过的最坏值：每个时段的尾部都不比 B2 更差，
# B2 自己永远不被削。k 取 12 个条件下都比"B2 统一缩放"更有效率（同回撤年化更高）的点里最稳的一个。周四不设预算。
TIERS["B3"] = {n: rf * 1.14 for n, rf in TIERS["B2"].items()}      # 不再舍入：与 b3/select_k.py 的选参完全一致
TAIL_SCEN = ((0.02, 0.02), (0.03, 0.03), (0.047, 0.047), (0.06, 0.06), (0.08, 0.08), (0.10, 0.10), (0.12, 0.12),
             (0.02, 0.01), (0.04, 0.02), (0.06, 0.03), (0.01, 0.03))
TAIL_CAP = {"B3": {0: (0.3068, 0.4838, 0.6337, 0.6762, 0.6922, 0.7063, 0.7063, 0.2468, 0.5605, 0.6689, 0.1572),
                   4: (0.2977, 0.4691, 0.7259, 0.7961, 0.8307, 0.8587, 0.8615, 0.2505, 0.5994, 0.781, 0.1873)}}
# B4 进取档（b4_streams/、b4/verify.py）：B3 + iwm_fri2 排在最后，只用 B3 周五剩下的尾部预算（上限不变）。
# 权重 0.05 / 0.10 / 0.20 结果几乎相同（成交量由预算余量决定），取 0.10。
TIERS["B4"] = {**TIERS["B3"], "iwm_fri2": 0.10}
TAIL_CAP["B4"] = TAIL_CAP["B3"]
# B4X 可选放大档（b6_calmar/）：B4 × 1.1，尾部上限改为"任何情景在场亏损 ≤ 95% 权益"（周一、周四、周五都设），
# 情景 = TAIL_SCEN + 1990 年以来 B4 会开仓的窗口里真实出现过的最坏联合跌幅（1997-10-24 周末、2022-06-10 周末、
# 2020-02-21 与 2002-06-28 周五→周二、2020-05-11 周一→周三）。回撤收益比高于 B4，但历史最坏周末可能亏到 95% 权益。
TIERS["B4X"] = {n: rf * 1.1 for n, rf in TIERS["B4"].items()}
TAIL_SCEN_BY_TIER = {"B4X": TAIL_SCEN + ((0.0612, 0.0687), (0.0476, 0.0388), (0.0636, 0.0628), (0.0644, 0.0422),
                                          (0.0666, 0.0376))}
TAIL_CAP["B4X"] = {wd: (0.95,) * len(TAIL_SCEN_BY_TIER["B4X"]) for wd in (0, 3, 4)}
# B4L 稳健档（r1_robust/）：B4 的两条最大 IWM 流（iwm_fri1_w4、iwm_mon2）各自按 1:2:1 分到短腿 0.15 / 0.20 / 0.25Δ，
# 总权重、额度顺序位置与 B4 相同。点上与 B4 持平，权重 ±10% 扰动的邻域里 Calmar 与回撤都更稳。
# 0.25Δ 那一档离现价更近，浅跌时亏得比 B4 多，所以尾部预算换成细网格（同跌 1%–12% 步长 0.5%、SPY 跌一半、IWM 跌 1% / SPY 跌 2–4%）：
# 上限 = B4 在 12 个回测条件下周五组、周一组账本出现过的最坏值（r1_robust/dominance.py，向上取到 1bp）。
# B4 自己在这套上限下一张都不会被削；B4L 每个情景都不超过 B4 出现过的最坏值。
_LADDER = {"iwm_fri1_w4": ("iwm_fri1_w4_d15", "iwm_fri1_w4", "iwm_fri1_w4_d25"),
           "iwm_mon2": ("iwm_mon2_d15", "iwm_mon2", "iwm_mon2_d25")}
TIERS["B4L"] = {m: rf * share for n, rf in TIERS["B4"].items()
                 for m, share in (zip(_LADDER[n], (0.25, 0.5, 0.25)) if n in _LADDER else ((n, 1.0),))}
TAIL_SCEN_BY_TIER["B4L"] = (tuple((round(0.01 + 0.005 * i, 4),) * 2 for i in range(23))
                            + tuple((x, x / 2) for x in (0.02, 0.03, 0.04, 0.05, 0.06, 0.07, 0.08))
                            + ((0.01, 0.02), (0.01, 0.03), (0.01, 0.04), (0.047, 0.047)))
TAIL_CAP["B4L"] = {
    0: (0.0773, 0.1665, 0.2705, 0.3701, 0.4632, 0.5164, 0.5668, 0.6172, 0.6516, 0.6646, 0.6742, 0.6786, 0.6828, 0.6869,
        0.6911, 0.6953, 0.6995, 0.7036, 0.7059, 0.7059, 0.7059, 0.7059, 0.7059,
        0.2426, 0.4403, 0.5605, 0.6516, 0.6689, 0.6807, 0.6911, 0.1109, 0.1299, 0.1299, 0.6337),
    4: (0.0892, 0.1776, 0.2661, 0.3595, 0.4443, 0.5253, 0.6083, 0.6973, 0.7748, 0.7868, 0.7961, 0.8052, 0.8136, 0.8217,
        0.8307, 0.8405, 0.8499, 0.8574, 0.8587, 0.8615, 0.8615, 0.8615, 0.8615,
        0.2505, 0.4215, 0.5983, 0.768, 0.781, 0.807, 0.8207, 0.1137, 0.1317, 0.1317, 0.7259)}
# A5 稳健档（r2_tiers/、r2_cstruct/）：A × 0.94 + iwm_fri2 排在最后，只吃 A 自己尾部预算的余量。
# 情景 = B4L 的细网格；上限 = A 在 12 个回测条件下周五组、周一组账本出现过的最坏值（向上取到 1bp），A 自己一张都不会被削，
# A5 每个跌幅都不超过 A 出现过的最坏值。A 的 IWM 流宽 8%，深跌情景先触顶、浅跌情景有余量，宽 4% 的 iwm_fri2 正好填浅跌那段。
# k 按事先定的规则选（12 个条件对 A 年化高且回撤不深的个数最多，并列取对 A 统一缩放前沿的最小优势最大）：0.90–0.98 都是 12/12，取 0.94。
TIERS["A5"] = {**{n: rf * 0.94 for n, rf in TIERS["A"].items()}, "iwm_fri2": 0.10}
# C80 可选稳健档（explore/ab_xasset/）：C × 0.80，k 取 README 12 个条件回撤中位与 A5 最接近的一档（0.02 步长）。
# 依据是跨标的验证：周末流到处成立，周一→周二最弱且 IWM 回测缺了 2024-04 前的那段；A5 把最深的尾部放在周一（宽 8%、单笔 80.7%）。
# README 口径年化 12/12 高于 A5、回撤 3/12 不深于 A5（最多深 0.48pp）；补缺口口径 8/8 双优、回撤浅约 10pp；
# 两个周段里较差的那个，在 IWM 跌 2%–12% 的每个情景都不比 A5 深（周末单看比 A5 深 6–14pp，是 R2 否掉 C × k 的原因）。
TIERS["C80"] = {n: rf * 0.80 for n, rf in TIERS["C"].items()}
# B4G / C80G 可选档（ab_xasset/r3_*.py）：父档的周一→周二流（iwm_mon1、iwm_mon1_w4）× 0.25，其余流、额度顺序、尾部预算不变。
# 依据：同一罗素指数 RUTW 全段（含 2024-02-13）每 1 美元风险 周一→周二 +0.49%，周末 +2.36%；IWM 的 +1.6% 只来自 2024-04 后没有跳空的那段。
# 两个口径的回撤一致（B4G $25k README 221.1% / −18.2%、补缺口 220.3% / −18.3%；B4 补缺口 251.7% / −34.4%），周末账本与父档相同、周一账本浅得多；
# 代价是 README 口径年化低约 45pp（C80G 约 20pp）。README 口径不晋级，补缺口口径下 Calmar 最高。
TIERS["B4G"] = {n: rf * (0.25 if n in ("iwm_mon1", "iwm_mon1_w4") else 1.0) for n, rf in TIERS["B4"].items()}
TAIL_CAP["B4G"] = TAIL_CAP["B4"]
TIERS["C80G"] = {n: rf * (0.25 if n in ("iwm_mon1", "iwm_mon1_w4") else 1.0) for n, rf in TIERS["C80"].items()}
# B4XG 可选放大档（ab_xasset/unified_g.py）：B4X 的周一→周二 × 0.25，尾部情景与"在场亏损 ≤ 95%"上限沿用 B4X。
# 唯一口径 U（ab_xasset/unified.py）$25k：268.1% / −20.8%（B4 239.0% / −34.6%，B4X 300.2% / −39.3%），6 个条件与邻域 100% 双优于 B4。
TIERS["B4XG"] = {n: rf * (0.25 if n in ("iwm_mon1", "iwm_mon1_w4") else 1.0) for n, rf in TIERS["B4X"].items()}
TAIL_SCEN_BY_TIER["B4XG"] = TAIL_SCEN_BY_TIER["B4X"]
TAIL_CAP["B4XG"] = TAIL_CAP["B4X"]
TAIL_SCEN_BY_TIER["A5"] = TAIL_SCEN_BY_TIER["B4L"]
TAIL_CAP["A5"] = {
    0: (0.0537, 0.1356, 0.2185, 0.3056, 0.387, 0.4431, 0.4979, 0.5551, 0.6089, 0.6627, 0.7164, 0.7702, 0.824, 0.8777,
        0.9315, 0.9853, 1.0244, 1.0283, 1.0333, 1.0367, 1.0367, 1.0367, 1.0367,
        0.2175, 0.3812, 0.4951, 0.6051, 0.7164, 0.824, 0.9315, 0.0612, 0.0655, 0.0655, 0.5766),
    4: (0.0474, 0.0967, 0.1491, 0.2007, 0.252, 0.3007, 0.349, 0.3977, 0.4466, 0.4955, 0.5444, 0.5933, 0.6422, 0.6911,
        0.74, 0.7892, 0.8327, 0.8398, 0.8426, 0.8449, 0.8449, 0.8449, 0.8449,
        0.146, 0.2445, 0.3442, 0.4452, 0.5444, 0.6422, 0.74, 0.0516, 0.0592, 0.0597, 0.4173)}


def tail_scen(tier: str) -> tuple:
    """该档位尾部预算用的情景（缺省 TAIL_SCEN）。"""
    return TAIL_SCEN_BY_TIER.get(tier, TAIL_SCEN)
VIX_MAX = 30.0
TS_MAX = 1.0          # 周五流：VIX / VIX3M ≥ 1 不开。长历史（^RUT 2006 起）这类周末跌 ≥ 3% 的频率 11.5%，其余 1.0%
MAX_UTIL = 1.0
# 到期日处理（IBKR 规则，ab_xasset/expiry_rule.py）：15:50–15:55 现价 < 短腿 × (1 + EXPIRY_BAND) 且 > 长腿时只买回短腿；
# 两腿都价外任其作废、两腿都价内任其行权对冲（IBKR 行权 / 被行权 $0 佣金）。各档的张数远超账户能承接的行权股票，
# 价差夹在两行权价之间时必须自己先平，否则 IBKR 会按到期后保证金不足强平。0.25% 覆盖 15:50→16:00 的 95% 分位涨跌，
# 也挡掉了样本里除 2025-04-02 盘后暴跌之外的全部盘后穿价。
EXPIRY_BAND = 0.0025

# FOMC 决议日（会议第二天，美东 14:00 公布）。历史来自 explore/events.parquet；之后的按美联储公布的日程
# （federalreserve.gov/monetarypolicy/fomccalendars.htm，2026-09-28 核对），每年年底补下一年。
FOMC_FUTURE = ["2026-10-28", "2026-12-09", "2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09",
               "2027-07-28", "2027-09-15", "2027-10-27", "2027-12-08"]
_FOMC: frozenset | None = None


def fomc_days() -> frozenset:
    global _FOMC
    if _FOMC is None:
        from datetime import date
        from pathlib import Path

        import polars as pl
        ev = pl.read_parquet(Path(__file__).resolve().parents[1] / "events.parquet")
        hist = set(ev.filter(pl.col("kind") == "FOMC")["d"].to_list())
        _FOMC = frozenset(hist | {date.fromisoformat(d) for d in FOMC_FUTURE})
    return _FOMC


def fomc_ok(s: "Stream", t0, E) -> bool:
    """持有期 (t0, E] 内没有 FOMC 决议日；1 天流不受限。"""
    if not s.fomc_gate:
        return True
    return not any(t0 < d <= E for d in fomc_days())


def ts_ok(s: Stream, vix: float, vix3m: float | None) -> bool:
    """期限结构门槛；拿不到 VIX3M 时按不通过处理（宁可少开）。"""
    if not s.ts_gate:
        return True
    return vix3m is not None and vix3m > 0 and vix / vix3m < TS_MAX


def normal_gap(weekday: int, h: int) -> int:
    """h 个交易日正常对应的日历天数（跨几个周末加几个 2 天）；实际跨度更长 = 中间有休市，不开。"""
    return h + 2 * ((weekday + h) // 5)


def backtest_spec(s: Stream) -> dict:
    """转换成回测引擎（final.gen_trades / strat.build）的参数，保证实盘与回测同一套选腿。"""
    rule = {} if s.tp is None else {"tp": s.tp}
    return {"cfg": {"sym": s.sym, "max_dte": 50, "spec": {"h": s.h, "max_gap": normal_gap(s.weekday, s.h), "put": (s.delta, s.width)},
                    "rule": rule},
            "entry": f"wd{s.weekday}_vix30" + ("_ts1" if s.ts_gate else ""), "scale": 1.0}
