"""在只有 release 数据（data.zip 解出的 IB2/data/）的新环境里重建 U 重测要用、但不在仓库里的两份 opt/out 缓存。

  trades  opt/out/trades/：对 B2 档每条流调用 final.gen_trades（lib.CAL 是 B2 各流成交日的并集，gate_lib / unified 都要用）。
          slip 0.5 与 1.0 各一遍。
  g14     opt/out/g14_cells.parquet 的 put 侧（u2_i1_joint 只读 right == "P"）：opt/g14_call_cells.cells 同一套逐格统计，
          面板换成本目录 transfer.panel 的 IWM / SPY 面板（与 opt/out/g01 逐笔相同）。
用法：python -B u2_rebuild_caches.py trades | g14
"""
from __future__ import annotations

import sys
import time

import polars as pl

import common as C


def rebuild_trades():
    import final
    import strategy
    tier = strategy.TIERS["B2"]
    for slip in (0.5, 1.0):
        for name in tier:
            spec = strategy.backtest_spec(strategy.STREAMS[name])
            t = time.time()
            n = len(final.gen_trades(spec["cfg"], slip))
            print(name, slip, n, f"{time.time() - t:.0f}s", flush=True)


def rebuild_g14():
    import g14_call_cells as G
    import transfer as TR
    allc = []
    for sym in ("IWM", "SPY"):
        rows = [p for d in TR.panel(sym).values() for p in d.values()]
        allc += G.cells(rows, sym, "P")
    c = pl.DataFrame(allc)
    c.write_parquet(C.OPT / "out" / "g14_cells.parquet")
    robust = c.filter((pl.col("P0") > 0) & (pl.col("DEV") > 0) & (pl.col("t_is") > 2) & (pl.col("P0_n") >= 10))
    print(f"写出 opt/out/g14_cells.parquet：{c.height} 格，IS 稳健 {robust.height} 格")


if __name__ == "__main__":
    {"trades": rebuild_trades, "g14": rebuild_g14}[sys.argv[1]]()
