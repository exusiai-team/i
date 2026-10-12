"""定稿：IWM/SPY 按星期几的 put 价差组合（只用真实期权 EOD 回测，见 f15–f17、g01–g12）。

每条流 = (标的, 开仓星期几, 到期 = 之后第 h 个交易日, 短腿 |Δ|, 长腿 = 短腿 − 宽度×F, 出场规则)，
只在开仓当天收盘 VIX ≤ 30 时开；中间夹节假日的长间隔不做（例：周五开、周一休市 → 不开）。
周五开的流另加期限结构门槛：开仓当天收盘 VIX / VIX3M ≥ 1（倒挂）不开（g06–g11）。
持有 ≥ 2 个交易日的流：持有期内有 FOMC 决议日不开（g17）。
单笔最大亏损 = rf × 当前权益；所有在场最大亏损合计 ≤ 100% 权益（按列出顺序抢额度）。

默认档 DEFAULT_TIER = VS15（用户在待选里指定）；各档的状态与排名只看 IB2/RESULT.md 的榜单。
R 系（R1 / R15 / R2，13:30 开仓，见 TIERS["R1"] 的注释）是 2020 起长 EOD 上重选、再用 IWM 1 分钟报价验证过的，2026-10-09 曾是默认档；
  下面 C80G / B4G / B4XG 等旧档保留给研究代码对照。
候选对照：I1 / I15 / I2（同一选法改在 13:30 盘中成交上重选，收益更高、回撤更深，不是默认档），见 TIERS["I1"] 的注释；
  L1 / L15 / L2（同一选法在唯一口径 L 的完整执行上重选，L 上 Calmar 3.0–4.1，不是默认档），见 TIERS["L1"] 的注释；
  E1（三种选法各折选择的平均，回撤最浅），见 TIERS["E1"] 的注释；
  V1 / V15 / V2（L 系 + 按波动反向定仓，L 上 Calmar 4.1–4.9，不是默认档），见 VOL_SIZE 的注释；
  VS1 / VS15（选档加 SPY 周五→周二后重选 + V 系定仓；修正数据缺口后 L 全段 Calmar 4.33 / 4.76，VS15 为默认档），见 TIERS["VS1"] 的注释；
  VS15 等 7 档 2026-10-10 一度改成 VIX 灾难停损，同日修正数据缺口后撤回，仍是收盘 2 倍停损，见 VIX_STOP_TIERS 的注释；
  VSC15 / VC2（VS15 / V2 + 平静时放宽小跌情景的尾部上限；2026-10-09 退回观察，issue #41），见 CAP_VOL 的注释。

唯一口径 U（2026-10-08 起，ab_xasset/unified.py：IWM 周二到期挂牌前用 RUTW 补位、完整 FOMC 日历、扣到期买回短腿成本；$25k、slip 0.5）：
  C80G 稳健（旧默认）112.4% / −10.0%；B4G 进取（旧默认）214.8% / −18.1%；B4XG 放大 268.1% / −20.8%（2023-06 起的窗口；长 EOD 上回撤 −54% 到 −72%）；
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
VIX ≤ 30 时 IWM 2000 年以来最差一跳 −4.7%（.agents/notes/implemented/feature/2026-09-26-weekend-put-spread-iwm.md）。

跨标的验证（explore/ab_xasset/，参数原样搬到 SPY、QQQ、SPXW、RUTW、GLD、TLT、SLV 与 7 只大型股的真实 EOD 盘口）：
  周末流（周五→周一 / 周二）在 5 个权益指数上都显著；周一→周二最弱（同指数 RUTW 配对日只有 IWM 的 2/3，QQQ ≈ 0）；
  0.20Δ 只在罗素（IWM、RUTW）上接近 Calmar 高点，标普 / 纳指在 0.10–0.15Δ，> 0.20Δ 处处更差；GLD / TLT / SLV 与个股没有这个溢价。
  IWM 的周二到期 2024-04 才挂牌：iwm_mon1、iwm_mon1_w4、iwm_fri2 在此前一笔都没有，回测没见过 2024-02-13（CPI，^RUT −3.96% / IWM −4.11%）。
  用 RUTW 真实盘口补上这段，A5 / B4 的 $1M 回撤从 −11% / −17% 变成 −30% / −35%（ab_xasset/gapfill.py）。
上面的年化都没扣到期日处理（IBKR 规则，见 EXPIRY_BAND）的成本。按到期日真实收盘盘口计，$25k、slip 0.5 时
  A5 123.0%、C80 133.0%、C 186.8%、B4 260.7%、B4X 331.1%，回撤基本不变（ab_xasset/expiry_rule.py，MIN_0.25%）。
"""
from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Stream:
    name: str
    sym: str
    weekday: int          # 0=周一 … 4=周五
    h: int                # 到期 = 开仓后第 h 个交易日
    delta: float          # 短腿 |Δ|
    width: float          # 长腿 = 短腿行权价 − width × F
    tp: float | None      # 止盈（赚到权利金的比例）；None = 持有到期
    stop: float | None = None   # 收盘停损：开仓日之后、到期前的某次收盘（15:50 那一轮）平仓成本 ≥ (1 + stop) × 权利金就平；None = 不停损
    vix_stop: float | None = None   # VIX 灾难停损：开仓日之后、到期前的某个 15:50–15:55，VIX 此刻 > vix_stop 就整组平；None = 不用（见 STOP_BY_TIER）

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
    # R 系（2026-10-09，PR #15 改进轮的稳健候选：资金效率打分 + 扩网格 + 收盘 2 倍停损 + 分级尾部上限，盘中报价验证见 intraday/s8_cands.py）。
    # 名字后缀与研究里的 L_<开仓位>_d<Δ>_w<宽> 对应（ab_xasset/u_long_select.py）；stop 只对持有 ≥ 2 天的流有意义。
    "iwm_fri1_d25_w20": Stream("iwm_fri1_d25_w20", "IWM", 4, 1, 0.25, 0.20, None, 2.0),     # L_f1_d25_w20
    "iwm_mon1_d25_w8": Stream("iwm_mon1_d25_w8", "IWM", 0, 1, 0.25, 0.08, None, 2.0),       # L_m1_d25_w8
    "spy_thu6_d20_w16": Stream("spy_thu6_d20_w16", "SPY", 3, 6, 0.20, 0.16, 0.3, 2.0),      # L_st6_d20_w16（止盈 30%）
    "iwm_fri2_d20_w2": Stream("iwm_fri2_d20_w2", "IWM", 4, 2, 0.20, 0.02, None, 2.0),       # L_f2_d20_w2
    # I 系候选（2026-10-09，intraday/s12_resel.py：同一选法在 13:30 盘中成交上重选）新出现的流
    "spy_fri5_d20_w8": Stream("spy_fri5_d20_w8", "SPY", 4, 5, 0.20, 0.08, 0.3, 2.0),        # L_sf5_d20_w8（止盈 30%）
    "iwm_mon2_d10_w8": Stream("iwm_mon2_d10_w8", "IWM", 0, 2, 0.10, 0.08, None, 2.0),       # L_m2_d10_w8
    "iwm_fri2_d25_w2": Stream("iwm_fri2_d25_w2", "IWM", 4, 2, 0.25, 0.02, None, 2.0),       # L_f2_d25_w2
    # L 系候选（2026-10-09，intraday/s16_lsel.py：同一选法在唯一口径 L 的完整执行——IWM 13:30 + SPY 15:50——上重选）新出现的流
    "spy_thu6_d40_w16": Stream("spy_thu6_d40_w16", "SPY", 3, 6, 0.40, 0.16, 0.3, 2.0),      # L_st6_d40_w16（止盈 30%）
    # VS 系候选（2026-10-09，intraday/s22_sf2.py：选档加 SPY 周五→周二开仓位后重选）新出现的流
    "spy_fri2_d15_w2": Stream("spy_fri2_d15_w2", "SPY", 4, 2, 0.15, 0.02, None, 2.0),           # L_sf2_d15_w2
    # E1 候选（同一脚本：三种选法各折稳健选择的平均）另用到的流
    "iwm_fri1_d5_w2": Stream("iwm_fri1_d5_w2", "IWM", 4, 1, 0.05, 0.02, None, 2.0),             # L_f1_d5_w2
    "iwm_mon1_d25_w2": Stream("iwm_mon1_d25_w2", "IWM", 0, 1, 0.25, 0.02, None, 2.0),           # L_m1_d25_w2
    "iwm_mon2_d10_w20": Stream("iwm_mon2_d10_w20", "IWM", 0, 2, 0.10, 0.20, None, 2.0),         # L_m2_d10_w20
    "iwm_mon2_d5_w20": Stream("iwm_mon2_d5_w20", "IWM", 0, 2, 0.05, 0.20, None, 2.0),           # L_m2_d5_w20
    "iwm_mon2_d5_w8": Stream("iwm_mon2_d5_w8", "IWM", 0, 2, 0.05, 0.08, None, 2.0),             # L_m2_d5_w8
    "spy_fri1_d40_w16": Stream("spy_fri1_d40_w16", "SPY", 4, 1, 0.40, 0.16, None, 2.0),         # L_sf1_d40_w16
    "spy_fri1_d5_w2": Stream("spy_fri1_d5_w2", "SPY", 4, 1, 0.05, 0.02, None, 2.0),             # L_sf1_d5_w2
    "spy_thu6_d15_w16": Stream("spy_thu6_d15_w16", "SPY", 3, 6, 0.15, 0.16, 0.3, 2.0),          # L_st6_d15_w16（止盈 30%）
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
# R 系三档（2026-10-09 起的现行档，用户确认替换 C80G / B4G / B4XG）：同一组流与比例，R15 / R2 = R1 × 1.5 / 2（单笔 ≤ 1），
# 额度顺序 = 下面列出的顺序。尾部情景 = B4X 的 16 个；上限按跌幅分级：c × min(1, sqrt(max(IWM 跌幅, SPY 跌幅) / 12%))，
# 稳健 c = 0.35、进取 0.50、放大 0.65（同跌 3% 只准用一半），周一、周四、周五开仓时都查。
# 实盘 13:30 开仓（plan.py）；唯一口径 U 在分钟报价执行（13:30、门槛按开仓时已知值）下，2021-10-18 → 2026-09-23、$25k、slip 0.5：
#   R1 37.8% / −7.6%、R15 58.7% / −11.1%、R2 78.2% / −15.2%；保留段 2025-09-25 → 2026-09-23：57.2% / −5.8%、94.7% / −8.3%、127.1% / −12.2%。
#   EOD 全段 2020-12 → 2026-09：29.7% / −8.1%、46.4% / −11.5%、59.7% / −15.6%（ab_xasset/long/u_long_select_r3_{wide+eff+stop2+grade,lev}.json）。
_R1 = {"iwm_fri1_d25_w20": 0.39, "iwm_mon1_d25_w8": 0.43, "spy_thu6_d20_w16": 0.77, "iwm_fri2_d20_w2": 0.19}
TIERS["R1"] = dict(_R1)
TIERS["R15"] = {n: round(min(1.0, rf * 1.5), 4) for n, rf in _R1.items()}
TIERS["R2"] = {n: round(min(1.0, rf * 2.0), 4) for n, rf in _R1.items()}
for _t, _c in (("R1", 0.35), ("R15", 0.50), ("R2", 0.65)):
    TAIL_SCEN_BY_TIER[_t] = TAIL_SCEN_BY_TIER["B4X"]
    TAIL_CAP[_t] = {wd: tuple(_c * min(1.0, (max(a, b) / 0.12) ** 0.5) for a, b in TAIL_SCEN_BY_TIER[_t]) for wd in (0, 3, 4)}
