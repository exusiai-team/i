"""口径 U 重跑 SOXL 选参（u2_*.py）的公共函数：在 u_expiry.apply_u 基础上加"带 VRP 参数的 backtest"、三段 + 全段汇总行。

不改 spread.py / u_expiry.py；old（u=False）逐值复现旧数（FINAL 全段 29.7% / -14.7%），U（u=True）= 27.6% / -14.7%。
数据：local = _base.load_local（2023-06 起，P0 / DEV / REP / 全段）；nb = spread_SOXL.ipynb 的取数（2024-01-02 起，只有 DEV / REP）。离线。
"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base
from u_expiry import *          # SP, pl, np, date, replace, apply_u, BAND, BUNDLES, PERS, PER, F, load_nb ...

HERE = Path(__file__).resolve().parent
SEGS = ("P0", "DEV", "REP")


def trades(ch, daily, feats, sp, vrp, per, csp=False, u=True, notional=1.0):
    """逐笔 + 路径。csp=True 时 ch 须为 csp_chains(ch)，sp 先转 as_csp（名义本金 notional）。"""
    a, b = per
    if csp:
        sp = SP.as_csp(sp, notional)
    tr, paths = SP.make_trades(ch, daily, sp, a, b, allow=SP.allow_dates(feats, vrp))
    if csp:
        tr = SP.csp_fees(tr, sp.fee)
    if u:
        tr = apply_u(tr, daily, ch, sp.slip, sp.fee, csp=csp)
    return tr, paths, sp


def bt(sp, vrp=SP.FINAL_VRP, per=SP.REPORT, csp=False, u=True, bundle="local", capital=25_000.0, notional=1.0):
    """SP.backtest / backtest_csp 的 U 版（可改 VRP）。返回 (tr, eq, acct, metrics)。"""
    d_, c_, f_ = BUNDLES[bundle]
    ch = SP.csp_chains(c_) if csp else c_
    tr, paths, sp2 = trades(ch, d_, f_, sp, vrp, per, csp, u, notional)
    eq, acct = SP.simulate(tr, paths, d_, sp2, per[0], per[1], capital)
    return tr, eq, acct, SP.metrics(eq, acct, capital)


def seg_row(name, sp, vrp=SP.FINAL_VRP, csp=False, u=True, bundle="local", full=True, extra=None, notional=1.0):
    """一个配置在各段上的指标，一行。sh_min = P0 / DEV / REP（nb 为 DEV / REP）的较差段 Sharpe。"""
    r = dict(name=name, **(extra or {}))
    pers = PERS[bundle] if full else {k: v for k, v in PERS[bundle].items() if k != "FULL"}
    shs = []
    for k, per in pers.items():
        _, eq, acct, m = bt(sp, vrp, per, csp, u, bundle, notional=notional)
        r |= {f"cagr_{k}": m["cagr"], f"ret_{k}": m["total_return"], f"dd_{k}": m["max_dd"], f"sh_{k}": m["sharpe"], f"n_{k}": m["trades"],
              f"win_{k}": m["win_rate"]}
        if k == "FULL":
            r |= {"worst_month": m["worst_month"], "peak_risk": float((eq["at_risk"] / eq["equity"]).max())}
        else:
            shs.append(m["sharpe"])
    r["sh_min"] = float(np.nanmin(shs))
    return r
