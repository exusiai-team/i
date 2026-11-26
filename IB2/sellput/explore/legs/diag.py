"""full.py 的诊断：几个格子的最大回撤区间与区间内亏得最多的单（同一框架回测）。
在 IB2/ 下运行：python -B sellput/explore/legs/diag.py"""
import sys
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
import full  # noqa: E402
from scripts import spec  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402

CELLS = [(0.25, 0.02), (0.25, 0.015), (0.25, 0.03), (0.30, 0.02), (0.20, 0.02), (0.20, 0.015), (0.15, 0.015)]


def main():
    pl.Config.set_tbl_rows(40)
    pl.Config.set_tbl_cols(12)
    pl.Config.set_tbl_width_chars(220)
    m = full.load_market([full.IWMW("IWMWG60")])
    for d, w in CELLS:
        st = type("L", (full.IWMW,), {"VARIANTS": {"x": full.tier("fri2", d, w)}})("x")
        r = backtest(st, m, spec.CAPITAL, (spec.S0, spec.DATA_END))
        e = r.equity.with_columns(pk=pl.col("equity").cum_max())
        e = e.with_columns(dd=pl.col("equity") / pl.col("pk") - 1)
        tr = e.filter(pl.col("dd") == pl.col("dd").min()).row(0, named=True)
        pk = e.filter((pl.col("date") <= tr["date"]) & (pl.col("equity") == tr["pk"]))["date"][-1]
        print(f"== Δ{d} 宽{w:.1%}: 回撤 {tr['dd']:.1%}  {pk} → {tr['date']}")
        print(r.trades.columns if d == 0.25 and w == 0.02 else "", end="")
        t = r.trades.filter((pl.col("opened").cast(pl.Date) >= pk) & (pl.col("opened").cast(pl.Date) <= tr["date"]))
        print(t.sort("pnl").head(6))


if __name__ == "__main__":
    main()
