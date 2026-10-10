"""评估窗口的唯一定义处（.agents/notes/implemented/process/2026-10-09-evaluation-spec-is-oos-fwd.md）。

IS   选参数、选变体只用这一段。
OOS  永久固定，不滚动、不改日期。每个新方案在准入时只看一次（先登记 explore/trials.csv）；对现有档是"设计层面看过"。
FWD  2026-09-24 起的新数据，只报不判；2026-10-10 起不再为它补数据（用户：策略考量与 FWD 无关），停在当前 DATA_END。
DATA_END  IWM、SPY 期权 EOD 与 1 分钟报价共同的最后一天；回放日历跑到这一天。
LAST_OPEN 最后一个开仓日 = DATA_END 往前数 7 个交易日：之后的开仓在 unified.run 里剔除，
          保证在场的单（最长持有 6 个交易日，SPY 周四→第 6 个交易日）都能用真实数据结清。
推之前先按笔记里的顺序刷数据、重建缓存。L 全段 = S0 → DATA_END。
"""
from datetime import date

S0 = date(2020, 12, 1)
IS_END = date(2025, 9, 24)
OOS = (date(2025, 9, 25), date(2026, 9, 23))
FWD_START = date(2026, 9, 24)
DATA_END = date(2026, 10, 7)
LAST_OPEN = date(2026, 9, 28)

SEGMENTS = {"IS": (S0, IS_END), "OOS": OOS, "FWD": (FWD_START, DATA_END)}
