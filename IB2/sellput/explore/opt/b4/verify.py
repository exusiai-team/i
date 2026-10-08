"""档位定稿验证（B4 对 B3）：python verify.py [OLD NEW]，缺省 B3 B4。只用 strategy.TIERS / TAIL_SCEN / TAIL_CAP。
由 b3/verify.py 泛化而来（档位名参数化，其余逐字相同）。

1. tail.portfolio_tail(caps=None) 与 bt.portfolio 逐日一致（B2、B3 权重、两种 slip、三种资金）。
2. README 口径（仓库现行 events.parquet 日历，$25k、slip 0.5、上一日权益定仓）B2 / B3 全部指标；$1M；对手价；补 2023-06-14 的日历。
3. 按 ISO 周 block bootstrap（g21_robust 同法，5000 次，种子 0）。
4. 账本尾部：每个开仓日开仓后的情景内在价值 / 权益，按周末组（周四、周五）与周一组分开取历史最坏；B3 ≤ B2 逐情景核对。
5. plan.plan 演练：在回测被预算削减的开仓日，用该日 ThetaData EOD 盘口 + 回测的存续仓位 + 回测定仓权益调用 plan，
   传同一收盘价作情景基准，对比 plan 与回测的张数。
写 b3/out/verify.json。
"""
from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
sys.path.insert(0, str(HERE.parent / "b2_gate_research"))
sys.path.insert(0, str(HERE.parent))
import gate_lib as gl  # noqa: E402


def bootstrap(eq, n=5000, seed=0):
    """g21_robust.bootstrap 的原样拷贝（避免导入它的模块级依赖）。"""
    rng = np.random.default_rng(seed)
    e = eq.with_columns(pl.col("date").dt.strftime("%G-%V").alias("wk"))
    v = e["equity"].to_numpy()
    d = v[1:] / v[:-1] - 1
    blocks = {}
    for w, x in zip(e["wk"].to_list()[1:], d):
        blocks.setdefault(w, []).append(x)
    B = list(blocks.values())
    k = len(B)
    yrs = (e["date"][-1] - e["date"][0]).days / 365.25
    cagr, mdd = [], []
    for _ in range(n):
        path = np.cumprod(1 + np.concatenate([B[i] for i in rng.integers(0, k, k)]))
        cagr.append(path[-1] ** (1 / yrs) - 1)
        mdd.append((path / np.maximum.accumulate(path) - 1).min())
    return np.array(cagr), np.array(mdd)


