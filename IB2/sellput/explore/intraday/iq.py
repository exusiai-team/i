"""盘中研究的数据层：ThetaData Value 1 分钟期权 NBBO（data/extra/theta/raw/<SYM>/<SYM>_quote_1m_0930-1600_dte10_*.parquet）。

原始数据经 download/thetadl.load_cached 读（只读、不联网），压成按月的研究缓存 cache/<SYM>_<YYYYMM>.parquet（可重建、不入库）：
  只留 到期 − 日期 ≤ MAX_CAL[标的] 个日历日的合约；put 留行权价 ∈ [PUT_LO, PUT_HI] × 当天收盘价，call 留 |K / 收盘 − 1| ≤ CALL_BAND
  （平价远期只用平值附近的 call）；bid / ask 为 float32，mi = 自 09:30 起的分钟序号（0 … 390，16:00 = 390）。
  一行 = 该分钟最后一笔 NBBO（供应商每分钟都给一行，没有新报价也给）。

minute_chain(day, mi, E)：某一分钟、某一到期的链 + 平价远期 F 与 Black-76 Δ（与 opt/chain.py 同法：|C − P| 最小的 5 档取中位数，
T = 到期日 16:00 − 当前时刻（日历日 / 365），r = ^IRX）。这样 15:50 选腿只用当时看得见的报价，不用 EOD 倒填。
用法：python -B iq.py prep IWM [YYYYMM ...]   （缺省全部月份，3 进程；SPY 一个月要几 GB 内存，用 IQ_PROCS=1）
"""
from __future__ import annotations

import multiprocessing as mp
import os
import sys
import time
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
OPT = HERE.parent / "opt"
if str(OPT) not in sys.path:
    sys.path.insert(0, str(OPT))
import data  # noqa: E402  （设置 download/ 路径）
from chain import implied_vol  # noqa: E402
from thetadl import load_cached  # noqa: E402

CACHE = HERE / "cache"
PARAMS = {"interval": "1m", "start": "0930", "end": "1600", "max_dte": 10}
MAX_CAL = {"IWM": 7, "SPY": 9}   # IWM 周五 → 下周二 = 4 个日历日，再留长周末余量；SPY 周四 → 下周五 = 8 个日历日
PUT_LO, PUT_HI, CALL_BAND = 0.70, 1.04, 0.04
N_MIN = 391               # 09:30 … 16:00


def hhmm(mi: int) -> str:
    return f"{9 + (30 + mi) // 60:02d}:{(30 + mi) % 60:02d}"


def mi_of(s: str) -> int:
    h, m = map(int, s.split(":"))
    return (h - 9) * 60 + m - 30


@lru_cache(maxsize=None)
def closes(sym: str) -> dict:
    d = data.yf_daily(sym)
    return dict(zip(d["date"].to_list(), d["close"].to_list()))


@lru_cache(maxsize=None)
def rates() -> dict:
    d = data.yf_daily("^IRX")
    out, last = {}, 0.04
    for t, c in zip(d["date"].to_list(), d["close"].to_list()):
        if c is not None and c == c:
            last = c / 100
        out[t] = last
    return out


def rate(t: date) -> float:
    r = rates()
    for k in range(10):
        x = r.get(t - timedelta(days=k))
        if x is not None:
            return x
    return 0.04


def months(sym: str) -> list[str]:
    fs = sorted((data.THETA_EXTRA / sym).glob(f"{sym}_quote_1m_0930-1600_dte10_*.parquet"))
    return sorted({f.name.split("_dte10_")[1][:6] for f in fs})


