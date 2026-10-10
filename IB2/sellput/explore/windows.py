"""评估窗口的唯一定义处（.agents/notes/implemented/process/2026-10-09-evaluation-spec-is-oos-fwd.md；
FWD 段 2026-10-10 整体删除，见 .agents/notes/implemented/process/2026-10-10-drop-fwd-segment.md）。

IS   选参数、选变体只用这一段。
OOS  永久固定，不滚动、不改日期。每个新方案在准入时只看一次（先登记 explore/trials.csv）；对现有档是"设计层面看过"。
DATA_END  评估终点 = OOS 终点。全段曲线 = S0 → DATA_END；硬盘上的原始数据可以更晚，回测不看这之后的日子
          （账户层逐日盯市，曲线停在 DATA_END，在场的单按当天报价计值）。
LAST_OPEN 最后一个开仓日 = DATA_END（之后的开仓在 r3_gapaware.portfolio 里剔除）。
推之前先按笔记里的顺序重建缓存。L 全段 = S0 → DATA_END。
"""
from datetime import date

S0 = date(2020, 12, 1)
IS_END = date(2025, 9, 24)
OOS = (date(2025, 9, 25), date(2026, 9, 23))
DATA_END = OOS[1]
LAST_OPEN = DATA_END

SEGMENTS = {"IS": (S0, IS_END), "OOS": OOS}
