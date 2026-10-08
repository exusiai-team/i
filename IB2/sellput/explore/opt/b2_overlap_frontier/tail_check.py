"""inv_loss_total 的尾部与分段核对：
1. 与同 CAGR 的统一放大对照最差单日 / 最差月（线性插值 k）；
2. IS（≤2025-09-24）与 REP 两段分别对 B2；
3. 最大回撤窗口日期与该窗口内被放大的开仓笔数；
4. 静态到期情景：每个放大开仓日，把当日新开仓（放大后）与存续旧仓合并，IWM/SPY 各跌 (2%,1%)/(2%,2%)/(4%,2%)/(1%,3%)
   的到期内在价值（负=亏损，不含已收权利金）占权益，对照同日 B2 张数下的同一情景（用 bt 的 Leg：put spread 内在价值，不含时间价值）。
"""
from __future__ import annotations

import json
from collections import defaultdict

import numpy as np
import polars as pl

import run as R
from run import gl

SCEN = ((0.02, 0.01), (0.02, 0.02), (0.04, 0.02), (0.01, 0.03), (0.06, 0.04))
RULE = lambda st, s: 1.5 if st["loss_spy_multi"] else 1.0  # noqa: E731


def ledger(trades, cal, capital, rule, k=1.0, spot=None):
    """R.simulate 的同构账本，额外记录每个开仓日合并持仓在情景下的到期损失。"""
    by_t0 = defaultdict(list)
    for tr in trades:
        by_t0[tr.t0].append(tr)
    eq = peak = float(capital)
    opened, stress, n_up = [], [], []
    for t in cal:
        pnl, keep = 0.0, []
        for tr, u, kk in opened:
            while kk < len(tr.dates) and tr.dates[kk] <= t:
                pnl += u * tr.pnl[kk]
                kk += 1
            if kk < len(tr.dates):
                keep.append((tr, u, kk))
        opened = keep
        used = sum(u * tr.risk for tr, u, _ in opened)
        st = R.state(opened, eq, peak)
        todays = by_t0.get(t, [])
        up = False
        for tr in todays:
            m = rule(st, tr.info["stream"]) if rule else 1.0
            up |= m > 1
            u = float(np.floor(0.1 * tr.info["w"] * k * m * eq / tr.risk))
            if u * tr.risk > eq - used:
                u = float(np.floor((eq - used) / tr.risk))
            if u <= 0:
                continue
            pnl += u * tr.pnl[0]
            used += u * tr.risk
            if len(tr.dates) > 1:
                opened.append((tr, u, 1))
        if todays and spot is not None and t in spot["IWM"]:
            row = dict(date=t, up=up)
            for di, ds in SCEN:
                loss = 0.0
                for tr, u, _ in opened:
                    sym = R.SYM[tr.info["stream"]]
                    S = spot[sym][t] * (1 - (di if sym == "IWM" else ds))
                    loss += u * 100 * sum(l.qty * max(l.strike - S, 0.0) for l in tr.legs)
                row[f"i{di:.0%}_s{ds:.0%}"] = loss / (eq + pnl)
            stress.append(row)
        eq += pnl
        peak = max(peak, eq)
        n_up.append((t, up, eq / capital))
    return n_up, stress


def main():
    off = gl.Offline()
    R.IWM = frozenset(n for n in off.tier if off.streams[n].sym == "IWM")
    R.SPY_MULTI = off.spy_multi
    R.SYM = {n: off.streams[n].sym for n in off.tier}
    cal = off.calendar()
    spot = {s: {r["date"]: float(r["close"]) for r in off.yf_daily(s).iter_rows(named=True)} for s in ("IWM", "SPY")}
    out = {}
    rows = []
    for slip in gl.SLIPS:
        trades = off.flatten(off.load_streams(slip))
        for cap in gl.CAPITALS:
            ks = [round(0.5 + 0.05 * i, 2) for i in range(21)]
            fr = []
            for k in ks:
                eq = R.simulate(trades, cal, cap, k=k)[0]
                r = off.report(eq)
                v = eq["equity"].to_numpy()
                fr.append((r["cagr"], float((v[1:] / v[:-1] - 1).min()), r["worst_m"], k))
            eqI = R.simulate(trades, cal, cap, rule=RULE)[0]
            eqB = R.simulate(trades, cal, cap)[0]
            rI, rB = off.report(eqI), off.report(eqB)
            c = np.array([f[0] for f in fr])
            o = np.argsort(c)
            wd_match = float(np.interp(rI["cagr"], c[o], np.array([f[1] for f in fr])[o]))
            k_match = float(np.interp(rI["cagr"], c[o], np.array([f[3] for f in fr])[o]))
            vI = eqI["equity"].to_numpy()
            dd = vI / np.maximum.accumulate(vI) - 1
            j = int(dd.argmin())
            pk = int(np.argmax(vI[: j + 1]))
            rows.append(dict(capital=cap, slip=slip, cagr=rI["cagr"], k_match=k_match,
                             worst_day=float((vI[1:] / vI[:-1] - 1).min()), uniform_worst_day_same_cagr=wd_match,
                             IS=rI["IS"], IS_dd=rI["IS_dd"], REP=rI["REP"], REP_dd=rI["REP_dd"],
                             base_IS=rB["IS"], base_IS_dd=rB["IS_dd"], base_REP=rB["REP"], base_REP_dd=rB["REP_dd"],
                             dd_peak=str(eqI["date"][pk]), dd_trough=str(eqI["date"][j])))
    df = pl.DataFrame(rows)
    pl.Config.set_tbl_width_chars(260)
    pl.Config.set_tbl_cols(20)
    print(df.with_columns([(pl.col(c) * 100).round(2) for c in df.columns
                           if c not in ("capital", "slip", "k_match", "dd_peak", "dd_trough")]))
    out["tail_and_segments"] = rows
    # 静态情景：$100k slip 0.5
    trades = off.flatten(off.load_streams(0.5))
    _, sI = ledger(trades, cal, 100_000, RULE, spot=spot)
    _, sB = ledger(trades, cal, 100_000, None, spot=spot)
    a, b = pl.DataFrame(sI), pl.DataFrame(sB)
    cols = [c for c in a.columns if c.startswith("i")]
    j = a.join(b.select("date", *cols), on="date", suffix="_b2")
    summ = []
    for c in cols:
        summ.append(dict(scenario=c, inv_worst=float(j[c].min()), b2_worst=float(j[c + "_b2"].min()),
                         inv_worst_on_up_days=float(j.filter(pl.col("up"))[c].min()),
                         b2_same_days=float(j.filter(pl.col("up"))[c + "_b2"].min()),
                         inv_p5=float(j[c].quantile(0.05)), b2_p5=float(j[c + "_b2"].quantile(0.05))))
    s = pl.DataFrame(summ)
    print(s.with_columns([(pl.col(c) * 100).round(2) for c in s.columns if c != "scenario"]))
    out["static_expiry_stress_100k"] = summ
    (R.HERE / "tail_check.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
