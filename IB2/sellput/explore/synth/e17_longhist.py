"""合成长历史（2010-07 → 2026-09）：VRP 过滤 / 到期 / 止盈 / 长腿 / CSP 对照；账户 8% / 40%，小数张数。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
import sys
from _synth import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录
t = sys.argv[1]
end = date(2026, 9, 24) if t == "SOXL" else date(2026, 8, 31)
daily, q, feats, ch = load_local(t, end=end)
surf = Surface(t, q, feats); pf = proxy_frame(t)
start = date(2010, 7, 1)
days = pf.filter(pl.col("date").is_between(start, end))["date"].to_list()
al15, _ = proxy_allow(t, surf, pf, 0.15)
al10, _ = proxy_allow(t, surf, pf, 0.10)
alr12, _ = proxy_allow(t, surf, pf, 1.2, "ratio")
SIG = {"none": None, "vrp>=0.10": al10, "vrp>=0.15": al15, "vr>=1.2": alr12}
rows, yearly = [], {}
base = replace(SP.FINAL, min_vol=0, max_rel_spread=9, min_vol_long=0)
for sig, al in SIG.items():
    for dte in ((11, 14, 18), (18, 21, 25), (25, 30, 35)):
        for tp in (0.5, 0.7):
            for ld in (0.10, 0.15, 0.0):
                sp = replace(base, dte=dte, tp=tp, long_delta=ld, **({"risk": 1.0, "max_risk": 1.0} if ld == 0 else {}))
                f, p = synth_trades(t, surf, pf, sp, start, end, allow=al)
                eq, acct, m = account([(f, p)], days, sp)
                yr = (eq.group_by_dynamic("date", every="1y").agg(pl.col("equity").last())
                      .with_columns(pl.col("equity").pct_change().fill_null(pl.col("equity") / 25_000 - 1).alias("r")))
                key = f"{sig}|{dte[1]}|{tp}|{'CSP' if ld == 0 else ld}"
                yearly[key] = dict(zip(yr["date"].dt.year().to_list(), yr["r"].to_list()))
                r = f["ror"].to_numpy()
                rows.append(dict(sig=sig, dte=dte[1], tp=tp, long="CSP" if ld == 0 else str(ld), n=len(r), mean=r.mean(), full=(r < -0.9).mean(),
                                 cagr=m["cagr"], dd=m["max_dd"], sh=m["sharpe"], worst_yr=min(yearly[key].values()),
                                 neg_yrs=sum(v < 0 for v in yearly[key].values())))
res = pl.DataFrame(rows)
res.write_parquet(HERE / f"e17_{t}.parquet")
import json; json.dump(yearly, open(HERE / f"e17_{t}_yearly.json", "w"))
print(t, start, end)
print(res.sort("sh", descending=True))