# I 系三档（候选，不是默认档；用户 2026-10-09 要求加入作对照）：同一选法改在 13:30 盘中成交上重选（intraday/s12_resel.py，
# ab_xasset/long/u_long_select_r3_wide+eff+stop2+grade_i1330.json 的 FINAL 稳健），I15 / I2 = I1 × 1.5 / 2，尾部上限同 R 系。
# 13:30 执行、$25k、slip 0.5：保留段 65.3% / −9.5%、119.4% / −9.2%、169.7% / −12.3%（R 系 57.2% / −5.8%、94.7% / −8.3%、127.3% / −12.2%）；
#   全段 2020-12 → 2026-09 39.4% / −9.9%、60.6% / −16.4%、81.4% / −20.0%（R 系 35.3% / −8.5%、54.6% / −11.9%、72.2% / −15.4%）；
#   向前滚动 3 折连乘 ×2.54 / ×3.91 / ×5.47（R 系的选法 ×1.87 / ×2.55 / ×2.96），领先几乎全在 F3。收益更高、回撤更深，所以没换成默认。
_I1 = {"spy_fri5_d20_w8": 0.05, "iwm_mon1_d25_w8": 0.40, "iwm_mon2_d10_w8": 0.44, "spy_thu6_d20_w16": 0.70, "iwm_fri2_d25_w2": 0.29}
TIERS["I1"] = dict(_I1)
TIERS["I15"] = {n: round(min(1.0, rf * 1.5), 4) for n, rf in _I1.items()}
TIERS["I2"] = {n: round(min(1.0, rf * 2.0), 4) for n, rf in _I1.items()}
for _t, _r in (("I1", "R1"), ("I15", "R15"), ("I2", "R2")):
    TAIL_SCEN_BY_TIER[_t] = TAIL_SCEN_BY_TIER[_r]
    TAIL_CAP[_t] = TAIL_CAP[_r]
