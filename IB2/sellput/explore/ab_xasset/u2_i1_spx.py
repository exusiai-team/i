"""U 口径下 SPX 30 天 put 价差（362 行）：建面板、逐笔、单独账户与加进 U 默认档的 6 条件检验。

问题：原笔记里 SPX 30 天价差单流 Sharpe 约 0.9、账户 13% / −9.4%（含利息）远低于基准，放进 B 时"占住额度挤掉周末流"。U 下
（SPXW 现金结算无到期买回、slip {0.5, 1.0}、$25k / $100k / $1M、整数张）是否改变？
方法
  面板 = ab_xasset/panel.py 同一机器（真实 SPXW EOD，只留 NYSE 交易日，opt/g01_paths.one 选腿），开仓日周一，H = 21 个交易日
  （≈ 30 个日历日，max_gap = normal_gap），Δ ∈ {0.05, 0.10, 0.15}、宽度 ∈ {0.02, 0.04}，出场 持有到期 / 止盈 50%。
  1) 逐笔：mean ror、Sharpe、各段（P0 / DEV / REP）、最差一笔、slip 0.5 / 1.0。
  2) 单独账户：u2_i1_lib.run（weights 只含 SPX 流，无尾部预算），6 个条件。
  3) 加进默认档（C80G / B4G / B4XG）：SPX 流 rf ∈ {0.05, 0.10, 0.20}，排在最后抢额度（"挤额度"的最有利读法是排最前，另报最前）。
输出 out/u2_i1_panel_SPXW.pkl（面板）、out/u2_i1_spx_trades.csv、out/u2_i1_spx_acct.csv、out/u2_i1_spx_sum.csv。
用法：python -B u2_i1_spx.py panel | trades | acct | sum
"""
from __future__ import annotations

import pickle
import sys
import time
from dataclasses import replace

import numpy as np
import polars as pl

import common as C
import u2_i1_lib as L

H = 21
DELTAS = (0.05, 0.10, 0.15)
WIDTHS = (0.02, 0.04)
WDS = (0,)


def build_panel():
    from books import safe_workers  # noqa: F401
    import panel as P
    from g01_paths import one
    from strategy import normal_gap
    b = P.book("SPXW", 60)
    rows, t0 = [], time.time()
    dates = [t for t in b.dates if t.weekday() in WDS and t <= C.END]
    for t in dates:
        wd = t.weekday()
        for dl in DELTAS:
            for w in WIDTHS:
                x = one(b, t, {"h": H, "max_gap": normal_gap(wd, H), "put": (dl, w)})
                if x is not None:
                    x.update(sym="SPXW", wd=wd, H=H, delta=dl, width=w)
                    rows.append(x)
    (C.OUT / "u2_i1_panel_SPXW.pkl").write_bytes(pickle.dumps(rows))
    print(f"{len(dates)} 个开仓日，{len(rows)} 笔，{time.time() - t0:.0f}s")


def reg_streams():
    for dl in DELTAS:
        for w in WIDTHS:
            for tpv, tag in ((None, "hold"), (0.5, "tp50")):
                L.reg(f"spx30_d{int(dl * 100)}_w{int(w * 100)}_{tag}", "SPXW", 0, H, dl, w, tpv)


reg_streams()


def merge_panel():
    """把 H = 21 的 SPXW 面板并进 transfer.panel("SPXW")（lib._trades 只读那份；panel_SPXW.pkl 里没有 H = 21 的格）。"""
    f = C.OUT / "u2_i1_panel_SPXW.pkl"
    if not f.exists():
        return
    import transfer as TR
    d = TR.panel("SPXW")
    for p in pickle.loads(f.read_bytes()):
        d.setdefault((p["wd"], p["H"], p["delta"], p["width"]), {})[p["t0"]] = p


merge_panel()

# 30 天持有期几乎都含 FOMC：U 的"h ≥ 2 持有期含 FOMC 不开"是给 1–3 天的流定的，套在 SPX 30 天上每格只剩约 10 笔。
# 原 SPX 30 天检验不设 FOMC 门槛，这里 SPX 流同样不设（VIX ≤ 30 照旧）。
_stream_trades = L.stream_trades


def _spx_stream_trades(sd, name, var, slip, gates):
    if name.startswith("spx30_"):
        gates = replace(gates, fomc=False)
    return _stream_trades(sd, name, var, slip, gates)


L.stream_trades = _spx_stream_trades


def trades_table():
    import g_lib
    rows = []
    for slip in (0.5, 1.0):
        for dl in DELTAS:
            for w in WIDTHS:
                for tpv, tag in ((None, "hold"), (0.5, "tp50")):
                    d = L.sdef(f"spx30_d{int(dl * 100)}_w{int(w * 100)}_{tag}")
                    ts = L.LIB._trades("SPXW", 0, H, dl, w, tpv, slip, L.LIB.Gates(basis="patched", fomc=False))
                    if not ts:
                        continue
                    ror = np.array([x.pnl.sum() / x.risk for x in ts])
                    seg = np.array([L.LIB.metrics.__globals__["gl"].__name__ and ("P0" if x.t0 <= C.P0_END else ("DEV" if x.t0 <= C.CUT else "REP")) for x in ts])
                    rows.append(dict(slip=slip, delta=dl, width=w, exit=tag, n=len(ts), mean=float(ror.mean()), sh_trade=float(ror.mean() / ror.std(ddof=1)),
                                     worst=float(ror.min()), lose=float((ror < 0).mean()),
                                     **{g: float(ror[seg == g].mean()) if (seg == g).any() else float("nan") for g in ("P0", "DEV", "REP")}))
    d = pl.DataFrame(rows)
    d.write_csv(C.OUT / "u2_i1_spx_trades.csv")
    pl.Config.set_tbl_rows(60); pl.Config.set_tbl_width_chars(220)
    print(d.with_columns(pl.col(pl.Float64).round(4)))


