"""计划 C（旧档）：IWM 周五→周一 + 周一→周二，0.20Δ、宽 8%，每笔最大亏损 = 70% 权益，持有到期。
机制在 scripts/plugin/weekday.py，这里只给参数。从 sellput/explore/ab_xasset/u_readme.py 的 PlanC 迁来：
不设尾部预算、不按波动定仓，周五不查期限结构（gates ts_max = None），只要 VIX ≤ 30。
设计笔记（2026-09-26-weekend-put-spread-iwm.md 七"定稿规则"）是周五、周一收盘前开仓、当天收盘 VIX 门槛；
这里与 RESULT.md 旧榜的计划 C 行一样按 L 口径（IWM 13:30 开、门槛用前一交易日收盘）。结构、70% 仓位、持有到期、跳过长周末、到期买回都与笔记相同。"""
from scripts.plugin.weekday import Tier, WeekdaySpreads

VARIANTS = {"PlanC": Tier({"iwm_fri1": 0.7, "iwm_mon1": 0.7}, ts=False)}


class PlanC(WeekdaySpreads):
    VARIANTS = VARIANTS


STRATEGY = PlanC
