"""B4G / B4XG（旧档）：B4 = B2 × 1.14 + iwm_fri2 排最后（只吃周五剩下的尾部预算），周一→周二流 × 0.25；B4XG = B4 × 1.1 再 × 0.25。
机制在 scripts/plugin/weekday.py，这里只给参数。从 sellput/explore/opt/strategy.py 的 B4G / B4XG 档迁来；不按波动定仓。
  B4G   尾部情景 = 前 11 个（同跌 2%–12%、IWM / SPY 分开跌），上限按开仓星期给：周一、周五各一组（B2 在 12 个回测条件里
        账本出现过的最坏值），周四不查
  B4XG  尾部情景 = 16 个，周一、周四、周五开仓时任何情景在场亏损 ≤ 95% 权益

九条流（额度顺序 = 列出顺序；IWM 流 Δ 0.20）：
  iwm_fri1 周五→周一 宽 8%，iwm_fri1_w4 宽 4%，spy_fri1_w SPY 周五→周一 Δ 0.40 宽 8%，spy_fri5 SPY 周五→下周五 Δ 0.40 宽 2% 止盈 30%，
  iwm_mon1 周一→周二 宽 8%，iwm_mon1_w4 宽 4%，iwm_mon2 周一→周三 宽 2%，spy_thu6 SPY 周四→第 6 个交易日 Δ 0.30 宽 2% 止盈 30%，
  iwm_fri2 周五→周二 宽 4%"""
from scripts.plugin.weekday import TAIL_SCEN, Tier, WeekdaySpreads
from strategy.c80g import monday_quarter

_B2 = {"iwm_fri1": 0.10, "iwm_fri1_w4": 0.52, "spy_fri1_w": 0.03, "spy_fri5": 0.07,
       "iwm_mon1": 0.06, "iwm_mon1_w4": 0.30, "iwm_mon2": 0.144, "spy_thu6": 0.032}
B2 = {n: round(rf * 1.05, 4) for n, rf in _B2.items()}
B4 = {**{n: rf * 1.14 for n, rf in B2.items()}, "iwm_fri2": 0.10}
B4X = {n: rf * 1.1 for n, rf in B4.items()}

SCEN_B3 = TAIL_SCEN[:11]
CAPS_B3 = {0: (0.3068, 0.4838, 0.6337, 0.6762, 0.6922, 0.7063, 0.7063, 0.2468, 0.5605, 0.6689, 0.1572),
           4: (0.2977, 0.4691, 0.7259, 0.7961, 0.8307, 0.8587, 0.8615, 0.2505, 0.5994, 0.781, 0.1873)}
VARIANTS = {"B4G": Tier(monday_quarter(B4), scen=SCEN_B3, caps=CAPS_B3),
            "B4XG": Tier(monday_quarter(B4X), caps=dict.fromkeys((0, 3, 4), (0.95,) * len(TAIL_SCEN)))}


class B4G(WeekdaySpreads):
    VARIANTS = VARIANTS


STRATEGY = B4G
