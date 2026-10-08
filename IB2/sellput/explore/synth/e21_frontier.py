"""合成长历史（k 校准）：信号（VRP / 趋势）× 结构（spread / CSP）× 仓位 → CAGR–回撤前沿。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
import sys, json
from _synth import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录

t = sys.argv[1]
k = float(sys.argv[2]) if len(sys.argv) > 2 else 1.10
end = date(2026, 9, 24) if t == "SOXL" else date(2026, 8, 31)
daily, q, feats, ch = load_local(t, end=end)
surf = Surface(t, q, feats); surf.k = k
pf = proxy_frame(t).with_columns((pl.col("close") / pl.col("close").rolling_mean(200)).alias("ma200"),
                                 (pl.col("close") / pl.col("close").rolling_mean(100)).alias("ma100"))
start = date(2010, 7, 1)
days = pf.filter(pl.col("date").is_between(start, end))["date"].to_list()
vrp15, px = proxy_allow(t, surf, pf, 0.15)
vrp10, _ = proxy_allow(t, surf, pf, 0.10)
up200 = set(pf.filter(pl.col("ma200") > 1)["date"].to_list())
up100 = set(pf.filter(pl.col("ma100") > 1)["date"].to_list())
SIG = {"vrp15": vrp15, "vrp15&ma200": vrp15 & up200, "vrp15&ma100": vrp15 & up100, "vrp10&ma200": vrp10 & up200,
       "ma200": up200, "none": None}
base = replace(SP.FINAL, min_vol=0, max_rel_spread=9, min_vol_long=0)
STRUCT = {"21d tp.5 Δ.30/.10": dict(dte=(18, 21, 25), tp=0.5, long_delta=0.10),
          "21d tp.7 Δ.30/.10": dict(dte=(18, 21, 25), tp=0.7, long_delta=0.10),
          "30d tp.5 Δ.30/.10": dict(dte=(25, 30, 35), tp=0.5, long_delta=0.10),
          "14d tp.5 Δ.30/.10": dict(dte=(11, 14, 18), tp=0.5, long_delta=0.10),
          "21d tp.5 CSP Δ.30": dict(dte=(18, 21, 25), tp=0.5, long_delta=0.0),
          "30d tp.5 CSP Δ.30": dict(dte=(25, 30, 35), tp=0.5, long_delta=0.0)}
rows, yearly = [], {}
for sn, al in SIG.items():
    for stn, kw in STRUCT.items():
        sp0 = replace(base, **kw)
        f, p = synth_trades(t, surf, pf, sp0, start, end, allow=al)
        if f.is_empty():
            continue
        csp = kw["long_delta"] == 0.0
        sizes = [(f"notional {x:.0%}", x / 4, x) for x in (0.25, 0.5, 1.0)] if csp else [(f"risk {r:.0%}", r, 5 * r) for r in (0.02, 0.03, 0.04, 0.06, 0.08)]
        for zn, r, mr in sizes:
            sp = replace(sp0, risk=r, max_risk=mr)
            eq, acct, m = account([(f, p)], days, sp)
            yr = (eq.group_by_dynamic("date", every="1y").agg(pl.col("equity").last())
                  .with_columns(pl.col("equity").pct_change().fill_null(pl.col("equity") / 25_000 - 1).alias("r")))
            key = f"{sn}|{stn}|{zn}"
            yearly[key] = dict(zip(map(str, yr["date"].dt.year().to_list()), yr["r"].to_list()))
            e = dict(zip(eq["date"].to_list(), eq["equity"].to_list()))
            a = acct.filter(pl.col("pnl_acct").is_not_null())
            pr = np.array([x["pnl_acct"] / e[x["t"]] for x in a.iter_rows(named=True)])
            rows.append(dict(sig=sn, struct=stn, size=zn, n=len(pr), rounds_yr=len(pr) / 16.2, pr_med=float(np.median(pr)),
                             pr_mean=float(pr.mean()), cagr=m["cagr"], dd=m["max_dd"], sh=m["sharpe"],
                             calmar=m["cagr"] / -m["max_dd"], worst_yr=min(yearly[key].values()),
                             neg_yrs=sum(v < 0 for v in yearly[key].values()), at_risk=m["avg_at_risk"]))
res = pl.DataFrame(rows)
res.write_parquet(HERE / f"e21_{t}_k{k}.parquet")
json.dump(yearly, open(HERE / f"e21_{t}_k{k}_yearly.json", "w"))
print(t, "k", k, start, end)
print(res.sort("calmar", descending=True).head(40))