def prep(args) -> str:
    sym, ym = args
    out = CACHE / f"{sym}_{ym}.parquet"
    if out.exists():
        return f"{ym} 已有"
    t0 = time.time()
    a = date(int(ym[:4]), int(ym[4:]), 1)
    b = (a.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    q = load_cached("option-quote", sym, PARAMS, a, b, cache=data.THETA_EXTRA)
    if q.is_empty():
        return f"{ym} 无数据"
    px = pl.DataFrame({"date": list(closes(sym).keys()), "S": list(closes(sym).values())}).with_columns(pl.col("S").cast(pl.Float64))
    m = (pl.col("minute").dt.hour().cast(pl.Int16) - 9) * 60 + pl.col("minute").dt.minute().cast(pl.Int16) - 30
    q = (q.lazy().join(px.lazy(), on="date", how="left")
         .filter(((pl.col("expiration") - pl.col("date")).dt.total_days() <= MAX_CAL[sym]) & (pl.col("expiration") >= pl.col("date")))
         .filter(pl.when(pl.col("right") == "P")
                 .then((pl.col("strike") >= PUT_LO * pl.col("S")) & (pl.col("strike") <= PUT_HI * pl.col("S")))
                 .otherwise((pl.col("strike") / pl.col("S") - 1).abs() <= CALL_BAND))
         .select("date", m.alias("mi"), "expiration", pl.col("right").cast(pl.Categorical), "strike",
                 pl.col("bid").cast(pl.Float32), pl.col("ask").cast(pl.Float32))
         .sort("date", "expiration", "right", "strike", "mi")
         .collect())
    CACHE.mkdir(exist_ok=True)
    tmp = out.with_suffix(".tmp")
    q.write_parquet(tmp)
    tmp.rename(out)
    return f"{ym} {len(q):,} 行 {time.time() - t0:.0f}s"


@lru_cache(maxsize=8)
def month(sym: str, ym: str) -> pl.DataFrame:
    p = CACHE / f"{sym}_{ym}.parquet"
    return pl.read_parquet(p) if p.exists() else pl.DataFrame()


class Day:
    """一个交易日的分钟链：(expiration, right, strike) → 391 分钟的 bid / ask 数组（缺分钟向前填，开盘前缺 = nan）。"""

    def __init__(self, sym: str, t: date):
        self.sym, self.t = sym, t
        m = month(sym, f"{t:%Y%m}")
        d = m.filter(pl.col("date") == t) if not m.is_empty() else m
        self.ok = not d.is_empty()
        self.q: dict = {}
        if not self.ok:
            return
        for (e, r, k), g in d.group_by(["expiration", "right", "strike"], maintain_order=True):
            bid = np.full(N_MIN, np.nan, np.float32)
            ask = np.full(N_MIN, np.nan, np.float32)
            mi = g["mi"].to_numpy()
            ok = (mi >= 0) & (mi < N_MIN)
            bid[mi[ok]] = g["bid"].to_numpy()[ok]
            ask[mi[ok]] = g["ask"].to_numpy()[ok]
            bad = ~(ask > 0) | ~(ask >= bid)
            bid[bad], ask[bad] = np.nan, np.nan
            self.q[(e, str(r), float(k))] = (_ffill(bid), _ffill(ask))
        self.exps = sorted({k[0] for k in self.q})

    def quote(self, E, right, K, mi):
        x = self.q.get((E, right, float(K)))
        if x is None:
            return None
        b, a = float(x[0][mi]), float(x[1][mi])
        return None if not (a > 0 and np.isfinite(b)) else (b, a)

    def strikes(self, E, right):
        return sorted(k for e, r, k in self.q if e == E and r == right)

    def chain(self, E, mi: int):
        """该分钟、该到期的 put 链：(strikes, bid, ask, F, Δ)。F 由平价得到（缺 call 时 nan）。"""
        T = max((datetime.combine(E, datetime.min.time()) + timedelta(hours=16)
                 - (datetime.combine(self.t, datetime.min.time()) + timedelta(hours=9, minutes=30 + mi))).total_seconds(), 60) \
            / 86400 / 365
        r = rate(self.t)
        df = np.exp(-r * T)
        ks = self.strikes(E, "P")
        pb = np.array([self.q[(E, "P", k)][0][mi] for k in ks], float)
        pa = np.array([self.q[(E, "P", k)][1][mi] for k in ks], float)
        cp = []
        for k, b, a in zip(ks, pb, pa):
            c = self.q.get((E, "C", k))
            if c is None or not (b > 0 and a > b):
                continue
            cb, ca = float(c[0][mi]), float(c[1][mi])
            if cb > 0 and ca > cb:
                cp.append((k, (cb + ca) / 2 - (b + a) / 2))
        F = np.nan
        if cp:
            cp.sort(key=lambda x: abs(x[1]))
            F = float(np.median([k + v / df for k, v in cp[:5]]))
        dl = np.full(len(ks), np.nan)
        self.iv_last = np.full(len(ks), np.nan)       # 同一次调用各行权价的隐含波动率（isig 的特征用）
        if np.isfinite(F) and ks:
            mid = (pb + pa) / 2
            good = (pb > 0) & (pa > pb)
            iv = np.full(len(ks), np.nan)
            K = np.array(ks)
            iv[good] = implied_vol(mid[good] / df, np.full(good.sum(), F), K[good], np.full(good.sum(), T),
                                   np.zeros(good.sum(), bool))
            self.iv_last = iv
            s = iv * np.sqrt(T)
            with np.errstate(divide="ignore", invalid="ignore"):
                d1 = (np.log(F / K) + 0.5 * s * s) / s
            from scipy.special import ndtr
            dl = ndtr(d1) - 1
        return np.array(ks), pb, pa, F, dl

    def fwd(self, E, mis) -> np.ndarray:
        """若干分钟的平价远期（到期日当天 ≈ 现价）。"""
        return np.array([self.chain(E, int(m))[3] for m in mis])


def _ffill(x: np.ndarray) -> np.ndarray:
    ok = np.isfinite(x)
    if ok.all() or not ok.any():
        return x
    idx = np.where(ok, np.arange(len(x)), 0)
    np.maximum.accumulate(idx, out=idx)
    y = x[idx]
    y[: np.argmax(ok)] = np.nan
    return y


def main():
    if sys.argv[1:2] != ["prep"]:
        print(__doc__)
        return
    sym = sys.argv[2]
    yms = sys.argv[3:] or months(sym)
    with mp.get_context("spawn").Pool(int(os.environ.get("IQ_PROCS", 3))) as pool:
        for r in pool.imap_unordered(prep, [(sym, ym) for ym in yms]):
            print(r, flush=True)


if __name__ == "__main__":
    main()
