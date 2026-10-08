"""7 天一轮：到期 5–9 天，短腿 Δ × 长腿 Δ × 止盈 × VRP 门槛，三段真实数据（小数张数，单笔 8% / 合计 40%）。
对照：现 FINAL（21 天）。每轮账户收益 = 单笔盈亏 / 开仓日权益。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
import itertools
from _base import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录

daily, q, feats, ch = load_local("SOXL")
F = SP.FINAL
days = {k: daily.filter(pl.col("date").is_between(*v))["date"].to_list() for k, v in {**PERIODS3, "FULL": FULL}.items()}
AL = {v: allow_by(feats, pl.col("vrp") >= v) for v in (0.10, 0.15, 0.20)}
AL[None] = None

def run(sp, vr):
    row = {}
    for k, per in {**PERIODS3, "FULL": FULL}.items():
        f, p = trades_for(ch, daily, feats, sp, None, *per, allow=AL[vr] if vr is not None else set(daily["date"].to_list()))
        if f.is_empty():
            row |= {f"sh_{k}": np.nan, f"cagr_{k}": 0.0, f"dd_{k}": 0.0, f"n_{k}": 0}
            continue
        eq, acct, m = account([(f, p)], days[k], sp)
        row |= {f"sh_{k}": m["sharpe"], f"cagr_{k}": m["cagr"], f"dd_{k}": m["max_dd"], f"n_{k}": m["trades"]}
        if k == "FULL":
            pr = per_round(acct, eq)
            row |= {"pr_mean": float(pr.mean()), "rounds_yr": len(pr) / 3.23, "hold": float(acct["hold"].mean())}
    row["sh_min"] = float(np.nanmin([row[f"sh_{k}"] for k in PERIODS3]))
    return row

rows = [dict(name="FINAL 21d", vrp=0.15, sd=0.30, ld=0.10, tp=0.7, **run(F, 0.15))]
for vr, sd, ld, tp in itertools.product((0.10, 0.15, 0.20, None), (0.15, 0.20, 0.25, 0.30), (0.05, 0.10), (0.5, 0.7, None)):
    if ld >= sd - 0.05:
        continue
    sp = replace(F, dte=(5, 7, 9), delta=sd, long_delta=ld, tp=tp)
    rows.append(dict(name="7d", vrp=vr, sd=sd, ld=ld, tp=tp, **run(sp, vr)))
res = pl.DataFrame(rows)
res.write_parquet(HERE / "e32.parquet")
print(res.sort("sh_min", descending=True, nulls_last=True).select(
    "name", "vrp", "sd", "ld", "tp", "sh_P0", "sh_DEV", "sh_REP", "sh_min", "cagr_FULL", "dd_FULL", "sh_FULL", "rounds_yr", "pr_mean", "hold").head(30))
