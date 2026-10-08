import sys, polars as pl
sys.path.insert(0, ".")
import lib, tail, strategy as S
import select_k as SK
env = lib.Env4(); caps = S.TAIL_CAP["B3"]
KS = [round(1.10 + 0.02 * i, 2) for i in range(11)]
rows = []
for basis in ("readme", "patched"):
    for slip in (0.5, 1.0):
        for cap in (25_000, 100_000, 1_000_000):
            front = [(env.metrics(env.run(basis, slip, cap, k, caps)[0]), k) for k in KS]
            tr = env.trades(basis, slip, 1.14) + env.new_trades("iwm_fri2", basis, slip, 0.10)
            sym = dict(env.sym); sym["iwm_fri2"] = "IWM"
            m = env.metrics(tail.portfolio_tail(tr, env.cal, 0.1, cap, env.spot, sym, S.TAIL_SCEN, caps)[0].with_columns(pl.col("equity") / cap))
            better = [(f["cagr"], f["dd"], k) for f, k in front if f["cagr"] >= m["cagr"]]
            best_dd = max((d for c, d, k in better), default=None)
            rows.append(dict(basis=basis, slip=slip, cap=cap, cagr=round(m["cagr"]*100, 1), dd=round(m["dd"]*100, 2),
                             family_max_cagr=round(max(f["cagr"] for f, k in front)*100, 1),
                             family_best_dd_at_ge_cagr=None if best_dd is None else round(best_dd*100, 2),
                             dominated=best_dd is not None and best_dd > m["dd"]))
pl.Config.set_tbl_rows(20); pl.Config.set_tbl_width_chars(200); d = pl.DataFrame(rows); print(d); print("dominated by B3 family:", d["dominated"].sum(), "/ 12")
