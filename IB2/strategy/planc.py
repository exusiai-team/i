"""计划 C（旧档）：IWM 周五→周一 + 周一→周二，0.20Δ、宽 8%，每笔最大亏损 = 70% 权益，持有到期。
机制在 scripts/plugin/weekday.py，这里只给参数：不设尾部预算、不按波动定仓，周五不查期限结构，只要 VIX ≤ 30；
IWM 13:30 开、门槛用前一交易日收盘，跳过长周末，到期买回同其它档。"""
from scripts.plugin.weekday import Tier, WeekdaySpreads

VARIANTS = {"PlanC": Tier({"iwm_fri1": 0.7, "iwm_mon1": 0.7}, ts=False)}


class PlanC(WeekdaySpreads):
    VARIANTS = VARIANTS


STRATEGY = PlanC