# L 系三档（候选，不是默认档）：同一选法（第 3 轮 + wide+eff+stop2+grade）在唯一口径 L 的完整执行下重选
# （IWM 流 13:30、SPY 三个开仓位的全部格子 15:50 盘中成交，intraday/l_spy1550.py；ab_xasset/long/u_long_select_r3_wide+eff+stop2+grade_L.json
# 的 FINAL 稳健），L15 / L2 = L1 × 1.5 / 2，尾部上限同 R 系。L 全段（2020-12 → 2026-09，$25k、slip 0.5，intraday/s16_lsel.py）：
#   L1 39.0% / −12.8%（Calmar 3.04）、L15 60.8% / −15.0%（4.06）、L2 88.4% / −25.1%（3.52）；同一执行下 R1 / R15 / R2 为 2.47 / 2.67 / 3.06。
#   比例在 2020-12 → 2025-09 上选，L 全段大半是训练期；向前滚动 3 折连乘 ×2.19 / ×3.16 / ×4.70（R 系的选法 ×1.56 / ×1.97 / ×2.14），领先主要在 F3。
_L1 = {"spy_fri5_d20_w8": 0.05, "iwm_mon1_d25_w8": 0.20, "iwm_mon2_d10_w8": 0.50, "spy_thu6_d40_w16": 0.24, "iwm_fri2_d25_w2": 0.26}
TIERS["L1"] = dict(_L1)
TIERS["L15"] = {n: round(min(1.0, rf * 1.5), 4) for n, rf in _L1.items()}
TIERS["L2"] = {n: round(min(1.0, rf * 2.0), 4) for n, rf in _L1.items()}
# E1（候选，低回撤）：M_EOD（R 系的选法）、M_1330（I 系）、M_L（L 系）三种选法在 F1 / F2 / F3 / FINAL 的稳健选择逐流取平均（共 12 组），
# 不另调比例，尾部上限同 R1。额度顺序 = 评估时的顺序（流名排序）。L 全段 30.1% / −10.2%（Calmar 2.93），最差一天 −10.2%（R1 −12.3%）；
# 向前滚动（每折只平均该折之前已有的选择）3 折连乘 ×1.79、最差一折回撤 −7.7%，是全部候选里最浅的；× 1.5 / 2 的 Calmar 2.47 / 2.58，不收。
TIERS["E1"] = {"iwm_fri1_d25_w20": 0.4475, "iwm_fri1_d5_w2": 0.0258, "iwm_fri2_d20_w2": 0.0158, "iwm_fri2_d25_w2": 0.0775,
               "iwm_mon1_d25_w2": 0.0367, "iwm_mon1_d25_w8": 0.0858, "iwm_mon2_d10_w20": 0.0833, "iwm_mon2_d10_w8": 0.0783,
               "iwm_mon2_d5_w20": 0.0833, "iwm_mon2_d5_w8": 0.2833, "spy_fri1_d40_w16": 0.0442, "spy_fri1_d5_w2": 0.0892,
               "spy_fri5_d20_w8": 0.1533, "spy_thu6_d15_w16": 0.1483, "spy_thu6_d20_w16": 0.5042, "spy_thu6_d40_w16": 0.0633}
