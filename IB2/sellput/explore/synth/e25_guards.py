"""防崩盘门：VRP / ma200 信号之上再加一道门，真实 2023-07→末 与 16 年合成都要改善才算数。
门：ma50（收盘 > 50 日均线）、dd20（收盘 / 20 日最高 > 0.85）、rvacc（rv5 < 1.2·rv20，波动不在加速）、
cool15（任一笔亏损平仓后 15 个交易日不开新仓；按平仓日之后屏蔽，无前视）。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
import sys
from _synth import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录

t = sys.argv[1] if len(sys.argv) > 1 else "SOXL"
end = date(2026, 9, 24) if t == "SOXL" else date(2026, 8, 31)
daily, q, feats, ch = load_local(t, end=end)
chz = with_zero_strike(ch)
surf = Surface(t, q, feats); surf.k = 1.10
lr = pl.col("close").log().diff()
pf = proxy_frame(t).with_columns(
    (pl.col("close") / pl.col("close").rolling_mean(200)).alias("ma200"),
    (pl.col("close") / pl.col("close").rolling_mean(50)).alias("ma50"),
    (pl.col("close") / pl.col("close").rolling_max(20)).alias("dd20"),
    (lr.rolling_std(5) / lr.rolling_std(20)).alias("acc"))
S0, S16 = date(2023, 7, 3), date(2010, 7, 1)
days_real = daily.filter(pl.col("date").is_between(S0, end))["date"].to_list()
days16 = pf.filter(pl.col("date").is_between(S16, end))["date"].to_list()
alld = set(pf["date"].to_list())
sel = lambda e: set(pf.filter(e)["date"].to_list())
GATE = {"-": alld, "ma50": sel(pl.col("ma50") > 1), "dd20": sel(pl.col("dd20") > 0.85), "rvacc": sel(pl.col("acc") < 1.2)}
SIG = {"vrp15": (allow_by(feats, pl.col("vrp") >= 0.15), proxy_allow(t, surf, pf, 0.15)[0]),
       "ma200": (sel(pl.col("ma200") > 1),) * 2}
base = replace(SP.FINAL, dte=(18, 21, 25), tp=0.7, min_vol=0, max_rel_spread=0.30, min_vol_long=0)
STRUCT = {"sp.05": (0.05, (0.02, 0.04, 0.06)), "sp.10": (0.10, (0.02, 0.04, 0.06)), "CSP": (0.0, (0.06, 0.12, 0.25))}

def cooled(f, al, n=15):
    """亏损平仓日之后 n 个交易日从放行集合里剔除。"""
    ix = {d: i for i, d in enumerate(days16)}
    block = set()
    for d in f.filter(pl.col("pnl") < 0)["exit_date"].to_list():
        i = ix.get(d)
        if i is not None:
            block |= set(days16[i + 1:i + 1 + n])
    return al - block

def build(src, al, sp):
    csp = sp.long_delta == 0.0
    if src == "real":
        return trades_for(chz if csp else ch, daily, feats, sp, None, S0, end, ticker=t, csp=csp, allow=al)
    return synth_trades(t, surf, pf, sp, S16, end, allow=al)

rows = []
for sn, (al_r, al_s) in SIG.items():
    for gn in list(GATE) + ["cool15"]:
        for stn, (ld, risks) in STRUCT.items():
            sp0 = replace(base, long_delta=ld)
            for src, al0, days in (("real", al_r, days_real), ("syn16", al_s, days16)):
                al = al0 & GATE.get(gn, alld)
                f, p = build(src, al, sp0)
                if gn == "cool15":
                    f, p = build(src, cooled(f, al), sp0)
                if f.is_empty():
                    continue
                for r in risks:
                    sp = replace(sp0, risk=r, max_risk=4 * r if ld == 0.0 else 5 * r)
                    eq, acct, m = account([(f, p)], days, sp)
                    rows.append(dict(sig=sn, gate=gn, struct=stn, risk=r, src=src, cagr=m["cagr"], dd=m["max_dd"], sh=m["sharpe"], n=m["trades"]))
res = pl.DataFrame(rows)
res.write_parquet(HERE / f"e25_{t}.parquet")
w = res.with_columns((pl.col("cagr") / -pl.col("dd")).alias("calmar")).pivot(on="src", index=["sig", "gate", "struct", "risk"],
                                                                                 values=["cagr", "dd", "sh", "calmar"])
print(t)
print(w.group_by(["sig", "gate", "struct"], maintain_order=True).agg(pl.col("sh_real").mean(), pl.col("sh_syn16").mean(),
      pl.col("calmar_real").mean(), pl.col("calmar_syn16").mean(), pl.col("dd_syn16").max().alias("dd16_small")).sort("sig", "struct", "gate"))
