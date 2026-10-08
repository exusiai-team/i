"""同窗口（2023-07 → 数据末）同账户口径：真实期权链 vs 合成定价，spread 与 CSP 的 CAGR–回撤前沿是否同序。
回答：e21 里 16 年合成"CSP 同回撤胜 spread"是合成偏差，还是真实窗口（牛市为主）的特例。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
import sys
from _synth import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录

t = sys.argv[1]
end = date(2026, 9, 24) if t == "SOXL" else date(2026, 8, 31)
daily, q, feats, ch = load_local(t, end=end)
chz = with_zero_strike(ch)
surf = Surface(t, q, feats); surf.k = 1.10
pf = proxy_frame(t).with_columns((pl.col("close") / pl.col("close").rolling_mean(200)).alias("ma200"))
start = date(2023, 7, 3)
days = daily.filter(pl.col("date").is_between(start, end))["date"].to_list()
up200 = set(pf.filter(pl.col("ma200") > 1)["date"].to_list())
SIG = {"none": (None, None), "ma200": (up200, up200),
       "vrp15": (allow_by(feats, pl.col("vrp") >= 0.15), proxy_allow(t, surf, pf, 0.15)[0])}
base = replace(SP.FINAL, min_vol=0, max_rel_spread=0.30, min_vol_long=0)
STRUCT = {"21d tp.7 Δ.30/.10": dict(dte=(18, 21, 25), tp=0.7, long_delta=0.10),
          "21d tp.5 Δ.30/.10": dict(dte=(18, 21, 25), tp=0.5, long_delta=0.10),
          "21d tp.5 CSP": dict(dte=(18, 21, 25), tp=0.5, long_delta=0.0)}
rows = []
for sn, (al_real, al_syn) in SIG.items():
    for stn, kw in STRUCT.items():
        sp0 = replace(base, **kw)
        csp = kw["long_delta"] == 0.0
        fr, pr_ = trades_for(chz if csp else ch, daily, feats, sp0, None, start, end, ticker=t, csp=csp,
                             allow=al_real if al_real is not None else set(daily["date"].to_list()))
        fs, ps = synth_trades(t, surf, pf, sp0, start, end, allow=al_syn)
        sizes = [(f"notional {x:.0%}", x / 4, x) for x in (0.25, 0.5, 1.0)] if csp else [(f"risk {r:.0%}", r, 5 * r) for r in (0.02, 0.04, 0.08)]
        for zn, r, mr in sizes:
            sp = replace(sp0, risk=r, max_risk=mr)
            row = dict(sig=sn, struct=stn, size=zn)
            for src, (f, p) in (("real", (fr, pr_)), ("syn", (fs, ps))):
                if f.is_empty():
                    continue
                eq, acct, m = account([(f, p)], days, sp)
                row |= {f"cagr_{src}": m["cagr"], f"dd_{src}": m["max_dd"], f"sh_{src}": m["sharpe"], f"n_{src}": m["trades"]}
            rows.append(row)
res = pl.DataFrame(rows)
res.write_parquet(HERE / f"e22_{t}.parquet")
print(t, start, end)
print(res)
