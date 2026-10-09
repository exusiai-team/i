"""IWM 周度到期挂牌前的覆盖缺口：U 用同一指数 RUTW 的真实成交补位。

IWM 的周二到期 2024-04 才挂牌（面板里第一笔周一→周二是 2024-04-22），iwm_mon1 / iwm_mon1_w4 / iwm_fri2 在此之前一笔都没有，
而这段里有样本最大的周一→周二罗素跌幅：2024-02-13（CPI，^RUT −4.07%）。RUTW（罗素 2000 指数周期权，现金结算）同期每天到期。
做法（r3_gapaware.build）：流的参数不改，只在 IWM 该到期正式挂牌之前、IWM 当天没有这笔的日子用 RUTW 同参数的真实成交补位，单独成流、同一权重、
紧跟原流抢额度；尾部情景对 RUTW 用与 IWM 相同的跌幅；U 按 0.1 张取整（unified.LOT）。
补位前后各档位的对比研究在 2026-10-08 的代码清理里移除，见 .agents/notes/implemented/testing/2026-10-05-ab-cross-asset-robustness-tuesday-gap.md。
"""
from __future__ import annotations

from datetime import date

import transfer as TR

# IWM 周度到期按到期星期几的正式挂牌日（ThetaData EOD 里每周都有的第一天，2026-10-08 按 data/extra 的 2020 起数据核对）。
# 之前只有零星的季末到期（例 2020-03-31 周二），不算挂牌。RUTW 周一 2020-11-30、周三 2021-03-10 起每周都有，周二更晚。
LISTED = {0: date(2021, 10, 18), 1: date(2024, 4, 23), 2: date(2021, 10, 13)}
FILL_SLOTS = {(4, 1), (0, 1), (0, 2), (4, 2)}   # 到期在周一 / 周二 / 周三的流：周五→周一、周一→周二、周一→周三、周五→周二


def first_iwm(wd, H, dl, w):
    """IWM 该流（星期几, 持有天数, Δ, 宽度）在正式挂牌后的第一笔开仓日（到期日 ≥ 挂牌日）。
    U 原窗口（2023-06 起）里周一 / 周三早已挂牌、不补；周二流的结果与"面板里第一笔"相同（2024-04-22）。"""
    ps = TR.panel("IWM")[(wd, H, dl, w)]
    return min(t for t, p in ps.items() if p["E"] >= LISTED[p["E"].weekday()])
