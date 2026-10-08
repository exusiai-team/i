"""账户级回测：多条收益流 × 风险预算，按当前权益复利定仓位，闲置资金按 T-bill 计息。全部成交来自真实 EOD 盘口。

每条流每个交易日开 1 笔；该笔最大亏损 = risk_frac × w × 当前权益；所有在场最大亏损之和 ≤ max_util × 权益
（超出的新单缩量或不开）。所以 max_util 就是“所有价差同时亏满”时的最坏损失上限，与样本无关。
用法：python final.py
"""
from __future__ import annotations

import gc
import hashlib
import json
import pickle
from pathlib import Path

import numpy as np
import polars as pl

from books import book, cash_rate
from bt import portfolio, stats
from strat import IS_END, OOS_START, build

OUT = Path(__file__).resolve().parent / "out"


def _key(cfg) -> str:
    return hashlib.md5(json.dumps(cfg, sort_keys=True, default=str).encode()).hexdigest()[:10]


def gen_trades(cfg: dict, slip: float = 0.5) -> list:
    """cfg: sym, max_dte, spec(build 用), rule(realize 用), vix(bool)。结果按 cfg 缓存。"""
    p = OUT / "trades" / f"{cfg['sym']}_{_key({**cfg, 'slip': slip})}.pkl"
    if p.exists():
        return pickle.loads(p.read_bytes())
    if cfg["sym"] == "VIX":
        from s04_vix import vix_book
        b = vix_book(slip)
    else:
        b = book(cfg["sym"], cfg["max_dte"], slip=slip)
    trades = []
    for t in b.dates:
        legs = build(b, t, cfg["spec"])
        tr = b.open(t, legs) if legs else None
        if tr is None or tr.cost0 >= 0:
            continue
        P = b.path(tr)
        if not P["dates"]:
            continue
        x = b.realize(tr, P, **cfg["rule"])
        x.info = {}                       # 丢掉开仓盘口行，省内存
        trades.append(x)
    del b
    gc.collect()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(pickle.dumps(trades))
    return trades


_SIG = None
ENTRY = {   # 入场过滤：只依赖 t 日收盘可得的 SPX/VIX 状态
    "all": lambda s: True,
    "down": lambda s: (s["ret1"] or 0) < 0,
    "down_ma200": lambda s: (s["ret1"] or 0) < 0 and (s["ma200"] or 0) > 0,
    "ma200": lambda s: (s["ma200"] or 0) > 0,
    "fri": lambda s: s["date"].weekday() == 4,
    "fri_vix30": lambda s: s["date"].weekday() == 4 and (s["vix"] or 99) <= 30,
    "mon": lambda s: s["date"].weekday() == 0,
    "mon_vix30": lambda s: s["date"].weekday() == 0 and (s["vix"] or 99) <= 30,
}
for _k in range(5):
    ENTRY[f"wd{_k}"] = (lambda k: lambda s: s["date"].weekday() == k)(_k)
    ENTRY[f"wd{_k}_vix30"] = (lambda k: lambda s: s["date"].weekday() == k and (s["vix"] or 99) <= 30)(_k)
    # 再加期限结构门槛：VIX / VIX3M < 1（strategy.TS_MAX；拿不到 VIX3M 时不开）
    ENTRY[f"wd{_k}_vix30_ts1"] = (lambda k: lambda s: s["date"].weekday() == k and (s["vix"] or 99) <= 30
                                  and s["ts"] is not None and s["ts"] < 1.0)(_k)


def _sig():
    global _SIG
    if _SIG is None:
        from signals import spx_signals
        _SIG = {r["date"]: r for r in spx_signals().iter_rows(named=True)}
    return _SIG


def run(streams: dict, risk_frac: float, max_util: float, interest: bool = True, slip: float = 0.5):
    """streams[name] = {"cfg": ..., "w": 风险预算倍数, "entry": ENTRY 键（默认 all）}。
    过滤后入场变少的流按 (全部入场数 / 过滤后入场数) 放大每笔，使平均在场风险与不过滤时可比。"""
    trades, cal = [], set()
    for name, s in streams.items():
        allts = gen_trades(s["cfg"], slip)
        f = ENTRY[s.get("entry", "all")]
        ts = [x for x in allts if x.t0 in _sig() and f(_sig()[x.t0])]
        k = s.get("scale", len(allts) / max(len(ts), 1))
        for x in ts:
            x.info = {"w": s["w"] * k, "stream": name}
            cal.update(x.dates)
        trades += ts
    cal = sorted(cal)
    eq, done = portfolio(trades, cal, risk_frac, max_util=max_util, cash_rate=cash_rate() if interest else None)
    return eq, done


def summary(eq: pl.DataFrame) -> dict:
    out = {}
    for tag, a, z in (("is", None, IS_END), ("oos", OOS_START, None), ("all", None, None)):
        out.update({f"{tag}_{k}": v for k, v in stats(eq, a, z).items() if k in ("cagr", "maxdd", "sharpe", "calmar", "worst_m", "pos_m")})
    out["avg_util"] = float(eq["util"].mean())
    out["max_util_seen"] = float(eq["util"].max())
    return out


def monthly(eq: pl.DataFrame) -> pl.DataFrame:
    m = eq.with_columns(pl.col("date").dt.year().alias("y"), pl.col("date").dt.month().alias("mo")).group_by("y", "mo", maintain_order=True).agg(pl.col("equity").last())
    v = np.concatenate([[eq["equity"][0]], m["equity"].to_numpy()])
    return m.with_columns(pl.Series("ret", v[1:] / v[:-1] - 1)).pivot(on="mo", index="y", values="ret").sort("y")


SPX30 = {"sym": "SPXW", "max_dte": 60, "spec": {"dte": 30, "lo": 27, "hi": 33, "put": (0.10, 0.04)}, "rule": {"tp": 0.5}}
SPX45 = {"sym": "SPXW", "max_dte": 60, "spec": {"dte": 45, "lo": 40, "hi": 50, "put": (0.05, 0.04)}, "rule": {"tp": 0.5, "exit_dte": 7}}
VIX60 = {"sym": "VIX", "spec": {"dte": 60, "lo": 53, "hi": 75, "call": (0.4, 0.5)}, "rule": {"tp": 0.75, "exit_dte": 2}}

if __name__ == "__main__":
    rows = []
    for label, streams in {
        "SPX30": {"spx30": {"cfg": SPX30, "w": 1.0}},
        "SPX30+45": {"spx30": {"cfg": SPX30, "w": 0.5}, "spx45": {"cfg": SPX45, "w": 0.5}},
        "SPX30+VIX60": {"spx30": {"cfg": SPX30, "w": 0.7}, "vix60": {"cfg": VIX60, "w": 0.3}},
    }.items():
        for rf in (0.005, 0.01, 0.02):
            eq, done = run(streams, rf, max_util=0.6)
            rows.append({"mix": label, "risk_frac": rf, **summary(eq)})
            print(label, rf, {k: round(v, 3) for k, v in rows[-1].items() if isinstance(v, float)}, flush=True)
    d = pl.DataFrame(rows)
    d.write_parquet(OUT / "final_grid.parquet")
    with pl.Config(tbl_rows=30, tbl_width_chars=250, float_precision=3):
        print(d.select("mix", "risk_frac", "avg_util", "is_cagr", "is_maxdd", "oos_cagr", "oos_maxdd", "all_cagr", "all_maxdd", "all_sharpe", "all_calmar", "all_pos_m"))
