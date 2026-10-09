"""账户层迁移：A / B2 档（不设尾部预算的两个底档）的 IWM 流整体换成别的标的 U，再把短腿 Δ、宽度整体扫一遍。

问题：在 IWM 上 Δ 是杠杆旋钮（R1：全部 IWM 流 0.25Δ 年化 +34pp、回撤深 7pp；0.15Δ −68pp），0.20Δ / 原宽度落在 Calmar 的高处。
换一个标的，同一套"流结构 + 比例"下 Calmar 的高点还在不在 0.20Δ / 原宽度附近？在 = 参数是结构性的；不在 = IWM 特调。
口径与 README 相同（r1_robust/lib：整数张、无利息、上一日权益定仓、在场最大亏损 ≤ 100% 权益、README 日历与 FOMC），
SPY 流保持 SPY 不变；只读本地缓存。SPXW、RUTW 一张合约名义太大，只报 $1M。
输出 out/transfer.csv。
"""
from __future__ import annotations

import pickle
import sys
from functools import lru_cache
from multiprocessing import Pool

import common as C

sys.path.insert(0, str(C.OPT / "r1_robust"))

DELTAS = (0.10, 0.15, 0.20, 0.25, 0.30)
WSCALE = (0.5, 1.0)
UNDER = {"IWM": (25_000, 1_000_000), "SPY": (25_000, 1_000_000), "QQQ": (25_000, 1_000_000),
         "SPXW": (1_000_000,), "RUTW": (1_000_000,)}
TIERS = ("A", "B2")


@lru_cache(maxsize=None)
def panel(sym: str) -> dict:
    """面板 (wd, H, Δ, 宽度) → {t0: 路径}；有 panel_<SYM>_x.pkl（扩展网格，格子与基本面板不重叠）时一并读入。"""
    out: dict = {}
    x = C.PANELS / f"panel_{sym}_x.pkl"
    for f in [C.PANELS / f"panel_{sym}.pkl"] + ([x] if x.exists() else []):
        for p in pickle.loads(f.read_bytes()):
            out.setdefault((p["wd"], p["H"], p["delta"], p["width"]), {})[p["t0"]] = p
    return out


def _lib():
    import g_lib
    g_lib.panel = panel                 # 换成本目录的面板（IWM / SPY 与 opt/out/g01 逐笔相同，见 note）
    import lib
    return lib


def defs_for(tier: str, U: str, delta: float | None, ws: float):
    lib = _lib()
    w = dict(lib.S.TIERS[tier])
    defs = {}
    for n in w:
        d = lib.stream_def(n)
        if d["sym"] == "IWM":
            d.update(sym=U, width=round(d["width"] * ws, 4))
            if delta is not None:
                d["delta"] = delta
        defs[n] = d
    return defs, w


def one(args):
    tier, U, delta, ws, capital = args
    lib = _lib()
    defs, w = defs_for(tier, U, delta, ws)
    eq, done, _ = lib.run(defs, w, 0.5, capital, lib.Gates(), (), None)
    m = lib.metrics(eq)
    return dict(tier=tier, U=U, delta=delta, wscale=ws, capital=capital, n=len(done), **m)


def main():
    import polars as pl
    jobs = [(t, U, d, ws, cap) for t in TIERS for U, caps in UNDER.items() for cap in caps for d in DELTAS for ws in WSCALE]
    with Pool(6) as pool:
        rows = pool.map(one, jobs)
    df = pl.DataFrame(rows)
    df.write_csv(C.OUT / "transfer.csv")
    pl.Config.set_tbl_rows(400); pl.Config.set_tbl_width_chars(220)
    print(df.select("tier", "U", "capital", "delta", "wscale", "n",
                    *[pl.col(c).round(3) for c in ("cagr", "dd", "calmar", "sharpe", "IS", "REP")]))


if __name__ == "__main__":
    main()
