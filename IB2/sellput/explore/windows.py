"""评估窗口的唯一定义处（.agents/notes/implemented/process/2026-10-09-evaluation-spec-is-oos-fwd.md）。

IS   选参数、选变体只用这一段。
OOS  每个新方案在准入时只看一次（先登记 explore/trials.csv）；对现有档是"设计层面看过"。
FWD  2026-09-24 起的新数据，每月把 DATA_END 往后推一次，只报不判；满 12 个月后滚动切分（另写笔记）。
DATA_END = 最后一个开仓日：IWM、SPY 期权 EOD 与 1 分钟报价共同的最后一天往前数 7 个交易日，
           保证最长持有 6 个交易日的单（SPY 周四→第 6 个交易日）都能用真实数据结清。
           推之前先按笔记里的顺序刷数据、重建缓存。
L 全段 = S0 → DATA_END。
"""
from datetime import date

S0 = date(2020, 12, 1)
IS_END = date(2025, 9, 24)
OOS = (date(2025, 9, 25), date(2026, 9, 23))
FWD_START = date(2026, 9, 24)
DATA_END = date(2026, 9, 28)          # 数据到 2026-10-07

SEGMENTS = {"IS": (S0, IS_END), "OOS": OOS, "FWD": (FWD_START, DATA_END)}
