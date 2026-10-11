"""#41 第26轮：VS15 逐笔亏损解剖。读 `python -m scripts run VS15` 的成交明细，给每笔补上开仓时刻可见的特征：
短腿离远期的距离（% 与隐含 σ 单位）、该到期平值隐含波动、持有期隐含方差 / 已实现方差（VRP 比）、权利金 / 宽度、
前一日 VIX、VIX/VIX3M、IWM / SPY 20 日已实现波动、到期日标的收盘相对短腿。只读，不改策略。

用法（IB2/ 下）：python -B sellput/explore/r26/anatomy.py [变体名，默认 VS15]  → sellput/explore/r26/out/anatomy_<变体>.parquet
"""
from __future__ import annotations

import math
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
from scripts import spec  # noqa: E402
from scripts.__main__ import CACHE, load_market  # noqa: E402
from scripts.engine.market import day_number  # noqa: E402
from scripts.plugin import registry  # noqa: E402
from scripts.plugin.greeks import forward_from_cols, implied_vol  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"


def parse_legs(s: str):
    """'-1IWM260901P293;+1IWM260901P287' → (标的, 到期, 短腿, 长腿)。"""
    legs = []
    for x in s.split(";"):
        r = int(x[:2])
        body = x[2:]
        i = next(k for k, c in enumerate(body) if c.isdigit())
        u, ymd, K = body[:i], body[i:i + 6], float(body[i + 7:])
        legs.append((r, u, date(2000 + int(ymd[:2]), int(ymd[2:4]), int(ymd[4:])), K))
    short = next(l for l in legs if l[0] < 0)
    long_ = next(l for l in legs if l[0] > 0)
    return short[1], short[2], short[3], long_[3]


def rv(m, u, upto: date, n=20) -> float | None:
    c = m.history(u, upto)["close"].to_numpy()[-(n + 1):]
    if len(c) < n + 1:
        return None
    return float(np.std(np.diff(np.log(c)), ddof=1) * math.sqrt(252))


def atm_iv(m, u, day, minute, E, rate):
    arr = m.chain_arrays(u, day, minute)
    if arr is None:
        return None, None
    exp, K, call, b, a = arr
    msk = exp == day_number(E)
    if not msk.any():
        return None, None
    K, call, b, a = K[msk], call[msk], b[msk], a[msk]
    now = datetime.combine(day, minute or spec.MARKET_CLOSE)
    T = max((datetime.combine(E, spec.MARKET_CLOSE) - now).total_seconds(), 60) / 86400 / 365
    df = math.exp(-rate * T)
    F = forward_from_cols(K, call, b, a, df)
    if not np.isfinite(F):
        return None, T
    put = ~call & (b > 0) & (a > b)
    if not put.any():
        return (F, None), T
    Kp, mid = K[put], (b[put] + a[put]) / 2
    j = int(np.argmin(np.abs(Kp - F)))
    iv = float(implied_vol(np.array([mid[j] / df]), F, np.array([Kp[j]]), T, False)[0])
    return (F, iv), T


def main(name="VS15"):
    st = registry.get(name)
    res = CACHE / f"{name}_FULL_25000"
    t = pl.read_parquet(res / "trades.parquet")
    m = load_market([st])
    rows = []
    for r in t.iter_rows(named=True):
        u, E, Ks, Kl = parse_legs(r["legs"])
        day, minute = r["opened"].date(), r["opened"].time()
        minute = None if minute >= spec.MARKET_CLOSE else minute
        cal = m.days(None, day)
        prev = cal[-2] if len(cal) > 1 else None
        irx = m.close("^IRX", prev) or 4.0
        got, T = atm_iv(m, u, day, minute, E, irx / 100)
        F, iv = (got if got else (None, None))
        h = len(m.days(day, E)) - 1                                       # 持有交易日数
        rvu = rv(m, "IWM" if u in ("IWM", "RUTW") else "SPY", prev) if prev else None
        vix, v3 = (m.close("^VIX", prev), m.close("^VIX3M", prev)) if prev else (None, None)
        sx = "SPY" if u == "SPY" else "IWM"
        try:
            px_E = m.close(sx if u != "RUTW" else "^RUT", E)
        except Exception:
            px_E = None
        width = Ks - Kl
        credit = -r["open_net"] if r["open_net"] is not None else None
        rows.append(dict(
            id=r["id"], tag=r["tag"], opened=r["opened"], E=E, h=h, qty=r["qty"], pnl=r["pnl"], risk=r["risk"],
            ret_risk=r["pnl"] / (r["risk"] * r["qty"]) if r["risk"] else None, exit=r["exit"],
            credit=credit, width=width, cw=credit / width if credit else None,
            F=F, dist=(F - Ks) / F if F else None, iv=iv,
            dist_sig=(math.log(F / Ks) / (iv * math.sqrt(T))) if (F and iv and T) else None,
            vrp=((iv ** 2) * T) / ((rvu ** 2) * max(h, 1) / 252) if (iv and rvu and T) else None,
            rv20=rvu, vix=vix, ts=(vix / v3) if (vix and v3) else None,
            end_vs_short=(px_E / Ks - 1) if (px_E and u != "RUTW") else None,
            year=day.year))
    df = pl.DataFrame(rows)
    OUT.mkdir(exist_ok=True)
    df.write_parquet(OUT / f"anatomy_{name}.parquet")
    print(df.height, "rows →", OUT / f"anatomy_{name}.parquet")


if __name__ == "__main__":
    main(*sys.argv[1:])
