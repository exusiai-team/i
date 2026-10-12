"""E1：R、I、L 三种选法各折选择的平均（16 条流，额度顺序 = 流名排序）。
机制在 scripts/plugin/weekday.py，这里只给参数。从 sellput/explore/opt/strategy.py 的 E1 档迁来。不按波动定仓；尾部上限 c = 0.35。"""
from scripts.plugin.weekday import Tier, WeekdaySpreads

E1 = {"iwm_fri1_d25_w20": 0.4475, "iwm_fri1_d5_w2": 0.0258, "iwm_fri2_d20_w2": 0.0158, "iwm_fri2_d25_w2": 0.0775,
      "iwm_mon1_d25_w2": 0.0367, "iwm_mon1_d25_w8": 0.0858, "iwm_mon2_d10_w20": 0.0833, "iwm_mon2_d10_w8": 0.0783,
      "iwm_mon2_d5_w20": 0.0833, "iwm_mon2_d5_w8": 0.2833, "spy_fri1_d40_w16": 0.0442, "spy_fri1_d5_w2": 0.0892,
      "spy_fri5_d20_w8": 0.1533, "spy_thu6_d15_w16": 0.1483, "spy_thu6_d20_w16": 0.5042, "spy_thu6_d40_w16": 0.0633}
VARIANTS = {"E1": Tier(E1, 0.35)}


class E(WeekdaySpreads):
    VARIANTS = VARIANTS


STRATEGY = E
