"""把跨标的发现带回现有档位：两组事先写死的候选，在两个口径下评估。

口径
  readme  IWM 原样（README 的 12 个条件：2 日历 × 2 slip × $25k / $100k / $1M）。
  gapfill IWM 周二到期挂牌前（2024-04 前）用 RUTW 同参数真实成交补位（gapfill.py；8 个条件，只有 $100k / $1M）。

候选（都来自 ab_xasset 的跨标的证据，不在 IWM 上调参）
  F1 FOMC 规则只管 h ≤ 2 的流：跨标的 T4 里 h = 5 / 6 的 SPY 流持有期含 FOMC 的单在 SPY、QQQ、SPXW 上都不比其余差，
     而 iwm_mon2（h = 2）在 5 个权益指数上都更差。
  F2 稳健档换成周末为主的 C × k：跨标的 T1 / T2 里周末流在 5 个权益指数上都显著，周一→周二最弱（QQQ ≈ 0，
     同指数 RUTW 配对日只有 IWM 的 2/3），而且 IWM 的周一→周二回测缺了 2024-02-13。k 取 0.70 / 0.80 / 0.84 / 0.90。
输出 out/feedback.csv、out/feedback_tail.csv（账本尾部：A5 与 C × k 周五组、周一组在细网格情景下的历史最坏值）。
"""
from __future__ import annotations

import sys
from dataclasses import replace
from multiprocessing import Pool

import numpy as np
import polars as pl

import common as C
import gapfill as GF
import transfer as TR

sys.path.insert(0, str(C.OPT / "r1_robust"))

README12 = [(b, s, c) for b in ("readme", "patched") for s in (0.5, 1.0) for c in (25_000, 100_000, 1_000_000)]
CK = (0.70, 0.80, 0.84, 0.90)


def variants():
    """(标签, 档位, 权重, 尾部情景档位, fomc_hmax)。"""
    S = TR._lib().S
    out = []
    for t in ("A5", "C", "B4", "B4L"):
        out.append((t, t, dict(S.TIERS[t]), t, 99))
        out.append((f"{t}+F1", t, dict(S.TIERS[t]), t, 2))
    for k in CK:
        out.append((f"C×{k:.2f}", "C", {n: w * k for n, w in S.TIERS["C"].items()}, "C", 99))
    return out


def build(weights: dict, slip: float, gates, fill: bool, fomc_hmax: int):
    lib = TR._lib()
    out, sym = [], {}
    for n, rf in weights.items():
        d = lib.stream_def(n)
        g = gates if d["H"] <= fomc_hmax else replace(gates, fomc=False)
        sym[n] = d["sym"]
        for x in lib._trades(d["sym"], d["wd"], d["H"], d["delta"], d["width"], d["tp"], slip, g):
            out.append(replace(x, info={"w": rf / 0.1, "stream": n}))
        if fill and d["sym"] == "IWM" and (d["wd"], d["H"]) in GF.FILL_SLOTS:
            t1 = GF.first_iwm(d["wd"], d["H"], d["delta"], d["width"])
            m = n + "~rutw"
            sym[m] = "RUTW"
            for x in lib._trades("RUTW", d["wd"], d["H"], d["delta"], d["width"], d["tp"], slip, g):
                if x.t0 < t1:
                    out.append(replace(x, info={"w": rf / 0.1, "stream": m}))
    return out, sym


def one(args):
    label, tier, w, scen_tier, hmax, fill, (basis, slip, cap) = args
    lib = TR._lib()
    S = lib.S
    tr, sym = build(w, slip, lib.Gates(basis=basis), fill, hmax)
    spot = {**lib.SPOT, "RUTW": {r["date"]: float(r["close"]) for r in C.yf_daily("^RUT").iter_rows(named=True)}}
    eq, done, cut = GF.portfolio_tail(tr, lib.CAL, 0.1, cap, spot, sym, S.tail_scen(scen_tier), S.TAIL_CAP.get(scen_tier))
    eq = eq.with_columns(pl.col("equity") / cap)
    return dict(label=label, tier=tier, basis_kind="gapfill" if fill else "readme", basis=basis, slip=slip, capital=cap,
                n=len(done), cuts=int(cut), **lib.metrics(eq))


def book_tail(args):
    """README 口径一个条件下，周五组 / 周一组账本在 A5 细网格情景下的历史最坏值（每个情景一个数，负 = 亏）。"""
    import tail
    label, tier, w, scen_tier, hmax, (basis, slip, cap) = args
    lib = TR._lib()
    S = lib.S
    tr, sym = build(w, slip, lib.Gates(basis=basis), False, hmax)
    eq, done, _ = tail.portfolio_tail(tr, lib.CAL, 0.1, cap, lib.SPOT, sym, S.tail_scen(scen_tier), S.TAIL_CAP.get(scen_tier))
    prev = dict(zip(lib.CAL, np.concatenate([[cap], eq["equity"].to_numpy()[:-1]])))
    scen = S.tail_scen("A5")
    return [dict(label=label, basis=basis, slip=slip, capital=cap, wd=wd, scen=j, d_iwm=scen[j][0], d_spy=scen[j][1], v=v)
            for wd in (0, 4) for j, v in enumerate(tail.book_worst(done, lib.CAL, lib.SPOT, sym, scen, prev, weekdays={wd}))]


def main():
    V = variants()
    jobs = [(*v, False, c) for v in V for c in README12] + [(*v, True, c) for v in V for c in GF.CONDS]
    tjobs = [v for v in V if v[0] == "A5" or v[0].startswith("C×") or v[0] == "C"]
    with Pool(6) as pool:
        rows = pool.map(one, jobs)
        trows = [r for x in pool.map(book_tail, [(*v, c) for v in tjobs for c in README12]) for r in x]
    df = pl.DataFrame(rows)
    df.write_csv(C.OUT / "feedback.csv")
    pl.DataFrame(trows).write_csv(C.OUT / "feedback_tail.csv")
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(250)
    print(df.group_by("label", "basis_kind").agg(
        pl.col("cagr").median().round(3), pl.col("dd").median().round(4), pl.col("dd").min().round(4).alias("dd_worst"),
        pl.col("calmar").median().round(2), pl.col("REP").median().round(3)).sort("basis_kind", "label"))


if __name__ == "__main__":
    main()
