"""多收益源研究（计划 .agents/notes/implemented/testing/2026-09-30-multi-engine-round1-harness-and-results.md）的公共层。

只读 IB2/data/yf/*.parquet（pyarrow/polars 直接读，不调用 data.yf_daily，不联网）；产物只写本目录 out/。
年化口径与 explore/opt/bt.stats 相同：CAGR 用首末日期差 / 365.25 年；Sharpe 用 252 交易日、rf = 0。
"""
from __future__ import annotations

import hashlib
import json
import socket
from datetime import date
from functools import lru_cache
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
IB2 = HERE.parents[2]                       # multi_engine_research → explore → sellput → IB2
YF = IB2 / "data" / "yf"
OPT = HERE.parent / "opt"
OUT = HERE / "out"
REGISTRY = HERE / "registry.json"

CAL_START = date(2023, 6, 1)                # B4/B4X 比较区间（计划 §2.2）
CAL_END = date(2026, 9, 23)


def block_network() -> None:
    def blocked(*a, **k):
        raise RuntimeError("offline guard: network access is forbidden in this research")
    socket.socket.connect = blocked
    socket.socket.connect_ex = blocked
    socket.create_connection = blocked


def sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def registry() -> dict:
    return json.loads(REGISTRY.read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def daily(ticker: str) -> pl.DataFrame:
    """date, open, high, low, close(拆股调整、未除息), adj(除息复权), volume。文件缺失直接失败。"""
    p = YF / f"{ticker.replace('^', '_')}.parquet"
    if not p.exists():
        raise FileNotFoundError(f"缺本地日线 {p}：离线研究不下载")
    return pl.read_parquet(p).sort("date")


def dividends(ticker: str, tol: float = 2e-5) -> dict:
    """由 adj/close 比值反推除息：yfinance 的 Adj_s = Close_s × Π_{除息日 e > s}(1 − D_e / Close_{e−1})，
    所以除息日 t 满足 r_{t−1} / r_t = 1 − D_t / Close_{t−1}（r = adj/close）→ D_t = Close_{t−1} × (1 − r_{t−1}/r_t)。
    返回 {除息日: 每股现金（与 close 同一拆股口径）}。adj 有 ~1e-6 的舍入噪声（data_audit 见到的 m>1 上跳都在 2e-6 以内），
    所以 1−m ≤ tol=2e-5（每股 < 0.002%）不记为分红。"""
    d = daily(ticker)
    r = (d["adj"] / d["close"]).to_numpy()
    c = d["close"].to_numpy()
    dates = d["date"].to_list()
    m = r[:-1] / r[1:]
    out = {}
    for i in np.where(1 - m > tol)[0]:
        out[dates[i + 1]] = float(c[i] * (1 - m[i]))
    return out


def trading_days(ticker: str = "IWM", start: date | None = None, end: date | None = None) -> list[date]:
    ds = daily(ticker)["date"].to_list()
    return [d for d in ds if (start is None or d >= start) and (end is None or d <= end)]


def stats(dates, equity) -> dict:
    """bt.stats 同口径（CAGR 首末日期差 / 365.25；Sharpe 252；无持仓日记 0 收益）+ 最差 1/5 日、ES97.5%。"""
    v = np.asarray(equity, dtype=float)
    if len(v) < 2:
        return {}
    r = v[1:] / v[:-1] - 1
    yrs = (dates[-1] - dates[0]).days / 365.25
    dd = v / np.maximum.accumulate(v) - 1
    cagr = (v[-1] / v[0]) ** (1 / yrs) - 1 if yrs > 0 and v[-1] > 0 else float("nan")
    mdd = float(dd.min())
    months = {}
    for d, x in zip(dates, v):
        months[(d.year, d.month)] = x
    mv = np.concatenate([[v[0]], np.array(list(months.values()))])
    mr = mv[1:] / mv[:-1] - 1
    r5 = v[5:] / v[:-5] - 1 if len(v) > 5 else np.array([np.nan])
    q = np.quantile(r, 0.025) if len(r) > 40 else np.nan
    es = float(r[r <= q].mean()) if len(r) > 40 else float("nan")
    sd = r.std()
    return {"start": str(dates[0]), "end": str(dates[-1]), "days": len(v), "cagr": float(cagr),
            "vol": float(sd * np.sqrt(252)), "sharpe": float(r.mean() / sd * np.sqrt(252)) if sd > 0 else float("nan"),
            "maxdd": mdd, "calmar": float(cagr / -mdd) if mdd < 0 else float("inf"),
            "worst_d": float(r.min()), "worst_5d": float(np.nanmin(r5)), "worst_m": float(mr.min()),
            "es975_d": es}


def sharpe(r) -> float:
    r = np.asarray(r, dtype=float)
    sd = r.std()
    return float(r.mean() / sd * np.sqrt(252)) if sd > 0 else float("nan")


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
