"""在 B3（尾部预算在场）上测两类改动，对照"B3 统一缩放"前沿（B2 × k + 同一 TAIL_CAP，k = 1.00…1.30）：

1. 因素倾斜（事先固定，不调参）：vix_d5（VIX 5 日变化）按 IS 三分位切点，高档 ×1.25、低档 ×0.85、中档 ×1。
   另测 rv10_vix（两段同向但更弱）同样的倾斜作对照。
2. 预算触顶时的分配：
   order_eff  同一天的新单按"IS 段每单位风险收益"从高到低抢额度与尾部预算（现行按 TIERS 顺序）；
   prorata    同一天先按原规则算出各单张数，尾部预算不够时所有单按同一比例缩（二分找最大比例），不再是排最后的被削。
12 个条件（3 资金 × 2 slip × 2 日历）；报告对 B3 的 CAGR / DD 差、前沿收益、双优数。写 b3x/out/tilt.csv。
"""
from __future__ import annotations

import math
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
sys.path.insert(0, str(HERE.parent / "b3"))
sys.path.insert(0, str(HERE))
import select_k as SK  # noqa: E402
from factors import IS_END, features  # noqa: E402
import tail  # noqa: E402
import strategy as S  # noqa: E402

KF = tuple(round(1.0 + 0.02 * i, 2) for i in range(36))      # 1.00 … 1.70


def prorata_portfolio(trades, cal, capital, spot, sym, scen, caps):
    """tail.portfolio_tail 的变体：当天所有新单按同一比例削到满足尾部预算。"""
    by = {}
    for tr in trades:
        by.setdefault(tr.t0, []).append(tr)
    eq = float(capital)
    open_pos, rows = [], []
    for t in cal:
        pnl, keep = 0.0, []
        for tr, u, k in open_pos:
            while k < len(tr.dates) and tr.dates[k] <= t:
                pnl += u * tr.pnl[k]
                k += 1
            if k < len(tr.dates):
                keep.append((tr, u, k))
        open_pos = keep
        used = sum(u * tr.risk for tr, u, _ in open_pos)
        todays = by.get(t, [])
        want = []
        for tr in todays:
            u = np.floor(0.1 * tr.info["w"] * eq / tr.risk)
            if u * tr.risk > eq - used:
                u = np.floor((eq - used) / tr.risk)
            want.append(max(u, 0.0))
            used += max(u, 0.0) * tr.risk
        dc = caps.get(t.weekday()) if isinstance(caps, dict) else caps
        if dc is not None and todays:
            sh = tail.shocked({s: spot[s][t] for s in ("IWM", "SPY")}, scen)
            book = [sum(u * tail.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym[tr.info["stream"]]])
                        for tr, u, _ in open_pos) for x in sh]
            pays = [[tail.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym[tr.info["stream"]]]) for x in sh] for tr in todays]

            def ok(f):
                q = [math.floor(w * f) for w in want]
                return all(b + sum(qi * p[j] for qi, p in zip(q, pays)) >= -c * eq - 1e-9 for j, (b, c) in enumerate(zip(book, dc)))
            if not ok(1.0):
                lo, hi = 0.0, 1.0
                for _ in range(30):
                    mid = (lo + hi) / 2
                    lo, hi = (mid, hi) if ok(mid) else (lo, mid)
                want = [math.floor(w * lo) for w in want]
        for tr, u in zip(todays, want):
            if u <= 0:
                continue
            pnl += u * tr.pnl[0]
            if len(tr.dates) > 1:
                open_pos.append((tr, u, 1))
        eq += pnl
        rows.append((t, eq / capital, 0.0))
    return pl.DataFrame(rows, orient="row", schema=[("date", pl.Date), ("equity", pl.Float64), ("util", pl.Float64)])


