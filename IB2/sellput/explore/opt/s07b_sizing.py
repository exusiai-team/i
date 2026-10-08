"""S07b：按入场状态调仓位（权重只依赖 t 日收盘可得的 VIX/ts），对比等权。"""
import numpy as np, polars as pl
from books import book
from signals import spx_signals
from strat import IS_END, OOS_START, build, daily_pnl, metrics
b = book("SPXW", 60)
S = {r["date"]: r for r in spx_signals().iter_rows(named=True)}
W = {
    "equal": lambda s: 1.0,
    "vix/18": lambda s: float(np.clip(s["vix"] / 18, 0.5, 2.0)),
    "(vix/18)^2": lambda s: float(np.clip((s["vix"] / 18) ** 2, 0.25, 3.0)),
    "vix>16?1:0.5": lambda s: 1.0 if s["vix"] > 16 else 0.5,
    "vix/18,ts<1.1": lambda s: float(np.clip(s["vix"] / 18, 0.5, 2.0)) if s["ts"] < 1.1 else 0.25,
    "ts/0.9": lambda s: float(np.clip(s["ts"] / 0.9, 0.5, 1.5)),
}
out = []
for name, spec, rule in [("put|30|0.1|0.04|tp50", {"dte": 30, "lo": 27, "hi": 33, "put": (0.10, 0.04)}, {"tp": 0.5}),
                         ("put|45|0.05|0.04|tp50t", {"dte": 45, "lo": 40, "hi": 50, "put": (0.05, 0.04)}, {"tp": 0.5, "exit_dte": 7}),
                         ("put|30|0.05|0.04|hold", {"dte": 30, "lo": 27, "hi": 33, "put": (0.05, 0.04)}, {})]:
    trades = []
    for t in b.dates:
        legs = build(b, t, spec); tr = b.open(t, legs) if legs else None
        if tr is None or t not in S or S[t]["vix"] is None or S[t]["ts"] is None: continue
        x = b.run(tr, **rule)
        if x.exit != "open": trades.append(x)
    for wn, f in W.items():
        ws = [f(S[x.t0]) for x in trades]
        scaled = []
        for x, w in zip(trades, ws):
            y = type(x)(x.t0, x.legs, x.cost0, x.risk / w, x.dates, x.pnl, x.exit, x.info)   # risk/w → daily_pnl 按 w 倍定量
            scaled.append(y)
        pnl, risk = daily_pnl(scaled, b.dates)
        r = {"cfg": name, "w": wn}
        for tag, a, z in (("is", None, IS_END), ("oos", OOS_START, None), ("all", None, None)):
            m = metrics(pnl, risk, b.dates, a, z); r.update({f"{tag}_sh": m["sharpe"], f"{tag}_ratio": m["ratio"], f"{tag}_ann": m["ann"], f"{tag}_mdd": m["mdd"]})
        out.append(r)
with pl.Config(tbl_rows=30, tbl_width_chars=220, float_precision=2, fmt_str_lengths=26):
    print(pl.DataFrame(out).select("cfg", "w", "is_sh", "is_ratio", "oos_sh", "oos_ratio", "all_ann", "all_mdd", "all_sh", "all_ratio"))
