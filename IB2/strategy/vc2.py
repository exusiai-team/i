"""VC2：V2 不变，平静时放宽小跌情景的尾部上限——跌幅 ≤ 8% 的情景上限 × clip(0.1763 / 20 日波动, 1, 1.5)。
机制在 scripts/plugin/weekday.py，这里只给参数。从 sellput/explore/opt/strategy.py 的 VC2 档迁来（用户决定收为观察档）。"""
from scripts.plugin.weekday import VOL, Tier, WeekdaySpreads, scale
from strategy.l import L1

VARIANTS = {"VC2": Tier(scale(L1, 2.0), 0.65, VOL, (0.08, 1.5))}


class VC2(WeekdaySpreads):
    VARIANTS = VARIANTS


STRATEGY = VC2
