"""V 系：L 系的流与比例不变，按前一日 IWM / SPY 20 日已实现波动反向定仓（× 0.1763 / 波动，夹在 [0.5, 1.5]）；V1 / V15 / V2 = × 1 / 1.5 / 2。
机制在 scripts/plugin/weekday.py，这里只给参数。从 sellput/explore/opt/strategy.py 的 V 档迁来。尾部上限 c = 0.35 / 0.50 / 0.65。"""
from scripts.plugin.weekday import VOL, Tier, WeekdaySpreads, scale
from strategy.l import L1

VARIANTS = {"V15": Tier(scale(L1, 1.5), 0.50, VOL), "V1": Tier(L1, 0.35, VOL), "V2": Tier(scale(L1, 2.0), 0.65, VOL),
            # #41 记录 38：盘中开仓改限价单（中间价 + 0.5 × 半个对手价差，挂到 IWM 13:59 / SPY 15:59，没成交不追）
            "V15M5": Tier(scale(L1, 1.5), 0.50, VOL, entry=(0.5, False)), "V1M5": Tier(L1, 0.35, VOL, entry=(0.5, False)),
            "V2M5": Tier(scale(L1, 2.0), 0.65, VOL, entry=(0.5, False)),
            "V15M5S3": Tier(scale(L1, 1.5), 0.50, VOL, stop=3.0, entry=(0.5, False))}     # #41 记录 44：停损 3 倍


class V(WeekdaySpreads):
    VARIANTS = VARIANTS


STRATEGY = V