# V 系（候选）：L1 / L15 / L2 的比例与尾部上限不变，当天全部新单再乘按波动反向定仓的倍数 vol_mult：
# clip(τ / X, 0.5, 1.5)，X = 开仓日前一交易日收盘为止 IWM 与 SPY 20 日已实现波动（对数收益、年化 √252）的平均，
# τ = 选参段 2020-12-01 → 2025-09-24 上 X 的中位数（不另调）。intraday/s18_invvol.py，L 全段（$25k、slip 0.5）：
#   V1 37.8% / −9.2%（Calmar 4.12）、V15 61.5% / −12.7%（4.85）、V2 85.9% / −17.5%（4.90）；同杠杆 L 系 3.04 / 4.06 / 3.52。
#   向前滚动（各折自己的比例与 τ）×2.24 / ×3.31 / ×4.85、最差一折回撤 −9.5% / −11.8% / −15.6%（L 系 ×2.19 / ×3.16 / ×4.70、−12.5% / −15.9% / −18.6%）；
#   保留段 86.3% / −9.3%、131.5% / −9.3%、198.9% / −10.9%（L 系 79.9% / −11.1%、118.4% / −14.2%、171.3% / −17.8%）。
VOL_SIZE = {}
for _t, _r in (("V1", "L1"), ("V15", "L15"), ("V2", "L2")):
    TIERS[_t] = dict(TIERS[_r])
    VOL_SIZE[_t] = (0.1763, 0.5, 1.5)                # (τ, 下限, 上限)
