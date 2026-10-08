"""核心仓 C（FINAL）+ 周五快轮 W1 的细化（真实期权 EOD）：
  1) W1 的 VRP 门槛敏感度（不设 / 0 / 0.05 / 0.10 / 0.15）与流动性门槛；
  2) C 的第二道门槛：Parkinson VRP（iv_atm − pk20 ≥ 0.3）、开仓日下跌（ret1 < 0）加仓倾斜；
  3) 仓位前沿：C 单笔 × W1 单笔 × 合计上限；
  4) 定稿候选按 $25k 整数张数复核。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from s09_combo import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录
from s02_exits import feats_all

FA = feats_all().with_columns((pl.col("iv_atm") - pl.col("pk20")).alias("vrp_pk"))
dates = lambda cond: set(FA.filter(cond)["date"].to_list())
DOWN = dates(pl.col("ret1") < 0)


def leg_fri_g(vrp, risk=0.2, **kw):
    name, sp, _, pick, ex, _ = leg_fri(1, risk=risk, **kw)
    wd = (pl.col("date").dt.weekday() == 5)
    return (name, sp, dates(wd if vrp is None else wd & (pl.col("vrp") >= vrp)), pick, ex, risk)


if __name__ == "__main__":
    rows = []
    add = lambda name, legs, cap, **k: rows.append(dict(name=name, **run_multi(legs, cap, **k)))
    # 1) W1 门槛与流动性
    for vrp in (None, 0.0, 0.05, 0.10, 0.15):
        add(f"W1 vrp{vrp} r0.2", [leg_fri_g(vrp)], 0.6)
        add(f"W1 vrp{vrp} r0.2 量≥50", [leg_fri_g(vrp, min_vol=50, min_vol_long=0, max_rel_spread=0.3)], 0.6)
        add(f"C0.10 r8 + W1 vrp{vrp} r0.2", [leg_core(0.10), leg_fri_g(vrp)], 0.6)
    print(len(rows), flush=True)
    # 2) C 的第二道门槛 / 倾斜
    c10 = allow_set(0.10)
    pk = c10 & dates(pl.col("vrp_pk") >= 0.3)
    add("C0.10+pk≥0.3 r8", [("C", F, pk, None, None, 0.08)], 0.4)
    add("C0.10 下跌日 r12 / 其他 r6", [("C", F, c10, None, None, pl.when(pl.col("t").is_in(list(DOWN))).then(0.12).otherwise(0.06))], 0.4)
    add("C0.10 只开下跌日 r8", [("C", F, c10 & DOWN, None, None, 0.08)], 0.4)
    add("C0.10+pk≥0.3 r8 + W1 r0.2", [("C", F, pk, None, None, 0.08), leg_fri_g(0.10)], 0.6)
    print(len(rows), flush=True)
    # 3) 前沿
    for rc in (0.06, 0.08, 0.10, 0.12):
        for rw in (0.10, 0.15, 0.20, 0.25):
            for cap in (0.5, 0.7, 1.0):
                add(f"C0.10 r{rc} + W1 r{rw} 上限{cap}", [leg_core(0.10, rc), leg_fri_g(0.10, rw)], cap)
    print(len(rows), flush=True)
    df = show(rows)
    df.write_parquet(HERE / "s10.parquet")
    # 4) 整数张数（$25k）
    ints = []
    for rc, rw, cap in ((0.08, 0.10, 0.5), (0.08, 0.15, 0.7), (0.08, 0.20, 0.7), (0.10, 0.20, 0.7), (0.08, 0.20, 1.0)):
        ints.append(dict(name=f"整数 C0.10 r{rc} + W1 r{rw} 上限{cap}", **run_multi([leg_core(0.10, rc), leg_fri_g(0.10, rw)], cap, frac=False)))
    ints.append(dict(name="整数 C0.10 r8", **run_multi([leg_core(0.10)], 0.4, frac=False)))
    ints.append(dict(name="整数 C0.15 r8（FINAL）", **run_multi([leg_core(0.15)], 0.4, frac=False)))
    show(ints)
