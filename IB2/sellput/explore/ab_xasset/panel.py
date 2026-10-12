"""逐笔路径面板：每个标的、每个开仓日、每个 (h, Δ, 宽度) 一笔价差，选腿与 strategy.py / plan.py 相同（opt/g01_paths.one）。

一笔记录开仓到到期前每个收盘的盯市 m、平仓滑点 h、短腿 |Δ| / IV / 远期，到期按结算价内在价值（与 opt/g01 同口径），
所以任意 slip、止盈规则都能离线重放。输出 out/panel_<SYM>.parquet（THETADATA_TIER=value 时 long/，2020 起），
列式、按格子惰性读，见 panel_io.py（入库的旧 out/panel_<SYM>.pkl 第一次读时就地转成 parquet）。
用法：python panel.py SYM [SYM ...]；--extra 只建扩展网格（common.DELTAS_X / WIDTHS_X）→ panel_<SYM>_x.parquet
"""
from __future__ import annotations

import sys
import time
import multiprocessing as mp

import polars as pl

import common as C
import panel_io
from books import FEE, Book, COLS, enriched, safe_workers, settle_prices
from g01_paths import one
from strategy import normal_gap

_B = None


def book(sym: str, max_dte: int) -> Book:
    """books.book，但只留 NYSE 交易日（^GSPC 有收盘的日子）：SPXW 等原始 EOD 在休市日也有一行陈旧盘口，
    会把"之后第 h 个交易日"算错（例：周五 → 休市的周一算 h = 1）。"""
    q = enriched(sym, max_dte, columns=COLS).filter(_nyse())
    return Book(q, settle_prices(sym), fee=FEE.get(sym, 0.65), slip=0.5)


def _nyse() -> pl.Expr:
    return pl.col("date").is_in(C.yf_daily("^GSPC")["date"].implode())


def book_dates(sym: str, max_dte: int) -> list:
    """= book(sym, max_dte).dates，只读两列（不建 Book：IWM / SPY 一份约 0.6 GB）。"""
    q = enriched(sym, max_dte, columns=["date", "ask"]).filter(_nyse() & (pl.col("ask") > 0))   # Book 的 lean 只留 ask > 0
    return sorted(q["date"].unique().to_list())


def _init(sym):
    global _B
    _B = book(sym, C.UNIVERSE[sym][0])


def grid(extra: bool):
    """extra = False：基本网格 DELTAS × WIDTHS；True：只建扩展出来的格子（DELTAS_X 或 WIDTHS_X 至少占一个）。"""
    if not extra:
        return [(dl, w) for dl in C.DELTAS for w in C.WIDTHS]
    return [(dl, w) for dl in C.DELTAS + C.DELTAS_X for w in C.WIDTHS + C.WIDTHS_X if dl in C.DELTAS_X or w in C.WIDTHS_X]


def run_dates(args):
    sym, ts, extra = args
    out = []
    for t in ts:
        wd = t.weekday()
        for H in C.H_BY_WD[wd]:
            for dl, w in grid(extra):
                x = one(_B, t, {"h": H, "max_gap": normal_gap(wd, H), "put": (dl, w)})
                if x is not None:
                    x.update(sym=sym, wd=wd, H=H, delta=dl, width=w)
                    out.append(x)
    return out


def build(sym: str, extra: bool = False):
    max_dte, start = C.UNIVERSE[sym]
    # 主进程先建好 opt/_enriched/<SYM>_dte<N>.parquet，worker 直接读
    dates = [t for t in book_dates(sym, max_dte) if (start is None or t >= start) and t <= C.END]
    w = safe_workers(2.0, cap=8)
    chunks = [(sym, dates[k::w * 4], extra) for k in range(w * 4)]
    t0, rows = time.time(), []
    with mp.get_context("spawn").Pool(w, initializer=_init, initargs=(sym,)) as pool:   # Linux 上 fork 会卡住
        for r in pool.imap_unordered(run_dates, chunks):
            rows += r
    # imap_unordered 的完成顺序每次不同：写盘前按 (格子, 开仓日) 排好，行号 i 与入库文件才可复现（issue #58）
    rows.sort(key=lambda x: (x["wd"], x["H"], x["delta"], x["width"], x["t0"]))
    C.PANELS.mkdir(exist_ok=True)
    panel_io.write(rows, C.PANELS / f"panel_{sym}{'_x' if extra else ''}.parquet")
    print(f"{sym}: {len(dates)} 个开仓日，{len(rows)} 笔，workers={w}，{time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    x = "--extra" in sys.argv
    for s in [a for a in sys.argv[1:] if a != "--extra"]:
        build(s, x)