NAMES = [f"spx30_d{int(dl * 100)}_w{int(w * 100)}_{tag}" for dl in DELTAS for w in WIDTHS for tag in ("hold", "tp50")]


def job(a):
    kind, name, rf, cond = a
    t = {"C80G": "C80G", "B4G": "B4G", "B4XG": "B4XG"}.get(kind)
    if t is None:                                                            # 单独账户
        w, sc, cp = {name: rf}, (), None
    else:
        w, sc, cp = L.tier_spec(t)
        if kind.endswith("-first"):
            pass
        w = {**w, name: rf}
    r = L.cond_row(f"{kind}|{name}|{rf}", w, sc, cp, cond, ledger=False)
    return dict(kind=kind, name=name, rf=rf, **r)


def job2(a):
    """排最前抢额度。"""
    t, name, rf, cond = a
    w, sc, cp = L.tier_spec(t)
    w = {name: rf, **w}
    r = L.cond_row(f"{t}-first|{name}|{rf}", w, sc, cp, cond)
    return dict(kind=f"{t}-first", name=name, rf=rf, **r)


def main_acct():
    from multiprocessing import Pool
    best = ["spx30_d10_w4_tp50", "spx30_d5_w4_hold", "spx30_d10_w4_hold", "spx30_d5_w2_hold", "spx30_d15_w4_tp50"]
    jobs = [("solo", n, rf, c) for n in best for rf in (0.1, 0.3) for c in L.CONDS]
    jobs += [(t, n, rf, c) for t in ("C80G", "B4G", "B4XG") for n in best[:3] for rf in (0.05, 0.1, 0.2) for c in L.CONDS]
    jobs2 = [(t, n, rf, c) for t in ("C80G", "B4G", "B4XG") for n in best[:3] for rf in (0.05, 0.1, 0.2) for c in L.CONDS]
    base = [("base", t, c) for t in ("C80G", "B4G", "B4XG") for c in L.CONDS]
    with Pool(3) as p:
        rows = p.map(job, jobs, chunksize=4) + p.map(job2, jobs2, chunksize=4) + p.map(base_job, base)
    pl.DataFrame(rows, infer_schema_length=None).write_csv(C.OUT / "u2_i1_spx_acct.csv")


def base_job(a):
    _, t, c = a
    w, sc, cp = L.tier_spec(t)
    r = L.cond_row(f"{t}|base", w, sc, cp, c)
    return dict(kind=t, name="base", rf=0.0, **r)


def main_sum():
    d = pl.read_csv(C.OUT / "u2_i1_spx_acct.csv")
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(220)
    solo = d.filter(pl.col("kind") == "solo")
    print(solo.group_by("name", "rf").agg(pl.col("cagr").median().round(3), pl.col("dd").median().round(3), pl.col("calmar").median().round(2),
                                          pl.col("n").median()).sort("name", "rf"))
    out = []
    for kind in ("C80G", "B4G", "B4XG"):
        for pre in ("", "-first"):
            for (name, rf), g in d.filter(pl.col("kind") == f"{kind}{pre}").group_by("name", "rf"):
                b = d.filter((pl.col("kind") == kind) & (pl.col("name") == "base"))
                j = g.join(b, on=["slip", "capital"], suffix="_b")
                m = g.filter((pl.col("slip") == 0.5) & (pl.col("capital") == 25_000)).row(0, named=True)
                mb = b.filter((pl.col("slip") == 0.5) & (pl.col("capital") == 25_000)).row(0, named=True)
                out.append(dict(tier=kind, order="first" if pre else "last", name=name, rf=rf, dual=int(((j["cagr"] > j["cagr_b"]) & (j["dd"] >= j["dd_b"])).sum()),
                                cagr=m["cagr"], dd=m["dd"], cagr_b=mb["cagr"], dd_b=mb["dd"], d_cagr_med=float((j["cagr"] - j["cagr_b"]).median()),
                                d_dd_med=float((j["dd"] - j["dd_b"]).median()), n=m["n"]))
    o = pl.DataFrame(out).sort("tier", "order", "name", "rf")
    o.write_csv(C.OUT / "u2_i1_spx_sum.csv")
    print(o.with_columns(pl.col(pl.Float64).round(4)))


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.set_start_method("spawn")  # Linux 默认 fork 会继承 polars 线程池，子进程第一次并行调用就卡死；spawn 与原 Windows 环境一致
    {"panel": build_panel, "trades": trades_table, "acct": main_acct, "sum": main_sum}[sys.argv[1]]()
