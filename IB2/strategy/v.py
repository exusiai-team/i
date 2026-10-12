"""V 系：L 系的流与比例不变，按前一日 IWM / SPY 20 日已实现波动反向定仓（× 0.1763 / 波动，夹在 [0.5, 1.5]）；V1 / V15 / V2 = × 1 / 1.5 / 2。
机制在 scripts/plugin/weekday.py，这里只给参数。从 sellput/explore/opt/strategy.py 的 V 档迁来。尾部上限 c = 0.35 / 0.50 / 0.65。"""
from scripts.plugin.weekday import VOL, Tier, WeekdaySpreads, scale
from strategy.l import L1

VARIANTS = {"V15": Tier(scale(L1, 1.5), 0.50, VOL), "V1": Tier(L1, 0.35, VOL), "V2": Tier(scale(L1, 2.0), 0.65, VOL)}


class V(WeekdaySpreads):
    VARIANTS = VARIANTS


STRATEGY = V