# VS 系（候选）：选档的开仓位加 SPY 周五→周二（U_VARIANT=wide+eff+stop2+grade+sf2 U_EXEC=L，
# ab_xasset/long/u_long_select_r3_wide+eff+stop2+grade+sf2_L.json 的 FINAL 稳健），VS15 = VS1 × 1.5，定仓与尾部上限同 V 系。
# intraday/s22_sf2.py，L 全段（$25k、slip 0.5）：VS1 41.4% / −8.9%（Calmar 4.66）、VS15 68.7% / −11.9%（5.79）；同杠杆 V 系 4.12 / 4.85。
#   以上本段数字都是修正 iq 分钟缓存缺口（2026-10-10）之前的；修正后 VS1 39.6% / −9.1%（4.33）、VS15 62.4% / −13.1%（4.76），见 intraday/out/s26_spec.csv。
#   向前滚动 ×2.59 / ×3.79、最差一折回撤 −9.5% / −11.8%（V 系 ×2.24 / ×3.31、同）；保留段 91.6% / −9.2%、115.8% / −13.0%（V 系 86.3% / −9.3%、131.5% / −9.3%）。
#   × 2 的 L Calmar 4.56 低于 V2 4.90，不收。额度顺序 = 下面列出的顺序（spy_fri2 排最后，同选档）。
#   注意：spy_fri2 在 L 全段只开 55 笔，40 笔在 2023（IWM 周二到期挂牌前）；2024 起尾部预算多半先被 iwm_fri2 用完，每年只开 2–5 笔。
#   相对 V 系的领先主要是 2023 年和 iwm_mon2 比例 0.50 → 0.13；VS15 保留段回撤比 V15 深 3.7pp。
# iwm_mon1_d25_w8 2026-10-10 一度去掉（#41 记录 24），同日修正 iq 缓存的数据缺口后按记录 28 的四条底线复查（#41 记录 29，
# intraday/e19_decide.py 的 old_exit_with_mon1）：收盘停损下去掉它 VS1 两种本金 IS / 全段年化与 Calmar 都降（$25k 全段 Calmar 4.33 → 4.20），
# VS15 $1M 也降（3.51 → 3.49），不满足底线 1，恢复原比例 0.22。它的成本余量薄（e18_slip.py），实盘不追价（CHASE_SLIP）。
_VS1 = {"spy_fri5_d20_w8": 0.05, "iwm_mon1_d25_w8": 0.22, "iwm_mon2_d10_w8": 0.13, "spy_thu6_d40_w16": 0.21, "iwm_fri2_d25_w2": 0.26,
        "spy_fri2_d15_w2": 0.19}
TIERS["VS1"] = dict(_VS1)
TIERS["VS15"] = {n: round(min(1.0, rf * 1.5), 4) for n, rf in _VS1.items()}
for _t in ("VS1", "VS15"):
    VOL_SIZE[_t] = VOL_SIZE["V1"]