def main():
    OUT.mkdir(exist_ok=True)
    env = SK.Env()
    caps = S.TAIL_CAP["B3"]
    f = features(env.off)
    fmap = {r["date"]: r for r in f.iter_rows(named=True)}
    base_is = [x for x in env.trades("readme", 0.5) if x.t0 <= IS_END]
    cut = {}
    for fac in ("vix_d5", "rv10_vix"):
        v = np.array([fmap[x.t0][fac] for x in base_is if fmap.get(x.t0) and fmap[x.t0][fac] is not None])
        cut[fac] = (np.quantile(v, 1 / 3), np.quantile(v, 2 / 3))
    ret_is = {}
    for x in base_is:
        ret_is.setdefault(x.info["stream"], []).append(float(np.sum(x.pnl)) / x.risk)
    rank = {n: -np.mean(v) for n, v in ret_is.items()}
    print("IS stream order:", sorted(rank, key=rank.get), "cuts:", cut)

    def tilt(trs, fac):
        lo, hi = cut[fac]
        out = []
        for x in trs:
            z = (fmap.get(x.t0) or {}).get(fac)
            m = 1.0 if z is None else (1.25 if z > hi else 0.85 if z <= lo else 1.0)
            out.append(replace(x, info={**x.info, "w": x.info["w"] * m}))
        return out

    rows = []
    for basis in SK.BASES:
        for slip in (0.5, 1.0):
            for cap in (25_000, 100_000, 1_000_000):
                front = []
                for k in KF:
                    m = env.metrics(env.run(basis, slip, cap, k, caps)[0])
                    front.append((m["cagr"], m["dd"]))
                b3 = next(m for k, m in zip(KF, front) if k == 1.14)
                tr3 = env.trades(basis, slip, 1.14)
                eff = lambda trs: sorted(trs, key=lambda x: (x.t0, rank[x.info["stream"]]))  # noqa: E731
                cands = {
                    "vix_d5_tilt": tilt(tr3, "vix_d5"),
                    "rv10_vix_tilt": tilt(tr3, "rv10_vix"),
                    "order_eff": eff(tr3),
                    **{f"vix_d5_tilt_k{k}": tilt(env.trades(basis, slip, k), "vix_d5") for k in (1.2, 1.26, 1.32)},
                    **{f"order_eff_k{k}": eff(env.trades(basis, slip, k)) for k in (1.0, 1.06)},
                    "order_eff_vix_d5": eff(tilt(tr3, "vix_d5")),
                }
                res = {n: tail.portfolio_tail(t, env.cal, 0.1, cap, env.spot, env.sym, SK.TAIL_SCEN, caps)[0]
                       .with_columns(pl.col("equity") / cap) for n, t in cands.items()}
                res["prorata"] = prorata_portfolio(tr3, env.cal, cap, env.spot, env.sym, SK.TAIL_SCEN, caps)
                for n, eq in res.items():
                    m = env.metrics(eq)
                    fd = SK.frontier_dd(front, m["cagr"])
                    rows.append(dict(cand=n, basis=basis, slip=slip, capital=cap, cagr=m["cagr"], dd=m["dd"], REP=m["REP"],
                                     IS=m["IS"], b3_cagr=b3[0], b3_dd=b3[1],
                                     gain_pp=None if fd is None else (m["dd"] - fd) * 100,
                                     dual=bool(m["cagr"] > b3[0] and m["dd"] > b3[1])))
    d = pl.DataFrame(rows)
    d.write_csv(OUT / "tilt.csv")
    pl.Config.set_tbl_width_chars(220)
    print(d.group_by("cand").agg(pl.col("dual").sum().alias("n_dual"), (pl.col("gain_pp") > 0).sum().alias("n_front_pos"),
                                 pl.col("gain_pp").is_null().sum().alias("n_off_front"),
                                 pl.col("gain_pp").median().round(2).alias("med_gain"),
                                 ((pl.col("cagr") - pl.col("b3_cagr")) * 100).median().round(1).alias("med_dcagr"),
                                 ((pl.col("dd") - pl.col("b3_dd")) * 100).median().round(2).alias("med_ddd"),
                                 ((pl.col("dd") - pl.col("b3_dd")) * 100).min().round(2).alias("min_ddd")).sort("cand"))


if __name__ == "__main__":
    main()
