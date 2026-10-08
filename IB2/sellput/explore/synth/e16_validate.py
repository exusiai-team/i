"""合成 vs 真实：同样的规则，2023-07 → 数据末尾。逐笔均值、胜率、亏满率；账户 CAGR / 回撤。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _synth import *
for t, end in (("SOXL", date(2026, 9, 24)), ("TQQQ", date(2026, 8, 31))):
    daily, q, feats, ch = load_local(t, end=end)
    surf = Surface(t, q, feats); pf = proxy_frame(t)
    al_real = allow_by(feats, pl.col("vrp") >= 0.15)
    al_prox, _ = proxy_allow(t, surf, pf, 0.15)
    per = (date(2023, 7, 3), end)
    days = daily.filter(pl.col("date").is_between(*per))["date"].to_list()
    for dte in ((11, 14, 18), (18, 21, 25)):
        for tp in (0.5, 0.7):
            sp = replace(SP.FINAL, dte=dte, tp=tp, min_vol=0, max_rel_spread=0.30, min_vol_long=0)
            fr, pr = trades_for(ch, daily, feats, sp, None, *per, ticker=t, allow=al_real)
            fs, ps = synth_trades(t, surf, pf, sp, *per, allow=al_real)
            fp, pp = synth_trades(t, surf, pf, sp, *per, allow=al_prox)
            out = []
            for name, f, p in (("real", fr, pr), ("synth@realVRP", fs, ps), ("synth@proxyVRP", fp, pp)):
                eq, acct, m = account([(f, p)], days, sp)
                r = f["ror"].to_numpy()
                out.append(f"{name}: n {len(r)} mean {r.mean():.3f} win {(r>0).mean():.2f} full {(r<-0.9).mean():.3f} | CAGR {m['cagr']:.1%} DD {m['max_dd']:.1%} Sh {m['sharpe']:.2f}")
            j = fr.select("t", pl.col("ror").alias("r_real"), pl.col("credit_w").alias("cw_real")).join(fs.select("t", pl.col("ror").alias("r_syn"), pl.col("credit_w").alias("cw_syn")), on="t")
            print(t, dte[1], tp, "| corr ror", round(np.corrcoef(j["r_real"], j["r_syn"])[0, 1], 2), "credit/w real vs syn", round(j["cw_real"].mean(), 3), round(j["cw_syn"].mean(), 3))
            print("   " + "\n   ".join(out))
