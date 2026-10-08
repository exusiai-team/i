import sys, polars as pl
sys.path.insert(0, ".")
import lib, tail, strategy as S
env = lib.Env4(); caps = S.TAIL_CAP["B3"]
rows = []
for basis in ("readme", "patched"):
    for slip in (0.5, 1.0):
        for cap in (25_000, 100_000, 1_000_000):
            b3 = env.metrics(env.run(basis, slip, cap, 1.14, caps)[0])
            tr = env.trades(basis, slip, 1.14) + env.new_trades("iwm_fri2", basis, slip, 0.10)
            sym = dict(env.sym); sym["iwm_fri2"] = "IWM"
            eq, done, cut = tail.portfolio_tail(tr, env.cal, 0.1, cap, env.spot, sym, S.TAIL_SCEN, caps)
            m = env.metrics(eq.with_columns(pl.col("equity") / cap))
            rows.append(dict(basis=basis, slip=slip, cap=cap, dcagr=round((m["cagr"]-b3["cagr"])*100, 2), ddd=round((m["dd"]-b3["dd"])*100, 2),
                             dREP=round((m["REP"]-b3["REP"])*100, 1), fills=sum(1 for x, u in done if x.info["stream"] == "iwm_fri2")))
pl.Config.set_tbl_rows(20); print(pl.DataFrame(rows))
