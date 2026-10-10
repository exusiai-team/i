"""VSC15：VS15 不变，平静时放宽小跌情景的尾部上限——跌幅 ≤ 4.7% 的情景上限 × clip(0.1763 / 20 日波动, 1, 1.25)。
机制在 scripts/plugin/weekday.py，这里只给参数。从 sellput/explore/opt/strategy.py 的 VSC15 档迁来（用户决定收为观察档）。"""
from scripts.plugin.weekday import VOL, Tier, WeekdaySpreads, scale
from strategy.vs15 import VS1

VARIANTS = {"VSC15": Tier(scale(VS1, 1.5), 0.50, VOL, (0.047, 1.25))}


class VSC15(WeekdaySpreads):
    VARIANTS = VARIANTS


STRATEGY = VSC15
