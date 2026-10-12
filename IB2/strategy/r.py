"""R 系：长 EOD 上向前滚动选的 4 条流（IWM 周五→周一、周一→周二、周五→周二，SPY 周四）；R1 / R15 / R2 = × 1 / 1.5 / 2。
机制在 scripts/plugin/weekday.py，这里只给参数。从 sellput/explore/opt/strategy.py 的 R 档迁来。
不按波动定仓；尾部上限 c = 0.35 / 0.50 / 0.65。"""
from scripts.plugin.weekday import Tier, WeekdaySpreads, scale

R1 = {"iwm_fri1_d25_w20": 0.39, "iwm_mon1_d25_w8": 0.43, "spy_thu6_d20_w16": 0.77, "iwm_fri2_d20_w2": 0.19}
VARIANTS = {"R15": Tier(scale(R1, 1.5), 0.50), "R1": Tier(R1, 0.35), "R2": Tier(scale(R1, 2.0), 0.65)}


class R(WeekdaySpreads):
    VARIANTS = VARIANTS


STRATEGY = R