# VSC15 / VC2（观察：用户 2026-10-09 在差一条标准的情况下收为候选；同日按实盘额度顺序重排后领先基本消失，退回观察，issue #41）：
#   VS15 / V2 的比例、定仓、尾部上限不变，
# 当天情景里 IWM、SPY 跌幅都 ≤ thr 的那几档上限再乘 clip(τ / rv20, 1, hi)（cap_mult；只放宽、不收紧，同跌 8% 以上与真实最坏联合跌幅不动）。
# VSC15 = (thr 4.7%, hi 1.25)、VC2 = (8%, 1.5)，τ 同 V 系。intraday/s25_capvol.py（每折训练段挑），L 全段（$25k、slip 0.5）：
#   VSC15 71.3% / −11.8%（Calmar 6.02）、VC2 95.1% / −17.4%（5.47）；同杠杆 VS15 5.79、V2 4.90。
#   保留段 134.1% / −9.7%（13.84）、242.4% / −13.4%（18.16），VS15 / V2 为 8.88 / 18.27。
#   没过事先定的标准：VSC15 向前滚动最差一折 −12.2%（VS15 −11.8%），VC2 保留段 Calmar 低 0.11。
#   代价在尾部：同跌 3% 的最坏情景 VSC15 −31%（VS15 −25%）、VC2 −49%；同跌 12% 不变。
TIERS["VSC15"] = dict(TIERS["VS15"])
TIERS["VC2"] = dict(TIERS["V2"])
VOL_SIZE["VSC15"] = VOL_SIZE["VC2"] = VOL_SIZE["V1"]
CAP_VOL = {"VSC15": (0.047, 1.25), "VC2": (0.08, 1.5)}   # (thr, hi)
for _t, _r in (("L1", "R1"), ("L15", "R15"), ("L2", "R2"), ("E1", "R1"), ("V1", "R1"), ("V15", "R15"), ("V2", "R2"),
               ("VS1", "R1"), ("VS15", "R15"), ("VSC15", "R15"), ("VC2", "R2")):
    TAIL_SCEN_BY_TIER[_t] = TAIL_SCEN_BY_TIER[_r]
    TAIL_CAP[_t] = TAIL_CAP[_r]
DEFAULT_TIER = "VS15"
# 按档改出场（2026-10-10，用户在 issue #41 的决策卡选"先改 VS15"）：VS15 除 spy_fri2 外的多天流去掉收盘 2 倍停损，
# 换成 VIX 灾难停损（开仓日之后、到期前某天 15:50–15:55 VIX > 30 就平；回测用当天 VIX 收盘，intraday/e9_stops.py 的 abs_vx_30）。
# spy_fri2（宽 2%、持有 2 天）保留收盘停损：它最坏的一笔在 VIX 19–22 的磨跌里，VIX 停损接不住（#41 记录 14 补）。
# 只改 VS15：同一条流在其它档仍是原出场；流名、几何、比例、定仓、尾部上限都不变。
# L 口径（IWM 13:30、SPY 15:50，slip 0.5）：
#   $1M 全段 Calmar 4.09 → 5.19、IS 63.9% / −17.6% → 65.1% / −14.4%、OOS 118.4% → 131.2%、同跌 3% −25.4%（不变）、同跌 12% −50%（不变）；
#   $25k 全段 Calmar 5.25 → 5.63、IS 60.0% / −12.5% → 60.6% / −12.6%、OOS 113.8% → 127.0%、同跌 3% −25.5% → −29.1%。
#   样本内 VIX 停损只在 2024-08-05 触发过一次（误报）；2020-02-21 开仓的 spy_fri5 不停损满亏、VIX 停损 −18%（同现行停损）。trials.csv T048。
# 2026-10-10 推到 L1 / L2 / V1 / V15 / V2 / VS1（#41 记录 24，用户："策略考量与 FWD 无关"，不再等 FWD）：
#   e9_acct_1m_vx.csv 的 abs_vx_30 在 7 档上 IS 年化都升、IS 回撤都浅（−2.2 到 −10.3pp）、OOS 都升，$1M 全段 Calmar +1.1 到 +2.6；
#   代价是 VS1 的同跌 3% −17.8% → −20.6%（其余档不变）。intraday/e19_decide.py 核对经 hook 的结果与 abs_vx_30 逐位相同。
# 2026-10-10 撤回（#41 记录 27 / 29，intraday/e20_index.py 发现的数据缺口）：iq 分钟缓存原先只留行权价 ≤ 1.04 × 当天收盘的 put，
#   崩盘日深度价内的短腿整天缺报价，ipaths 拿前一天的报价平推，收盘 2 倍停损在 2022 年慢跌里该触发的没触发，看起来像 VIX 停损更好。
#   修正后重跑（out/e19_decide[_1m].csv）：VIX 停损在 $1M 下 7 档全段 Calmar 都更低（VS15 3.49 → 2.67），$25k 下 5 档更低；
#   按记录 28 的底线（两种本金 IS / 全段年化与 Calmar 都不降），7 档全部退回收盘 2 倍停损。Stream.vix_stop 与 plan.py 的执行逻辑保留，不再有档使用。
VIX_STOP_TIERS: tuple = ()
STOP_BY_TIER = {t: {n: dict(stop=None, vix_stop=30.0) for n in TIERS[t] if STREAMS[n].h >= 2 and n != "spy_fri2_d15_w2"}
                for t in VIX_STOP_TIERS}   # 持有 1 天的流（iwm_mon1）本来就不触发停损，不改


