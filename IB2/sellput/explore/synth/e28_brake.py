"""账户回撤刹车：权益离高点回撤超过阈值就缩小新开仓的仓位（在场的不动）。新 FINAL spread 与 CSP，真实全段 + 16 年合成。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _synth import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录

t, end = "SOXL", date(2026, 9, 24)
daily, q, feats, ch = load_local(t, end=end)
chz = with_zero_strike(ch)
surf = Surface(t, q, feats); surf.k = 1.10
pf = proxy_frame(t)
S16 = date(2010, 7, 1)
days_real = daily.filter(pl.col("date").is_between(*FULL))["date"].to_list()
days16 = pf.filter(pl.col("date").is_between(S16, end))["date"].to_list()
al_r, al_s = allow_by(feats, pl.col("vrp") >= 0.15), proxy_allow(t, surf, pf, 0.15)[0]
NEW = replace(SP.FINAL, dte=(18, 21, 25), tp=0.7, long_delta=0.05)
CSP = replace(NEW, long_delta=0.0, min_vol_long=0)
TR = {("real", "csp"): trades_for(chz, daily, feats, CSP, None, *FULL, ticker=t, csp=True, allow=al_r),
      ("real", "sp"): trades_for(ch, daily, feats, NEW, None, *FULL, ticker=t, allow=al_r),
      ("syn16", "csp"): synth_trades(t, surf, pf, replace(CSP, min_vol=0, max_rel_spread=9), S16, end, allow=al_s),
      ("syn16", "sp"): synth_trades(t, surf, pf, replace(NEW, min_vol=0, max_rel_spread=9, min_vol_long=0), S16, end, allow=al_s)}
BRAKE = {"-": None, "10→½ 20→¼": [(0.10, 0.5), (0.20, 0.25)], "15→½ 30→¼": [(0.15, 0.5), (0.30, 0.25)], "20→⅓": [(0.20, 1 / 3)]}
SIZES = [("CSP 50%", "csp", 0.125, 0.5), ("CSP 100%", "csp", 0.25, 1.0), ("spread 4%", "sp", 0.04, 0.2), ("spread 8%", "sp", 0.08, 0.4)]
rows = []
for src, days in (("real", days_real), ("syn16", days16)):
    for zn, kind, r, mr in SIZES:
        f, p = TR[(src, kind)]
        sp = replace(CSP if kind == "csp" else NEW, risk=r, max_risk=mr)
        for bn, b in BRAKE.items():
            eq, acct, m = account([(f, p)], days, sp, brake=b)
            rows.append(dict(src=src, size=zn, brake=bn, cagr=m["cagr"], dd=m["max_dd"], sh=m["sharpe"], calmar=m["cagr"] / -m["max_dd"]))
res = pl.DataFrame(rows)
res.write_parquet(HERE / "e28.parquet")
print(res.pivot(on="src", index=["size", "brake"], values=["cagr", "dd", "calmar"]))
