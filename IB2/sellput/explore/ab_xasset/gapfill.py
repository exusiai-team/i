"""IWM 周二到期的覆盖缺口：U 用同一指数 RUTW 的真实成交补位。

IWM 的周二到期 2024-04 才挂牌（面板里第一笔周一→周二是 2024-04-22），iwm_mon1 / iwm_mon1_w4 / iwm_fri2 在此之前一笔都没有，
而这段里有样本最大的周一→周二罗素跌幅：2024-02-13（CPI，^RUT −4.07%）。RUTW（罗素 2000 指数周期权，现金结算）同期每天到期。
做法（r3_gapaware.build）：流的参数不改，只在 IWM 该流第一笔之前的日子用 RUTW 同参数的真实成交补位，单独成流、同一权重、
紧跟原流抢额度；尾部情景对 RUTW 用与 IWM 相同的跌幅；U 按 0.1 张取整（unified.LOT）。
补位前后各档位的对比研究在 2026-10-08 的代码清理里移除，见 .agents/notes/implemented/testing/2026-10-05-ab-cross-asset-robustness-tuesday-gap.md。
"""
from __future__ import annotations

import transfer as TR

FILL_SLOTS = {(0, 1), (4, 2)}          # 到期在周二的流：周一→周二、周五→周二


def first_iwm(wd, H, dl, w):
    """IWM 该流（星期几, 持有天数, Δ, 宽度）在面板里的第一笔开仓日。"""
    return min(TR.panel("IWM")[(wd, H, dl, w)])