def stream_of(tier: str, name: str) -> Stream:
    """某档实际用的流定义（STREAMS 加上 STOP_BY_TIER 的出场改动）。"""
    s = STREAMS[name]
    return replace(s, **STOP_BY_TIER[tier][name]) if name in STOP_BY_TIER.get(tier, {}) else s
# 开仓时刻（美东，plan.py 的 mode）：IWM 流 13:30（分钟报价验证过，intraday/s6_midday.py、s8_cands.py）；
# SPY 流仍 15:50：SPY 分钟报价（2020-01 起）下 13:30 不比 15:50 好（intraday/s9_spy.py、S14）。
ENTRY_TIME = {"IWM": "13:30", "SPY": "15:50", "SPXW": "15:50"}
# Section 1256 指数期权替代（intraday/e20_index.py，issue #41 记录 26 / 29）：spy_fri2 在张数够时改开 SPXW（同 Δ、同宽度比例、同出场）。
# 税前每笔 rr 配对比 SPXW / SPY：IS 1.02、OOS 1.05（去掉最好一笔 0.99 / 1.03），税前持平、税后（60/40 计税）约多 16%；现金结算、欧式，到期不用处理。
# 一张名义约 SPY 的 10 倍：张数 < INDEX_MIN_QTY 时取整损失超过 10%，退回 SPY（$25k 永远是 SPY）。
# spy_fri5 过了记录 26 的 0.86 门槛，但税前 IS 比 0.94 / 0.89 < 1，按记录 28 的底线 1（税前年化不降）不收；iwm_fri2 / iwm_mon2 / spy_thu6 不过 0.86。
INDEX_VEHICLE = {"spy_fri2_d15_w2": "SPXW"}
INDEX_UNDERLYING = {"SPXW": "SPY"}        # 尾部情景按这只 ETF 的跌幅冲击指数
INDEX_MIN_QTY = 10
TAIL_SCEN_BY_TIER["A5"] = TAIL_SCEN_BY_TIER["B4L"]
TAIL_CAP["A5"] = {
    0: (0.0537, 0.1356, 0.2185, 0.3056, 0.387, 0.4431, 0.4979, 0.5551, 0.6089, 0.6627, 0.7164, 0.7702, 0.824, 0.8777,
        0.9315, 0.9853, 1.0244, 1.0283, 1.0333, 1.0367, 1.0367, 1.0367, 1.0367,
        0.2175, 0.3812, 0.4951, 0.6051, 0.7164, 0.824, 0.9315, 0.0612, 0.0655, 0.0655, 0.5766),
    4: (0.0474, 0.0967, 0.1491, 0.2007, 0.252, 0.3007, 0.349, 0.3977, 0.4466, 0.4955, 0.5444, 0.5933, 0.6422, 0.6911,
        0.74, 0.7892, 0.8327, 0.8398, 0.8426, 0.8449, 0.8449, 0.8449, 0.8449,
        0.146, 0.2445, 0.3442, 0.4452, 0.5444, 0.6422, 0.74, 0.0516, 0.0592, 0.0597, 0.4173)}


def vol_mult(tier: str, rv: float | None) -> float:
    """V 系当天新单的定仓倍数（其余档 1）；rv = 前一交易日收盘为止 IWM 与 SPY 20 日已实现波动的平均（年化，如 0.18）。"""
    if tier not in VOL_SIZE:
        return 1.0
    if rv is None or not rv > 0:
        raise ValueError(f"{tier} 按波动定仓，要传前一交易日的 20 日已实现波动 rv20")
    tau, lo, hi = VOL_SIZE[tier]
    return min(max(tau / rv, lo), hi)


def cap_mult(tier: str, rv: float | None) -> tuple | None:
    """VSC15 / VC2 当天尾部上限逐情景的倍数（与 tail_scen(tier) 等长；其余档 None = 不变）；rv 同 vol_mult。"""
    if tier not in CAP_VOL:
        return None
    if rv is None or not rv > 0:
        raise ValueError(f"{tier} 的尾部上限按波动放宽，要传前一交易日的 20 日已实现波动 rv20")
    thr, hi = CAP_VOL[tier]
    g = min(max(VOL_SIZE[tier][0] / rv, 1.0), hi)
    return tuple(g if max(a, b) <= thr + 1e-9 else 1.0 for a, b in tail_scen(tier))


