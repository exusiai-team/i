"""不爆仓约束的放大档：B4 × k，尾部上限改为所有情景 ≤ cap_all × 权益（周一、周五都设；另加历史真实最坏的几组联合跌幅作情景）。
cap_all ∈ {0.95, 0.90}，k ∈ {1.1, 1.2, 1.25, 1.3, 1.4}；12 条件对 B4 的 Calmar 比值与年化 / 回撤差。写 out_survival.csv。"""
from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import polars as pl

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "b2_gate_research"))
sys.path.insert(0, str(HERE.parent))
import gate_lib as gl  # noqa: E402
import strategy as S  # noqa: E402
import tail  # noqa: E402

# 原 11 个情景 + 1990 年以来 B4 会开仓的窗口里真实出现过的最坏联合跌幅（history.py）
HIST = ((0.0612, 0.0687), (0.0476, 0.0388), (0.0636, 0.0628), (0.0644, 0.0422), (0.0666, 0.0376))
SCEN = tuple(S.TAIL_SCEN) + HIST


def main():
    off = gl.Offline()
    patched, unpatched = S._FOMC, frozenset(S._FOMC - {gl.FOMC_PATCH})
    sym = {n: S.STREAMS[n].sym for n in S.STREAMS}
    spot = {s: {r["date"]: float(r["close"]) for r in off.yf_daily(s).iter_rows(named=True)} for s in ("IWM", "SPY")}
    cal = off.calendar()
    rows = []
    for basis in ("readme", "patched"):
        for slip in (0.5, 1.0):
            S._FOMC = patched if basis == "patched" else unpatched
            off.tier = S.TIERS["B4"]
            off._streams_cache.pop(slip, None)
            tr = off.flatten(off.load_streams(slip))
            off._streams_cache.pop(slip, None)
            S._FOMC = patched
            for cap in (25_000, 100_000, 1_000_000):
                def run(k, caps, scen):
                    t = [replace(x, info={**x.info, "w": x.info["w"] * k}) for x in tr]
                    eq = tail.portfolio_tail(t, cal, 0.1, cap, spot, sym, scen, caps)[0].with_columns(pl.col("equity") / cap)
                    r = off.report(eq)
                    return r["cagr"], r["dd"], r["REP"]
                b = run(1.0, S.TAIL_CAP["B4"], S.TAIL_SCEN)
                for ca in (0.95, 0.90):
                    caps = {0: (ca,) * len(SCEN), 4: (ca,) * len(SCEN), 3: (ca,) * len(SCEN)}
                    for k in (1.1, 1.2, 1.25, 1.3, 1.4):
                        c, d, rep = run(k, caps, SCEN)
                        rows.append(dict(cand=f"cap{ca}_k{k}", basis=basis, slip=slip, capital=cap, cagr=c, dd=d, REP=rep,
                                         calmar=c / -d, b4_calmar=b[0] / -b[1], ratio=(c / -d) / (b[0] / -b[1]),
                                         dcagr=(c - b[0]) * 100, ddd=(d - b[1]) * 100))
    d = pl.DataFrame(rows)
    d.write_csv(HERE / "out_survival.csv")
    pl.Config.set_tbl_rows(20)
    print(d.group_by("cand").agg((pl.col("ratio") > 1).sum().alias("n_above"), pl.col("ratio").median().round(3).alias("med_ratio"),
                                 pl.col("ratio").min().round(3).alias("min_ratio"), (pl.col("cagr") * 100).median().round(1).alias("cagr"),
                                 (pl.col("dd") * 100).median().round(2).alias("dd"), pl.col("dcagr").median().round(1),
                                 pl.col("ddd").median().round(2)).sort("cand"))


if __name__ == "__main__":
    main()
