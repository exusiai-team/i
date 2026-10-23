"""盘中研究的数据层：ThetaData Value 1 分钟期权 NBBO（data/extra 的 hive option_quote_1m 分区，<SYM>_quote_1m_0930-1600_dte10_*.parquet；SPXW / RUTW 只有 1500-1600，见 START）。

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
import hive  # noqa: E402
from chain import implied_vol  # noqa: E402
from thetadl import load_cached  # noqa: E402

CACHE = HERE / "cache"
PARAMS = {"interval": "1m", "start": "0930", "end": "1600", "max_dte": 10}
START = {"SPXW": "1500", "RUTW": "1500"}   # 指数期权只下了尾盘 15:00–16:00（E20），其余分钟为 nan
CLOSE_TICKER = {"SPXW": "^GSPC", "RUTW": "^RUT"}   # 指数期权按指数收盘现金结算；行权价带与结算价都用指数收盘
MAX_CAL = {"IWM": 7, "SPY": 9, "RUTW": 7, "SPXW": 9}   # IWM 周五 → 下周二 = 4 个日历日，再留长周末余量；SPY 周四 → 下周五 = 8 个日历日


def params(sym: str) -> dict:
    return {**PARAMS, "start": START.get(sym, PARAMS["start"])}
PUT_LO, PUT_HI, CALL_BAND = 0.70, 1.35, 0.04   # PUT_HI 原为 1.04：崩盘日短腿深度价内时被滤掉，ipaths 拿前一天的报价平推（E20 发现）
N_MIN = 391               # 09:30 … 16:00
CHUNK_DAYS = int(os.environ.get("IQ_CHUNK_DAYS", 7))   # prep 每次读几个日历日：越小峰值内存越低、重扫越多（SPY 1 天 ≈ 1 GB / 9s，整月 ≈ 3.2 GB / 2s）


def hhmm(mi: int) -> str:
    return f"{9 + (30 + mi) // 60:02d}:{(30 + mi) % 60:02d}"


def mi_of(s: str) -> int:
    h, m = map(int, s.split(":"))
    return (h - 9) * 60 + m - 30


@lru_cache(maxsize=None)
def closes(sym: str) -> dict:
    d = data.yf_daily(CLOSE_TICKER.get(sym, sym))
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
    p = params(sym)
    fs = sorted(f for d in hive.dirs("option_quote_1m", sym) for f in d.glob(f"{sym}_quote_1m_{p['start']}-{p['end']}_dte10_*.parquet"))
    return sorted({f.name.split("_dte10_")[1][:6] for f in fs})


def prep(args) -> str:
    sym, ym = args
    out = CACHE / f"{sym}_{ym}.parquet"
    if out.exists():
        return f"{ym} 已有"
    t0 = time.time()
    a = date(int(ym[:4]), int(ym[4:]), 1)
    b = (a.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    # 惰性、逐日读：到期 / 行权价带过滤下推到读原始文件，原始文件按日写入，按日期过滤时 row group 统计直接跳过别的日子；
    # 整月原始报价（SPY 约 4 GB）不再整块进内存，峰值约为一天。各日结果已按 date 先后拼接，日内排序即全局有序。
    # 收盘价用 replace_strict 映射成列而不是 join，过滤只依赖左表列，才能整体下推。
    cl = closes(sym)
    S = pl.col("date").replace_strict(list(cl), [float(v) for v in cl.values()], default=None, return_dtype=pl.Float64)
    m = (pl.col("minute").dt.hour().cast(pl.Int16) - 9) * 60 + pl.col("minute").dt.minute().cast(pl.Int16) - 30
    parts = []
    days = [a + timedelta(days=i) for i in range((b - a).days + 1)]
    for lo, hi in ((days[i], days[min(i + CHUNK_DAYS, len(days)) - 1]) for i in range(0, len(days), CHUNK_DAYS)):
        q = (load_cached("option-quote", sym, params(sym), lo, hi, lazy=True)
             .filter(((pl.col("expiration") - pl.col("date")).dt.total_days() <= MAX_CAL[sym]) & (pl.col("expiration") >= pl.col("date")))
             .filter(pl.when(pl.col("right") == "P")
                     .then((pl.col("strike") >= PUT_LO * S) & (pl.col("strike") <= PUT_HI * S))
                     .otherwise((pl.col("strike") / S - 1).abs() <= CALL_BAND))
             .select("date", m.alias("mi"), "expiration", pl.col("right").cast(pl.Categorical), "strike",
                     pl.col("bid").cast(pl.Float32), pl.col("ask").cast(pl.Float32))
             .sort("date", "expiration", "right", "strike", "mi")
             .collect(engine="streaming"))
        if not q.is_empty():
            parts.append(q)
    if not parts:
        return f"{ym} 无数据"
    q = pl.concat(parts)
    CACHE.mkdir(exist_ok=True)
    tmp = out.with_suffix(".tmp")
    q.write_parquet(tmp)
    tmp.rename(out)
    return f"{ym} {len(q):,} 行 {time.time() - t0:.0f}s"


def day_frame(sym: str, t: date) -> pl.DataFrame | None:
    """缓存里某一天的行（行序同文件）。缓存按 date 排好序、SPY 一个月约 100 个行组，按日期过滤时读文件只解码当天的
    几个行组：SPY 每天约 50 万行、几十 MB，常驻内存不再是整月（原 lru_cache 2 个整月，一进程约 1.9 GB）。"""
    p = CACHE / f"{sym}_{t:%Y%m}.parquet"
    if not p.exists():
        return None
    return pl.scan_parquet(p).filter(pl.col("date") == t).collect()


class Day:
    """一个交易日的分钟链：(expiration, right, strike) → 391 分钟的 bid / ask 数组（缺分钟向前填，开盘前缺 = nan）。"""

    def __init__(self, sym: str, t: date):
        self.sym, self.t = sym, t
        d = day_frame(sym, t)
        self.ok = d is not None and not d.is_empty()
        self.q: dict = {}
        self.exps, self._ks = [], {}
        if not self.ok:
            return
        # 缓存已按 (date, expiration, right, strike, mi) 排好序：一次算出合约分组，向量化写进 (合约数, 391) 的矩阵
        d = d.sort("expiration", "right", "strike", "mi")
        e = d["expiration"].to_physical().to_numpy()
        r = d["right"].cast(pl.Utf8).to_numpy()
        k = d["strike"].to_numpy()
        new = np.ones(len(d), bool)
        new[1:] = (e[1:] != e[:-1]) | (r[1:] != r[:-1]) | (k[1:] != k[:-1])
        gid = np.cumsum(new) - 1
        mi = d["mi"].to_numpy()
        ok = (mi >= 0) & (mi < N_MIN)
        bid = np.full((int(gid[-1]) + 1, N_MIN), np.nan, np.float32)
        ask = np.full_like(bid, np.nan)
        bid[gid[ok], mi[ok]] = d["bid"].to_numpy()[ok]
        ask[gid[ok], mi[ok]] = d["ask"].to_numpy()[ok]
        bad = ~(ask > 0) | ~(ask >= bid)
        bid[bad], ask[bad] = np.nan, np.nan
        bid, ask = _ffill2(bid), _ffill2(ask)
        first = np.flatnonzero(new)
        exp_d = d["expiration"].gather(first).to_list()          # 键用 datetime.date，与调用方一致
        for g, i in enumerate(first):
            key = (exp_d[g], str(r[i]), float(k[i]))
            self.q[key] = (bid[g], ask[g])
            self._ks.setdefault((key[0], key[1]), []).append(key[2])
        self.exps = sorted({x[0] for x in self.q})
        self._ks = {x: sorted(v) for x, v in self._ks.items()}

    def quote(self, E, right, K, mi):
        x = self.q.get((E, right, float(K)))
        if x is None:
            return None
        b, a = float(x[0][mi]), float(x[1][mi])
        return None if not (a > 0 and np.isfinite(b)) else (b, a)

    def strikes(self, E, right):
        return list(self._ks.get((E, right), ()))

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


def _ffill2(x: np.ndarray) -> np.ndarray:
    """_ffill 的逐行矩阵版：每行向前填，第一个有效值之前保持 nan。"""
    ok = np.isfinite(x)
    idx = np.where(ok, np.arange(x.shape[1]), 0)
    np.maximum.accumulate(idx, axis=1, out=idx)
    y = np.take_along_axis(x, idx, axis=1)
    has = ok.any(axis=1)
    lead = np.arange(x.shape[1]) < np.where(has, ok.argmax(axis=1), x.shape[1])[:, None]
    y[lead] = np.nan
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
