"""F08：在本引擎里复现 sellput/README.md 的 IWM 计划 C（周五→周一到期 + 周一→周二到期，0.20Δ、宽 8%×F、VIX≤30、持有到期、单笔 70%）。"""
from datetime import date
import polars as pl
from bt import stats
from final import run, summary
SEG = [("P0", None, date(2023, 12, 31)), ("DEV", date(2024, 1, 1), date(2025, 9, 24)), ("REP", date(2025, 9, 25), None)]
def leg(sym, dte, delta=0.20, width=0.08):
    return {"sym": sym, "max_dte": 50, "spec": {"dte": dte, "lo": dte, "hi": dte, "put": (delta, width)}, "rule": {}}
def show(lab, st, rf, mu=1.0, interest=False):
    eq, done = run(st, rf, max_util=mu, interest=interest)
    s = summary(eq); seg = {n: stats(eq, a, z).get("cagr", float("nan")) for n, a, z in SEG}
    print(f"{lab:42s} rf={rf} n={len(done)} | CAGR {s['all_cagr']:.1%} DD {s['all_maxdd']:.1%} | P0 {seg['P0']:.0%} DEV {seg['DEV']:.0%} REP {seg['REP']:.0%} | 最差月 {s['all_worst_m']:.1%}", flush=True)
    return eq
W = {"cfg": leg("IWM", 3), "w": 1.0, "entry": "fri_vix30", "scale": 1.0}
M = {"cfg": leg("IWM", 1), "w": 1.0, "entry": "mon_vix30", "scale": 1.0}
show("IWM 周末（README：43.8%/−13.9%）", {"w": W}, 0.7)
show("IWM 周一→周二", {"m": M}, 0.7)
eq = show("IWM 计划C 周末+周一→周二（README：71.2%/−12.4%）", {"w": W, "m": M}, 0.7)
show("IWM 计划C + 现金利息", {"w": W, "m": M}, 0.7, interest=True)
eq.write_parquet("out/f08_planc.parquet")
