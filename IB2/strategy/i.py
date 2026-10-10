"""I 系：IWM 13:30 成交上重选的 5 条流；I1 / I15 / I2 = × 1 / 1.5 / 2。
机制在 scripts/plugin/weekday.py，这里只给参数。从 sellput/explore/opt/strategy.py 的 I 档迁来。
不按波动定仓；尾部上限 c = 0.35 / 0.50 / 0.65。"""
from scripts.plugin.weekday import Tier, WeekdaySpreads, scale

I1 = {"spy_fri5_d20_w8": 0.05, "iwm_mon1_d25_w8": 0.40, "iwm_mon2_d10_w8": 0.44, "spy_thu6_d20_w16": 0.70,
      "iwm_fri2_d25_w2": 0.29}
VARIANTS = {"I15": Tier(scale(I1, 1.5), 0.50), "I1": Tier(I1, 0.35), "I2": Tier(scale(I1, 2.0), 0.65)}


class I(WeekdaySpreads):  # noqa: E742
    VARIANTS = VARIANTS


STRATEGY = I
