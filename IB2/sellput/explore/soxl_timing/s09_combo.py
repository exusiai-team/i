"""核心仓 + 周五快轮次的组合（真实期权 EOD，小数张数，三段）。
  核心 C：FINAL（每天可开、21 天、0.30Δ / 0.10Δ、止盈 70%、流动性门槛），VRP ≥ 0.15 或 0.10；
  周五快轮 W1：周五收盘开下周五到期，止盈 50%，否则持有到期；W2：周五开两周后到期，止盈 50%；
  分仓（W1 + W2 同一个周五各开一笔）= "本周 / 下周"两档错开回笼。
每条腿单笔风险各自设定，在场合计上限共享。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from s05_account import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录

F = SP.FINAL
LIQ = dict(min_vol=200, max_rel_spread=0.20, min_vol_long=50)


def leg_core(vrp=0.15, risk=0.08, **kw):
    return ("C", replace(F, **kw), allow_set(vrp), None, None, risk)


def leg_fri(wk, vrp=0.10, risk=0.2, sd=0.30, ld=0.10, tp=0.5, **kw):
    sp = replace(F, delta=sd, long_delta=ld, tp=tp, delta_tol=0.08, **kw)
    return (f"W{wk}", sp, allow_set(vrp, wds=[4]), week_pick(wk), None, risk)


if __name__ == "__main__":
    rows = []
    add = lambda name, legs, cap: rows.append(dict(name=name, **run_multi(legs, cap)))
    add("C 0.15 r8", [leg_core()], 0.40)
    add("C 0.10 r8", [leg_core(0.10)], 0.40)
    for sd in (0.30, 0.40):
        for wk in (1, 2):
            for r in (0.10, 0.20, 0.30):
                add(f"W{wk} sd{sd} r{r}", [leg_fri(wk, sd=sd, risk=r)], 0.60)
        for r in (0.10, 0.15, 0.20):
            add(f"W1+W2 sd{sd} 各 r{r}", [leg_fri(1, sd=sd, risk=r), leg_fri(2, sd=sd, risk=r)], 0.60)
            add(f"C0.15 r8 + W1 sd{sd} r{r}", [leg_core(), leg_fri(1, sd=sd, risk=r)], 0.60)
            add(f"C0.15 r8 + W2 sd{sd} r{r}", [leg_core(), leg_fri(2, sd=sd, risk=r)], 0.60)
            add(f"C0.10 r8 + W1 sd{sd} r{r}", [leg_core(0.10), leg_fri(1, sd=sd, risk=r)], 0.60)
            add(f"C0.15 r8 + W1+W2 sd{sd} 各 r{r}", [leg_core(), leg_fri(1, sd=sd, risk=r), leg_fri(2, sd=sd, risk=r)], 0.60)
        print(sd, len(rows), flush=True)
    df = show(rows)
    df.write_parquet(HERE / "s09.parquet")
