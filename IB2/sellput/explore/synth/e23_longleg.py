"""长腿越远越接近 CSP：长腿 Δ ∈ {.10, .05, .02, CSP} × 信号 {none, ma200, vrp15}，21 天 0.30Δ 止盈 70%。
两个样本：真实期权链 2023-07 → 末（real）与 16 年合成（syn16）。按同回撤插值 CAGR 比较。"""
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
up200 = set(pf.filter(pl.col("ma200") > 1)["date"].to_list())
S0, S16 = date(2023, 7, 3), date(2010, 7, 1)
days_real = daily.filter(pl.col("date").is_between(S0, end))["date"].to_list()
days16 = pf.filter(pl.col("date").is_between(S16, end))["date"].to_list()
SIG = {"none": (set(daily["date"].to_list()), None), "ma200": (up200, up200),
       "vrp15": (allow_by(feats, pl.col("vrp") >= 0.15), proxy_allow(t, surf, pf, 0.15)[0])}
base = replace(SP.FINAL, dte=(18, 21, 25), tp=0.7, min_vol=0, max_rel_spread=0.30, min_vol_long=0)
RISKS = (0.02, 0.04, 0.06, 0.08, 0.12, 0.16, 0.25)
rows = []
for sn, (al_real, al_syn) in SIG.items():
    for ld in (0.10, 0.05, 0.02, 0.0):
        sp0 = replace(base, long_delta=ld)
        csp = ld == 0.0
        src = {"real": (trades_for(chz if csp else ch, daily, feats, sp0, None, S0, end, ticker=t, csp=csp, allow=al_real), days_real),
               "syn16": (synth_trades(t, surf, pf, sp0, S16, end, allow=al_syn), days16)}
        for sname, ((f, p), days) in src.items():
            if f.is_empty():
                continue
            for r in RISKS:
                sp = replace(sp0, risk=r, max_risk=min(5 * r, 1.0) if not csp else 4 * r)
                if csp and 4 * r > 1.0:
                    continue
                eq, acct, m = account([(f, p)], days, sp)
                rows.append(dict(src=sname, sig=sn, long="CSP" if csp else ld, risk=r, cagr=m["cagr"], dd=m["max_dd"],
                                 sh=m["sharpe"], n=m["trades"], at_risk=m["avg_at_risk"],
                                 cw=float(f["credit_w"].mean()), ror=float(f["ror"].mean())))
res = pl.DataFrame(rows)
res.write_parquet(HERE / f"e23_{t}.parquet")
out = []
for (s, sg, lg), g in res.group_by(["src", "sig", "long"]):
    g = g.sort("dd", descending=True)
    dd, cg = -g["dd"].to_numpy(), g["cagr"].to_numpy()
    row = dict(src=s, sig=sg, long=lg, sh=float(g["sh"].median()), cw=float(g["cw"][0]), ror=float(g["ror"][0]),
               max_cagr=float(cg.max()), dd_at_max=float(dd[cg.argmax()]))
    for tgt in (0.15, 0.25, 0.35):
        row[f"cagr@dd{int(tgt * 100)}"] = float(np.interp(tgt, dd, cg)) if dd.min() <= tgt <= dd.max() else None
    out.append(row)
print(t)
print(pl.DataFrame(out).sort("src", "sig", "long"))
