"""同一风险预算（在场最大亏损合计 ≤ 权益 40%）下比较排班：
  FINAL（每天可开、21 天、止盈 70%、单笔 8%）；
  "当周 + 下周"：每周开一笔下周到期（周五开 = 7 天，周一开 = 11 天），同时在场 2 笔 → 单笔 20%；也试同一天同时开当周 + 下周两笔；
  周五阶梯：每周五开第 wk 周的周五到期，同时在场 wk 笔 → 单笔 40% / wk；
  每天可开、到期取第 wk 周：单笔 8%。
退出：持有到期 / 止盈 50% / 70%；VRP 门槛 0.10 / 0.15；流动性门槛 = FINAL 的（短腿量 ≥ 200、价差 ≤ 20%、长腿量 ≥ 50）或放宽。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from s05_account import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录

F = SP.FINAL
LIQ = dict(min_vol=200, max_rel_spread=0.20, min_vol_long=50)
LOOSE = dict(min_vol=20, max_rel_spread=0.50, min_vol_long=0)

if __name__ == "__main__":
    rows = []
    for vrp in (0.10, 0.15):
        A = allow_set(vrp)
        FRI, MON = allow_set(vrp, wds=[4]), allow_set(vrp, wds=[0])
        rows.append(dict(name=f"FINAL vrp{vrp}", **run(F, A)))
        for liq_name, liq in (("liq", LIQ), ("loose", LOOSE)):
            for tp in (None, 0.5, 0.7):
                tag = f"vrp{vrp} {liq_name} tp{tp}"
                base = replace(F, tp=tp, **liq)
                # 每周一笔下周到期，两笔并行（当周 + 下周）
                rows.append(dict(name=f"周五开下周五 r20 {tag}", **run(replace(base, risk=0.20), FRI, week_pick(1))))
                rows.append(dict(name=f"周一开下周五 r20 {tag}", **run(replace(base, risk=0.20), MON, week_pick(1))))
                # 同一天（周一）同时开当周 + 下周
                both = replace(base, risk=0.20)
                rows.append(dict(name=f"周一同开当周+下周 r20 {tag}",
                                 **run(both, parts=[(both, MON, week_pick(0), None), (both, MON, week_pick(1), None)])))
                # 周五阶梯 wk = 1..4
                for wk in (1, 2, 3, 4):
                    rows.append(dict(name=f"周五阶梯 wk{wk} r{40 // wk} {tag}", **run(replace(base, risk=0.40 / wk), FRI, week_pick(wk))))
                # 每天可开、第 wk 周到期、单笔 8%
                for wk in (1, 2, 3, 4):
                    rows.append(dict(name=f"每天 wk{wk} r8 {tag}", **run(replace(base, risk=0.08), A, week_pick(wk))))
        print(vrp, len(rows), flush=True)
    df = show(rows)
    df.write_parquet(HERE / "s06.parquet")
