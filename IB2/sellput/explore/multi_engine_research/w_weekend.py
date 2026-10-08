"""新周末标的研究（explore_registry W_IBIT / W_RUTW）：只用 ThetaData 真实 EOD 盘口。

python w_weekend.py enrich IBIT|RUTW   → out/enriched_<SYM>.parquet（opt/chain.enrich，同一套 IV/delta/远期）
python w_weekend.py t1 IBIT|RUTW       → 周末 vs 平日：多头跨式、多头 put、空头 put 价差的逐笔损益；到期日分布
结算价：IBIT 用 ThetaData 股票 EOD 收盘；RUTW 用 ^RUT 收盘（本地 yfinance）。
"""
from __future__ import annotations

import gc
import pickle
import sys
from datetime import date

import numpy as np
import polars as pl

import common as C
import run_research as R

sys.path.insert(0, str(C.IB2 / 'download'))
from paths import THETA
from thetadl import read_eod, load_cached
FEE = {"IBIT": 0.65, "RUTW": 1.20}


def settle(cx, sym):
    if sym == "RUTW":
        d = cx.off.yf_daily("^RUT")
        return dict(zip(d["date"].to_list(), d["close"].to_list()))
    d = load_cached('stock-eod', sym).unique("date").sort("date")
    return dict(zip(d["date"].to_list(), d["close"].to_list()))


def enrich(sym):
    cx = R.ctx()
    sys.path.insert(0, str(C.OPT))
    from chain import enrich as en
    fs = sorted((THETA / sym).glob(f"{sym}_eod_*dte*_*.parquet"))           # RUTW：dte50（至 2024-06）+ 加速后的 dte7
    raw = pl.concat([read_eod(f) for f in fs]).unique(["date", "expiration", "right", "strike"]).sort("date", "expiration", "right", "strike")
    e = en(raw)
    e.write_parquet(C.OUT / f"enriched_{sym}.parquet")
    exp = e.select("expiration").unique()["expiration"].to_list()
    wd = {w: sum(1 for x in exp if x.weekday() == w) for w in range(5)}
    print(sym, e.height, "rows", e["date"].min(), e["date"].max(), "expirations by weekday", wd)
    return cx


def book(cx, sym, slip):
    sys.path.insert(0, str(C.OPT))
    from bt import COLS, Book
    q = pl.read_parquet(C.OUT / f"enriched_{sym}.parquet", columns=COLS)
    return Book(q, settle(cx, sym), fee=FEE[sym], slip=slip)


def _structs(b, t, E):
    """(名称, legs, risk 口径)。"""
    from bt import Leg
    out = []
    ch_p = b.chain(t, E, "P")
    ch_c = b.chain(t, E, "C")
    if ch_p is None or ch_p.is_empty() or ch_c is None or ch_c.is_empty():
        return out
    F = float(ch_p["F"][0])
    ks = sorted(set(ch_p["strike"].to_list()) & set(ch_c["strike"].to_list()))
    if ks:
        k = min(ks, key=lambda x: abs(x - F))
        out.append(("long_straddle", [Leg(E, "C", k, 1), Leg(E, "P", k, 1)], "debit"))
    for dl in (0.20, 0.30):
        r = b.by_delta(t, E, "P", -dl)
        if r is not None:
            out.append((f"long_put_{dl}", [Leg(E, "P", r["strike"], 1)], "debit"))
    import strat
    v = strat.vertical(b, t, E, "P", 0.20, 0.04)
    if v:
        out.append(("short_spread_20_4", v, None))
    return out


def trades(cx, sym, slip):
    """周末（周五收盘 → 周一收盘）与平日对照（周二收盘 → 周三收盘）。到期 = 离开仓日最近、不早于退出日的到期；
    到期日正好是退出日就持有到期结算，否则在退出日收盘按带滑点的价格平仓。"""
    sys.path.insert(0, str(C.OPT))
    b = book(cx, sym, slip)
    out = []
    for i, t in enumerate(b.dates[:-1]):
        nxt = b.dates[i + 1]
        if t.weekday() == 4 and (nxt - t).days == 3:
            kind = "weekend"
        elif t.weekday() == 1 and (nxt - t).days == 1:
            kind = "weekday"
        else:
            continue
        day = b.by_date.get(t)
        if day is None:
            continue
        exps = sorted(e for e in day["expiration"].unique().to_list() if e >= nxt)
        if not exps:
            continue
        E = exps[0]
        for name, legs, risk in _structs(b, t, E):
            tr = b.open(t, legs, risk=risk)
            if tr is None or (risk is None and tr.cost0 >= 0):
                continue
            P = b.path(tr)
            if not P["dates"]:
                continue
            x = b.realize(tr, P, exit_on=(lambda k, P: k == 1) if E > nxt else None)
            x.info = {"sym": sym, "kind": kind, "struct": name, "E": E, "exit": nxt, "spot": b.settle.get(t)}
            out.append(x)
    del b
    gc.collect()
    return out


