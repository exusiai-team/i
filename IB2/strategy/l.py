"""L 系：IWM 13:30 + SPY 15:50 实盘执行上重选的 5 条流；L1 / L15 / L2 = × 1 / 1.5 / 2。
机制在 scripts/plugin/weekday.py，这里只给参数。从 sellput/explore/opt/strategy.py 的 L 档迁来。
不按波动定仓；尾部上限 c = 0.35 / 0.50 / 0.65。V 系（strategy/v.py）是同样的流和比例、加按波动定仓。"""
from scripts.plugin.weekday import Tier, WeekdaySpreads, scale

L1 = {"spy_fri5_d20_w8": 0.05, "iwm_mon1_d25_w8": 0.20, "iwm_mon2_d10_w8": 0.50, "spy_thu6_d40_w16": 0.24,
      "iwm_fri2_d25_w2": 0.26}
VARIANTS = {"L15": Tier(scale(L1, 1.5), 0.50), "L1": Tier(L1, 0.35), "L2": Tier(scale(L1, 2.0), 0.65)}


class L(WeekdaySpreads):
    VARIANTS = VARIANTS


STRATEGY = L
