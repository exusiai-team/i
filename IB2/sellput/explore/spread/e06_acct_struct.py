"""账户级（小数张数）：结构 × 流动性门槛，三段。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
import itertools
from _base import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录
daily, q, feats, ch = load()
PER = {"DEV": SP.DEV, "REP": SP.REPORT}
days = {k: daily.filter(pl.col("date").is_between(*v))["date"].to_list() for k, v in PER.items()}
rows = []
LIQ = {"v200": dict(min_vol=200, max_rel_spread=0.20, min_vol_long=50), "rs20": dict(min_vol=0, max_rel_spread=0.20, min_vol_long=0),
       "rs30": dict(min_vol=0, max_rel_spread=0.30, min_vol_long=0), "v50": dict(min_vol=50, max_rel_spread=0.30, min_vol_long=0)}
for (liq, kw), dte, sd, ld in itertools.product(LIQ.items(), ((11, 14, 18), (18, 21, 25), (25, 30, 35)), (0.30, 0.35), (0.05, 0.10)):
    sp = replace(SP.FINAL, dte=dte, delta=sd, long_delta=ld, **kw)
    row = dict(liq=liq, dte=dte[1], sd=sd, ld=ld)
    for k, per in PER.items():
        f, paths = trades_for(ch, daily, feats, sp, 0.15, *per)
        eq, acct, m = account([(f, paths)], days[k], sp)
        row |= {f"cagr_{k}": m["cagr"], f"dd_{k}": m["max_dd"], f"sh_{k}": m["sharpe"], f"n_{k}": m["trades"]}
    rows.append(row)
pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(250); pl.Config.set_float_precision(3)
t = pl.DataFrame(rows).with_columns(pl.min_horizontal("sh_DEV", "sh_REP").alias("sh_min"))
print(t.sort("sh_min", descending=True))
t.write_parquet(HERE / "e06.parquet")