def t1(sym):
    cx = R.ctx()
    res = {}
    for slip in (0.5, 1.0):
        T = trades(cx, sym, slip)
        (C.OUT / f"w_{sym}_trades_{slip}.pkl").write_bytes(pickle.dumps(T))
        for kind in ("weekend", "weekday"):
            for s in ("long_straddle", "long_put_0.2", "long_put_0.3", "short_spread_20_4"):
                xs = [x for x in T if x.info["kind"] == kind and x.info["struct"] == s]
                if not xs:
                    continue
                r = np.array([x.total / x.risk for x in xs])
                held = np.mean([x.info["E"] == x.info["exit"] for x in xs])
                res[f"{slip}|{kind}|{s}"] = {"n": len(r), "mean": float(r.mean()), "median": float(np.median(r)),
                                             "t": float(r.mean() / r.std(ddof=1) * np.sqrt(len(r))) if len(r) > 2 else None,
                                             "win": float((r > 0).mean()), "worst": float(r.min()), "best": float(r.max()),
                                             "held_to_expiry_share": float(held)}
                print(slip, kind, s, {k: round(v, 4) if isinstance(v, float) else v for k, v in res[f"{slip}|{kind}|{s}"].items()})
    C.write_json(C.OUT / f"w_{sym}_t1.json", res)


def t4():
    """RUTW 对 IWM：同一日期、同一结构的逐笔每 1 美元风险损益（B4 门槛）。"""
    cx = R.ctx()
    sys.path.insert(0, str(C.OPT))
    import strat
    import strategy as S
    from bt import COLS, Book
    vix = dict(zip(*cx.off.yf_daily("^VIX").select("date", "close").to_dict(as_series=False).values()))
    v3 = dict(zip(*cx.off.yf_daily("^VIX3M").select("date", "close").to_dict(as_series=False).values()))
    fomc = cx.S.fomc_days()
    specs = {"fri_mon_20_4": (4, 1, 0.20, 0.04), "mon_wed_20_2": (0, 2, 0.20, 0.02)}
    res, pool = {}, {}
    for slip in (0.5, 1.0):
        books = {"RUTW": book(cx, "RUTW", slip)}
        q = pl.read_parquet(C.OPT / "_enriched" / "IWM_dte50.parquet", columns=COLS)
        d = cx.off.yf_daily("IWM")
        books["IWM"] = Book(q, dict(zip(d["date"].to_list(), d["close"].to_list())), fee=0.65, slip=slip)
        del q
        for name, (wd, h, dl, w) in specs.items():
            per = {}
            for sym, b in books.items():
                for t in b.dates:
                    if t.weekday() != wd or not (C.CAL_START <= t <= C.CAL_END) or vix.get(t, 99) > 30:
                        continue
                    if wd == 4 and not (v3.get(t) and vix[t] / v3[t] < 1):
                        continue
                    legs = strat.build(b, t, {"h": h, "max_gap": S.normal_gap(wd, h), "put": (dl, w)})
                    if not legs or (h >= 2 and any(t < x <= legs[0].exp for x in fomc)):
                        continue
                    tr = b.open(t, legs)
                    if tr is None or tr.cost0 >= 0:
                        continue
                    P = b.path(tr)
                    if not P["dates"]:
                        continue
                    x = b.realize(tr, P)
                    per.setdefault(t, {})[sym] = x
            both = sorted(t for t, v in per.items() if len(v) == 2)
            pool[(slip, name)] = {t: per[t] for t in both}
            for sym in ("RUTW", "IWM"):
                r = np.array([per[t][sym].total / per[t][sym].risk for t in both])
                res[f"{slip}|{name}|{sym}"] = {"n": len(r), "mean": float(r.mean()), "std": float(r.std(ddof=1)),
                                               "sharpe_per_trade": float(r.mean() / r.std(ddof=1)), "worst": float(r.min()),
                                               "win": float((r > 0).mean()),
                                               "credit_per_risk": float(np.mean([-per[t][sym].cost0 / per[t][sym].risk for t in both]))}
                print(slip, name, sym, {k: round(v, 4) if isinstance(v, float) else v for k, v in res[f"{slip}|{name}|{sym}"].items()})
            dr = np.array([per[t]["RUTW"].total / per[t]["RUTW"].risk - per[t]["IWM"].total / per[t]["IWM"].risk for t in both])
            res[f"{slip}|{name}|diff"] = {"mean": float(dr.mean()), "t": float(dr.mean() / dr.std(ddof=1) * np.sqrt(len(dr)))}
            print(slip, name, "RUTW-IWM per-trade diff", round(dr.mean() * 100, 3), "% t", round(res[f"{slip}|{name}|diff"]["t"], 2))
        del books
        gc.collect()
    (C.OUT / "w_RUTW_t4_pool.pkl").write_bytes(pickle.dumps(pool))
    C.write_json(C.OUT / "w_RUTW_t4.json", res)
    gate = all(res[f"{s}|{n}|RUTW"]["mean"] > res[f"{s}|{n}|IWM"]["mean"] and
               res[f"{s}|{n}|RUTW"]["sharpe_per_trade"] > res[f"{s}|{n}|IWM"]["sharpe_per_trade"] for s in (0.5, 1.0) for n in specs)
    print("T5 gate (RUTW beats IWM on mean and Sharpe, both slips, both windows):", gate)


if __name__ == "__main__":
    {"enrich": enrich, "t1": t1, "t4": lambda _: t4()}[sys.argv[1]](sys.argv[2] if len(sys.argv) > 2 else None)
