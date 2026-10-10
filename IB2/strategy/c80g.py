"""C80G（旧档）：重押 IWM 周五→周一宽 4% 价差的 C 档 × 0.80，周一→周二流再 × 0.25；不设尾部预算、不按波动定仓。
机制在 scripts/plugin/weekday.py，这里只给参数。从 sellput/explore/opt/strategy.py 的 C80G 档迁来（旧 TAIL_CAP 里没有 C80G，
r3_gapaware 遇到 caps = None 整段跳过尾部预算，只受在场上限约束）。

四条流（额度顺序 = 列出顺序）：
  iwm_fri1_w4  IWM 周五 → 周一，Δ 0.20，宽 4%
  iwm_mon1_w4  IWM 周一 → 周二，Δ 0.20，宽 4%
  iwm_mon2     IWM 周一 → 周三，Δ 0.20，宽 2%
  spy_thu6     SPY 周四 → 第 6 个交易日，Δ 0.30，宽 2%，止盈 30%"""
from scripts.plugin.weekday import Tier, WeekdaySpreads

C = {"iwm_fri1_w4": 0.60, "iwm_mon1_w4": 0.30, "iwm_mon2": 0.144, "spy_thu6": 0.072}
MON_TUE = ("iwm_mon1", "iwm_mon1_w4")


def monday_quarter(w: dict) -> dict:
    """周一→周二流 × 0.25（旧链 B4G / C80G / B4XG 的 G）。"""
    return {n: rf * (0.25 if n in MON_TUE else 1.0) for n, rf in w.items()}


VARIANTS = {"C80G": Tier(monday_quarter({n: rf * 0.80 for n, rf in C.items()}))}


class C80G(WeekdaySpreads):
    VARIANTS = VARIANTS


STRATEGY = C80G
