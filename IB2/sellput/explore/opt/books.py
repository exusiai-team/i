"""各标的 Book 的构造（加工后的链缓存到 opt/_enriched）。"""
from __future__ import annotations

from datetime import date

import polars as pl

from bt import COLS, Book
from chain import enrich, rates
from data import CACHE, ENRICHED, THETA_EXTRA, load, yf_daily

SETTLE_TICKER = {"SPXW": "^GSPC", "SPX": "^GSPC", "NDXP": "^NDX", "RUTW": "^RUT"}
FEE = {"SPXW": 1.2, "VIX": 1.2}          # 每张每腿：IBKR 佣金 + 交易所/监管费（SPX 类约 $0.6 exchange fee）


def enriched(sym: str, max_dte: int, refresh: bool = False, columns: list[str] | None = None) -> pl.DataFrame:
    p = ENRICHED / f"{sym}_dte{max_dte}.parquet"
    # load() 也读 data/extra/theta/raw/<SYM>/（Value 订阅补下的 2020 起 EOD），只有那边有数据时同样能建
    src = sorted(f for d in (CACHE / sym, THETA_EXTRA / sym) for f in d.glob(f"{sym}_eod_*.parquet"))
    if not src:
        raise FileNotFoundError(f'no raw option cache for {sym}')
    if p.exists() and not refresh and p.stat().st_mtime > max(f.stat().st_mtime for f in src):
        return pl.read_parquet(p, columns=columns)
    e = enrich(load(sym, max_dte))
    p.parent.mkdir(parents=True, exist_ok=True)
    e.write_parquet(p)
    return e


def settle_prices(sym: str) -> dict:
    t = SETTLE_TICKER.get(sym, sym)
    d = yf_daily(t)
    return dict(zip(d["date"].to_list(), d["close"].to_list()))


def book(sym: str, max_dte: int, slip: float = 0.5, fee: float | None = None, refresh: bool = False) -> Book:
    return Book(enriched(sym, max_dte, refresh, columns=COLS), settle_prices(sym),
                fee=FEE.get(sym, 0.65) if fee is None else fee, slip=slip)


def safe_workers(per_worker_gb: float, reserve_gb: float = 6.0, cap: int | None = None) -> int:
    """按当前可用内存定进程数：每个 worker 各自载入一份盘口（Windows 无 fork，不能共享）。
    2026-09-28 教训：10 个 worker × 4.8 GB 撑爆 32 GB 内存。"""
    import os

    import psutil
    free = psutil.virtual_memory().available / 1e9
    n = int(max(1, (free - reserve_gb) // per_worker_gb))
    return max(1, min(n, cap or os.cpu_count() or 1))


def cash_rate(haircut: float = 0.005) -> dict:
    """闲置现金日利率：T-bill − haircut（IBKR 约 benchmark − 0.5%），按 1/252。"""
    r = rates()
    return {d: max(x - haircut, 0) / 252 for d, x in zip(r["date"].to_list(), r["r"].to_list())}
