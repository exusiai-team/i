"""IWMW（IWM 周末溢价）：现行最优档 VS15M5XRS3IM1W2 去掉与本质无关的部分，只留 IWM 周末波动率溢价这一件事（#41 记录 86）。

本质（记录 74–83）：周五卖 IWM 周二到期的 put 价差，收周末那两天定价偏高的时间价值；张数由尾部预算决定
（同跌情景下在场仓位的到期亏损 ≤ 分级上限 × 权益），不由比例决定。
  iwm_fri2_d25_w2   周五 13:30 → 周二，Δ 0.25，宽 2%     主力：已了结盈利的 85% 以上
  iwm_mon1_d25_w2   周一 13:30 → 周二，Δ 0.25，宽 2%     周一用 iwm_fri2 剩下的预算，同一个周二到期
其余照现行档：VIX ≤ 30、周五另要 VIX / VIX3M < 1、持有期内没有 FOMC；IWM 限价开仓（中间价 + 0.5 × 半个对手价差，挂到 13:59）；
收盘停损 3 倍权利金；到期日 15:50 离短腿 < 0.25% 只买回短腿；IWM 周二到期挂牌（2024-04-23）前不开、不用 RUTW 补位。

去掉的（逐步拆解见记录 86）：
  - SPY 两条流 spy_fri2 / spy_fri5：挂牌后基本中性（记录 80）；
  - iwm_mon2_d10_w8：每单位预算的溢价约 0（记录 75），全段已了结 +$3.5k；
  - 混合 IWM / SPY 的尾部情景：只剩 IWM 同跌 2%–12%，上限 c = 0.5 分级（与现行档的 4% / 3% 卡点相同）；
  - 按 IWM、SPY 20 日波动反向定仓：iwm_fri2 的张数 99% 卡在尾部预算，这个倍数对它不起作用（记录 85）。
比例沿用现行档的数（VS1 × 1.5 后删周四流按比例回填）：只在尾部预算没卡住时起作用，例如周末没有 iwm_fri2 时的 iwm_mon1。"""
from dataclasses import replace

from scripts.plugin.weekday import VOL, Tier, WeekdaySpreads

W = {"iwm_mon1_d25_w2": 0.4115, "iwm_fri2_d25_w2": 0.4864}
SCEN = tuple((d, d) for d in (0.02, 0.03, 0.04, 0.047, 0.06, 0.08, 0.10, 0.12))      # IWM 同跌（第二个数是 SPY，账上没有 SPY）
CORE = Tier(W, 0.50, scen=SCEN, entry=(0.5, False), stop=3.0, fill=False)

VARIANTS = {"IWMW": CORE,
            # 记录 86 的逐步拆解：IWMWVT = 现行档去掉 SPY 两条流与 iwm_mon2；IWMWV = 再换成 IWM 同跌情景；IWMW = 再去掉波动倍数
            "IWMWV": replace(CORE, vol=VOL),
            "IWMWVT": replace(CORE, vol=VOL, scen=Tier({}).scen)}


class IWMW(WeekdaySpreads):
    VARIANTS = VARIANTS


STRATEGY = IWMW