def main():
    OUT.mkdir(exist_ok=True)
    off = gl.Offline()
    import strategy as S
    import tail
    from bt import portfolio
    from g17_verify import sharpe_full
    patched, unpatched = S._FOMC, frozenset(S._FOMC - {gl.FOMC_PATCH})
    sym = {n: S.STREAMS[n].sym for n in S.STREAMS}
    spot = {s: {r["date"]: float(r["close"]) for r in off.yf_daily(s).iter_rows(named=True)} for s in ("IWM", "SPY")}
    cal = off.calendar()
    OLD, NEW = (sys.argv[1], sys.argv[2]) if len(sys.argv) > 2 else ("B3", "B4")
    caps = S.TAIL_CAP[NEW]
    res = {"old": OLD, "new": NEW, "TIERS_new": S.TIERS[NEW], "TAIL_SCEN": S.TAIL_SCEN, "TAIL_CAP": caps}

    def trades(tier, basis, slip):
        S._FOMC = patched if basis == "patched" else unpatched
        off.tier = S.TIERS[tier]
        off._streams_cache.pop(slip, None)
        out = off.flatten(off.load_streams(slip))
        off._streams_cache.pop(slip, None)
        S._FOMC = patched
        return out

    def run(tier, basis, slip, cap):
        tr = trades(tier, basis, slip)
        eq, done, cut = tail.portfolio_tail(tr, cal, 0.1, cap, spot, sym, S.tail_scen(tier), S.TAIL_CAP.get(tier))
        return eq.with_columns(pl.col("equity") / cap), done, cut

    # 1. 等价
    eqv = []
    for tier in (OLD, NEW):
        for slip in gl.SLIPS:
            tr = trades(tier, "readme", slip)
            for cap in gl.CAPITALS:
                a, _, _ = tail.portfolio_tail(tr, cal, 0.1, cap, spot, sym)
                b, _ = portfolio(tr, cal, 0.1, max_util=1.0, cash_rate=None, integer_notional=cap)
                eqv.append(float((a["equity"] - b["equity"]).abs().max()))
    assert max(eqv) == 0.0, eqv
    res["caps_none_equals_bt_portfolio"] = dict(runs=len(eqv), max_abs_diff=max(eqv))
    # 2. 指标
    rows, curves = [], {}
    for tier in (OLD, NEW):
        for basis in ("readme", "patched"):
            for slip in gl.SLIPS:
                for cap in gl.CAPITALS:
                    eq, done, cut = run(tier, basis, slip, cap)
                    r = off.report(eq)
                    curves[(tier, basis, slip, cap)] = (eq, done)
                    rows.append(dict(tier=tier, basis=basis, slip=slip, capital=cap, cagr=r["cagr"], dd=r["dd"],
                                     sharpe=sharpe_full(eq), P0=r["P0"], DEV=r["DEV"], REP=r["REP"], REP_dd=r["REP_dd"],
                                     worst_m=r["worst_m"], pos_m=r.get("pos_m"), cuts=cut,
                                     peak_util=float(eq["util"].max())))
    m = pl.DataFrame(rows)
    m.write_csv(OUT / ("metrics.csv" if (OLD, NEW) == ("B3", "B4") else f"metrics_{OLD}_{NEW}.csv"))
    res["metrics"] = rows
    pl.Config.set_tbl_rows(30)
    pl.Config.set_tbl_width_chars(250)
    pl.Config.set_tbl_cols(16)
    print(m.select("tier", "basis", "slip", "capital", (pl.col("cagr") * 100).round(1), (pl.col("dd") * 100).round(2),
                   pl.col("sharpe").round(2), (pl.col("P0") * 100).round(0), (pl.col("DEV") * 100).round(0),
                   (pl.col("REP") * 100).round(0), (pl.col("REP_dd") * 100).round(1), (pl.col("worst_m") * 100).round(1),
                   "pos_m", "cuts", pl.col("peak_util").round(2)))
    # 分年
    yr = {}
    for tier in (OLD, NEW):
        eq = curves[(tier, "readme", 0.5, 25_000)][0]
        y = eq.group_by(pl.col("date").dt.year().alias("y"), maintain_order=True).agg(pl.col("equity").last())
        v = np.concatenate([[1.0], y["equity"].to_numpy()])
        yr[tier] = {int(a): float(b) for a, b in zip(y["y"], v[1:] / v[:-1] - 1)}
    res["by_year"] = yr
    print("by_year", {t: {k: round(v * 100) for k, v in d.items()} for t, d in yr.items()})
    # 3. bootstrap
    bs = {}
    for tier in (OLD, NEW):
        c, d = bootstrap(curves[(tier, "readme", 0.5, 25_000)][0])
        bs[tier] = dict(cagr_p5=float(np.quantile(c, .05)), cagr_p50=float(np.median(c)), cagr_p95=float(np.quantile(c, .95)),
                        dd_p50=float(np.median(d)), dd_p5=float(np.quantile(d, .05)), dd_p1=float(np.quantile(d, .01)))
    res["bootstrap"] = bs
    print("bootstrap", {t: {k: round(v * 100, 1) for k, v in d.items()} for t, d in bs.items()})
    # 4. 账本尾部
    tails = {}
    for tier in (OLD, NEW):
        for cap in gl.CAPITALS:
            eq, done = curves[(tier, "readme", 0.5, cap)]
            prev = dict(zip(cal, np.concatenate([[1.0], eq["equity"].to_numpy()[:-1]]) * cap))
            for grp, days in (("weekend", {4}), ("monday", {0})):
                tails[f"{tier}|{cap}|{grp}"] = tail.book_worst(done, cal, spot, sym, S.tail_scen(NEW), prev, weekdays=days)
    ok_dom = all(b3 >= b2 - 1e-9 for cap in gl.CAPITALS for grp in ("weekend", "monday")
                 for b2, b3 in zip(tails[f"{OLD}|{cap}|{grp}"], tails[f"{NEW}|{cap}|{grp}"]))
    res["book_tail"] = tails
    res["book_tail_b3_within_cap_all"] = all(v >= -c - 1e-9 for cap in gl.CAPITALS for g, wd in (("weekend", 4), ("monday", 0))
                                               for v, c in zip(tails[f"{NEW}|{cap}|{g}"], caps[wd]))
    res["book_tail_b3_not_worse_than_b2_everywhere"] = ok_dom
    for g in ("weekend", "monday"):
        print("tail", g, OLD, [round(x * 100) for x in tails[f"{OLD}|25000|{g}"]], NEW, [round(x * 100) for x in tails[f"{NEW}|25000|{g}"]])
    print(f"{NEW} within cap:", res["book_tail_b3_within_cap_all"], f"| {NEW} ≤ {OLD} per group/capital:", ok_dom)
    # 5. plan 演练
    import plan as P
    from data import load
    eq, done = curves[(NEW, "readme", 0.5, 100_000)]
    eqv_prev = dict(zip(cal, np.concatenate([[1.0], eq["equity"].to_numpy()[:-1]]) * 100_000))
    _, done_nocap, _ = tail.portfolio_tail(trades(NEW, "readme", 0.5), cal, 0.1, 100_000, spot, sym)
    nocap = {(t.t0, t.info["stream"]): u for t, u in done_nocap}
    cut_days = sorted({t.t0 for t, u in done if u < nocap.get((t.t0, t.info["stream"]), u)} & {d for d in cal if d.year == 2026})
    drill = []
    vix = dict(zip(*off.yf_daily("^VIX").select("date", "close").to_dict(as_series=False).values()))
    v3 = dict(zip(*off.yf_daily("^VIX3M").select("date", "close").to_dict(as_series=False).values()))
    for d in cut_days[-12:]:
        live = [(t, u) for t, u in done if t.t0 < d < t.dates[-1]]
        ops = [dict(stream=t.info["stream"], sym=sym[t.info["stream"]], expiration=t.legs[0].exp, short=t.legs[0].strike,
                    long=t.legs[1].strike, qty=int(u), credit=-t.cost0, max_loss=t.risk) for t, u in live]
        try:
            chains = {s: load(s, 50, start=d, end=d).drop("date") for s in ("IWM", "SPY")}
        except Exception as e:  # 缓存缺失即记录，不下载
            drill.append(dict(date=str(d), error=repr(e)))
            continue
        p = P.plan(NEW, d, chains, vix[d], eqv_prev[d], ops, v3.get(d), spots={s: spot[s][d] for s in ("IWM", "SPY")})
        bt_q = {t.info["stream"]: int(u) for t, u in done if t.t0 == d}
        pl_q = {o["stream"]: o["qty"] for o in p["open"]}
        drill.append(dict(date=str(d), backtest=bt_q, plan=pl_q, tail_notes=[s for s in p["skip"] if "尾部预算" in s]))
    res["plan_drill"] = drill
    for x in drill:
        print("drill", x)
    (OUT / ("verify.json" if (OLD, NEW) == ("B3", "B4") else f"verify_{OLD}_{NEW}.json")).write_text(json.dumps(res, indent=1, default=str, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