def rv20(closes: dict) -> float:
    """closes = {"IWM": [...], "SPY": [...]}：各自到前一交易日为止的收盘价（按日期升序，至少 21 个）→ vol_mult 要的 rv。"""
    import math
    out = []
    for c in closes.values():
        lr = [math.log(b / a) for a, b in zip(c[-21:-1], c[-20:])]
        m = sum(lr) / 20
        out.append(math.sqrt(sum((x - m) ** 2 for x in lr) / 19 * 252))
    return sum(out) / len(out)


def tail_scen(tier: str) -> tuple:
    """该档位尾部预算用的情景（缺省 TAIL_SCEN）。"""
    return TAIL_SCEN_BY_TIER.get(tier, TAIL_SCEN)
VIX_MAX = 30.0
TS_MAX = 1.0          # 周五流：VIX / VIX3M ≥ 1 不开。长历史（^RUT 2006 起）这类周末跌 ≥ 3% 的频率 11.5%，其余 1.0%
MAX_UTIL = 1.0
# 开仓改价的底线（实盘执行，不进回测；回测按 slip 0.5 成交）：限价 = mid − 0.5 × 半价差挂出，没成交时最多让到
# mid − CHASE_SLIP × 半价差（plan 输出 floor_credit_per_share），再不成交就当天不开。intraday/e18_slip.py：slip 0.5 → 1.0，
# iwm_mon1 / iwm_mon2 每 1 美元风险只剩 0.1%–0.3%（收支平衡滑点约 1.3–3.1），其余流收支平衡滑点 ≥ 9，所以这两条不追价。
CHASE_SLIP_DEFAULT = 1.0
CHASE_SLIP = {"iwm_mon1_d25_w8": 0.5, "iwm_mon2_d10_w8": 0.5}
# 到期日处理（IBKR 规则，ab_xasset/expiry_rule.py）：15:50–15:55 现价 < 短腿 × (1 + EXPIRY_BAND) 且 > 长腿时只买回短腿；
# 两腿都价外任其作废、两腿都价内任其行权对冲（IBKR 行权 / 被行权 $0 佣金）。各档的张数远超账户能承接的行权股票，
# 价差夹在两行权价之间时必须自己先平，否则 IBKR 会按到期后保证金不足强平。0.25% 覆盖 15:50→16:00 的 95% 分位涨跌，
# 也挡掉了样本里除 2025-04-02 盘后暴跌之外的全部盘后穿价。
EXPIRY_BAND = 0.0025

# FOMC 决议日（会议第二天，美东 14:00 公布）。历史来自 explore/events.parquet；之后的按美联储公布的日程
# （federalreserve.gov/monetarypolicy/fomccalendars.htm，2026-09-28 核对），每年年底补下一年。
FOMC_FUTURE = ["2026-10-28", "2026-12-09", "2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09",
               "2027-07-28", "2027-09-15", "2027-10-27", "2027-12-08"]
# events.parquet 从 2023-06-13 起；2020-01 → 2023-05 的事先公布的决议日给 2020 起的长 EOD 用（ab_xasset/u_long.py）。
# 2020-03 只记原定的 03-18（03-03、03-15 是临时会议，开仓时不可知）。这些日期都早于 2023-06，不影响 U 原窗口的任何一笔。
FOMC_PAST = ["2020-01-29", "2020-03-18", "2020-04-29", "2020-06-10", "2020-07-29", "2020-09-16", "2020-11-05", "2020-12-16",
             "2021-01-27", "2021-03-17", "2021-04-28", "2021-06-16", "2021-07-28", "2021-09-22", "2021-11-03", "2021-12-15",
             "2022-01-26", "2022-03-16", "2022-05-04", "2022-06-15", "2022-07-27", "2022-09-21", "2022-11-02", "2022-12-14",
             "2023-02-01", "2023-03-22", "2023-05-03"]
_FOMC: frozenset | None = None


def fomc_days() -> frozenset:
    global _FOMC
    if _FOMC is None:
        from datetime import date
        from pathlib import Path

        import polars as pl
        ev = pl.read_parquet(Path(__file__).resolve().parents[1] / "events.parquet")
        hist = set(ev.filter(pl.col("kind") == "FOMC")["d"].to_list())
        _FOMC = frozenset(hist | {date.fromisoformat(d) for d in FOMC_PAST + FOMC_FUTURE})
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
