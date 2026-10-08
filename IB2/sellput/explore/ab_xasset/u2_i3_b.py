"""U 口径重测 试错表第 4、7、8 行：跨标的同到期保护 N1、同罗素 RUTW 保护 N6、反向罗素配对 N7、卖一买二 N2、加上行 call N3、
信用 / 金融板块信号 N4。

交易来源都是 U 的交易（lib._trades 的 IWM 流，经 U 的到期规则），保护腿 / 改结构腿的构造照搬 multi_engine_research 的 n1_screen、n6_same_index、
n7_reverse_pair、n2_screen、n3_screen（真实 EOD 盘口，缺报价的处理同原脚本）。账户用 u2_i3_eng.account（U 日历、RUTW 0.1 张取整的补位、IBKR 到期成本）。
对照：同档位基线（B4 / B4X / B4G / B4XG，6 个条件）。

阶段（python u2_i3_b.py <stage>）
  pools   构造保护腿 / 改结构 / 配对包，存 out/u2_i3_b_pools_<slip>.pkl（N1 直接读 multi_engine_research 的 n1_trades_*.pkl）
  run     账户层：N1（SPY / QQQ × 0.20 / 0.30Δ × h 0.25 / 0.5 / 1）、N6（h 0.5 / 1）、N2（3 个结构）、N3（3 个 call delta）→ out/u2_i3_b.csv
  n7      N7 反向配对（独立账户，一次最多一个包；只用 iwm_fri1_w4 / iwm_mon2 两个流）→ out/u2_i3_b_n7.csv
  n1scr   N1 逐周末筛选（U 到期成本后）→ stdout / out/u2_i3_b_n1scr.csv
  n4      N4：在 multi_engine_research 里重算全部交易日的模型概率（子进程，只读），统计有没有哪天达到 2 × 训练事件率 → out/u2_i3_b_n4.csv
  n23scr  N2 / N3 逐笔配对筛选（U 来源，旧规则：覆盖率 ≥ 95%、均值、均值 / 标准差、最差三笔均值都不输）→ out/u2_i3_b_n23scr.csv
"""
from __future__ import annotations

import copy
import math
import pickle
import subprocess
import sys
from dataclasses import dataclass, replace
from multiprocessing import Pool

import numpy as np
import polars as pl

import common as C
import expiry_rule as ER
import u2_i3_eng as E

sys.path.insert(0, str(C.OPT))
from bt import COLS, Book, Leg  # noqa: E402

MEDIR = C.OUT.parent.parent / "multi_engine_research"
TIERS = ("B4", "B4X", "B4G", "B4XG")
FEE = 0.65
RUT_FEE = 1.2
STREAMS6 = ["iwm_fri1", "iwm_fri1_w4", "iwm_mon1", "iwm_mon1_w4", "iwm_mon2", "iwm_fri2"]
CANDS_N2 = {"R30_10": (0.30, 0.10), "R40_15": (0.40, 0.15), "R50_20": (0.50, 0.20)}
CALL_DELTAS = (0.10, 0.20, 0.30)


def union_trades(slip):
    """四个档位的 U 交易并集（按 (t0, 流, 短腿行权价) 去重），只取 IWM 流的持有到期单。"""
    seen, out = set(), []
    for t in TIERS:
        trs, sym, _, _ = E.u_trades(t, slip)
        for x in trs:
            if sym[x.info["stream"]] != "IWM" or x.exit != "expiry" or x.info["stream"] not in STREAMS6:
                continue
            k = (x.t0, x.info["stream"], x.legs[0].exp, x.legs[0].strike)
            if k not in seen:
                seen.add(k)
                out.append(x)
    return out


def iwm_settle():
    d = C.yf_daily("IWM")
    return dict(zip(d["date"].to_list(), d["close"].to_list()))


# ------------------------------------------------------------------ N2 / N3（照 n2_screen / n3_screen）
def payoff(legs, spot):
    return 100.0 * sum(l.qty * (max(l.strike - spot, 0.0) if l.right == "P" else max(spot - l.strike, 0.0)) for l in legs)


def exact_risk(legs, cost, fee=FEE):
    assert sum(l.qty for l in legs if l.right == "C") >= 0
    knots = sorted({0.0, *(l.strike for l in legs)})
    pts = knots + [max(0.0, np.nextafter(k, -np.inf)) for k in knots if k > 0] + [np.nextafter(k, np.inf) for k in knots] + [knots[-1] * 2]
    ef = fee * sum(abs(l.qty) for l in legs)
    return max(cost + ef + fee * sum(abs(l.qty) for l in legs if (l.strike > s if l.right == "P" else s > l.strike)) - payoff(legs, s) for s in pts)


def valid_q(q):
    return q is not None and all(np.isfinite(q[k]) for k in ("bid", "ask", "mid")) and q["bid"] >= 0 and q["ask"] >= q["bid"]


def n2_candidate(book, source, deltas):
    day, exp = source.t0, source.legs[0].exp
    chain = book.chain(day, exp, "P").filter(pl.col("delta").is_finite() & pl.col("F").is_finite() & (pl.col("ask") >= pl.col("bid")))
    if chain.is_empty():
        return None
    rows = chain.to_dicts()
    high, low = [min(rows, key=lambda r: (abs(r["delta"] + d), r["strike"])) for d in deltas]
    if high["strike"] <= low["strike"]:
        return None
    legs = [Leg(exp, "P", high["strike"], -1), Leg(exp, "P", low["strike"], 2)]
    tr = book.open(day, legs)
    if tr is None or exp not in book.settle:
        return None
    required = [d for d in source.dates if day <= d < exp]
    for leg in legs:
        series = book.series(leg)
        for d in required:
            if not valid_q(series.get(d)):
                return None
    tr = book.realize(tr, book.path(tr))
    if tr.exit != "expiry" or tr.dates != source.dates:
        return None
    spot = book.settle[exp]
    tr.pnl[-1] += FEE * sum(abs(l.qty) for l in legs if l.strike > spot)         # 去掉原脚本的价内到期费，改按 U 的到期成本处理
    tr.risk = exact_risk(legs, tr.cost0)
    tr.info = dict(source.info)
    return tr


def n3_call(book, source, delta):
    d, e = source.t0, source.legs[0].exp
    chain = book.chain(d, e, "C").filter(pl.col("delta").is_finite() & (pl.col("ask") >= pl.col("bid")))
    if chain.is_empty():
        return None
    pick = min(chain.to_dicts(), key=lambda r: (abs(r["delta"] - delta), r["strike"]))
    leg = Leg(e, "C", pick["strike"], 1)
    tr = book.open(d, [leg])
    if tr is None:
        return None
    series = book.series(leg)
    for t in source.dates[:-1]:
        if not valid_q(series.get(t)):
            return None
    tr = book.realize(tr, book.path(tr))
    if tr.exit != "expiry" or tr.dates != source.dates:
        return None
    spot = book.settle[e]
    tr.pnl[-1] += FEE * (spot > leg.strike)
    return tr


def build_pools(slip):
    q = (pl.scan_parquet(C.OPT / "_enriched" / "IWM_dte50.parquet")
         .filter(pl.col("right").is_in(["P", "C"]) & (pl.col("date") >= C.data.date(2023, 6, 1) if hasattr(C.data, "date") else True)
                 & ((pl.col("expiration") - pl.col("date")).dt.total_days() <= 5)).select(COLS).collect())
    book = Book(q, iwm_settle(), fee=FEE, slip=slip)
    srcs = union_trades(slip)
    n2, n3 = {}, {}
    for s in srcs:
        k = (s.t0, s.legs[0].exp)
        for nm, dl in CANDS_N2.items():
            if (k, nm) not in n2:
                n2[(k, nm)] = n2_candidate(book, s, dl)
        for d in CALL_DELTAS:
            if (k, d) not in n3:
                n3[(k, d)] = n3_call(book, s, d)
    return n2, n3


# ------------------------------------------------------------------ N6（照 n6_same_index）
def make_hedge(book, source, iwm_f):
    t, e = source.t0, source.legs[0].exp
    chain = book.chain(t, e, "P")
    if chain is None:
        return None
    chain = chain.filter(pl.col("F").is_finite() & (pl.col("ask") >= pl.col("bid")))
    if chain.is_empty() or not np.isfinite(iwm_f) or iwm_f <= 0:
        return None
    rut_f = float(chain["F"].median())
    target = source.legs[0].strike * rut_f / iwm_f
    pick = min(chain.to_dicts(), key=lambda r: (abs(r["strike"] - target), r["strike"]))
    leg = Leg(e, "P", pick["strike"], 1)
    tr = book.open(t, [leg], risk="debit")
    if tr is None:
        return None
    series = book.series(leg)
    dates, inc, stale = [], [], []
    last = float(pick["mid"]) * 100
    prev = 0.0
    for d in source.dates:
        if d >= e:
            break
        q = series.get(d)
        if valid_q(q):
            last = float(q["mid"]) * 100
            mark = last
        else:
            stale.append(d)
            mark = last
        inc.append(mark - tr.cost0 - RUT_FEE if d == t else mark - prev)
        dates.append(d)
        prev = mark
    spot = book.settle[e]
    inc.append(100 * max(leg.strike - spot, 0) - RUT_FEE * (leg.strike > spot) - prev)
    dates.append(e)
    tr.dates, tr.pnl, tr.exit = dates, np.asarray(inc), "expiry"
    tr.risk = tr.cost0 + 2 * RUT_FEE
    tr.info = dict(stream=source.info["stream"], sym="RUTW", iwm_forward=iwm_f, rut_forward=rut_f, stale=stale)
    return tr


def rut_book(slip):
    q = (pl.scan_parquet(MEDIR / "out" / "enriched_RUTW.parquet").filter((pl.col("right") == "P")
         & ((pl.col("expiration") - pl.col("date")).dt.total_days() <= 5)).select(COLS).collect())
    d = C.yf_daily("^RUT")
    return Book(q, dict(zip(d["date"].to_list(), d["close"].to_list())), fee=RUT_FEE, slip=slip)


def build_n6(slip):
    rb = rut_book(slip)
    f = (pl.scan_parquet(C.OPT / "_enriched" / "IWM_dte50.parquet").filter((pl.col("right") == "P")
         & ((pl.col("expiration") - pl.col("date")).dt.total_days() <= 5)).group_by("date", "expiration").agg(pl.col("F").median()).collect())
    fs = {(d, e): v for d, e, v in f.iter_rows()}
    pool = {}
    for s in union_trades(slip):
        k = (s.t0, s.legs[0].exp, s.legs[0].strike)
        if k not in pool:
            pool[k] = make_hedge(rb, s, fs.get(k[:2], np.nan))
    return pool


# ------------------------------------------------------------------ N7（照 n7_reverse_pair）
def entries(book, day, exp):
    data = book.by_date.get(day)
    if data is None:
        return []
    return [r for r in data.filter((pl.col("expiration") == exp) & (pl.col("right") == "P")).to_dicts()
            if all(np.isfinite(r[k]) for k in ("bid", "ask", "mid")) and 0 <= r["bid"] <= r["mid"] <= r["ask"] and r["ask"] > 0]


def held_path(book, tr, cal, gap):
    exp = tr.legs[0].exp
    dates = [d for d in cal if tr.t0 <= d <= exp]
    series = [book.series(l) for l in tr.legs]
    last = list(tr.info["legs0"])
    fee = book.fee * sum(abs(l.qty) for l in tr.legs)
    prev = tr.cost0 + fee
    changes = []
    for d in dates:
        if d == exp:
            s = book.settle[d]
            mark = payoff(tr.legs, s) - book.fee * sum(abs(l.qty) for l in tr.legs if l.strike > s)
        else:
            missing = False
            for j, ss in enumerate(series):
                row = ss.get(d)
                if row is not None and all(np.isfinite(row[k]) for k in ("bid", "ask", "mid")) and 0 <= row["bid"] <= row["mid"] <= row["ask"] and row["ask"] > 0:
                    last[j] = row
                else:
                    missing = True
            mark = 100 * sum(l.qty * q["mid"] for l, q in zip(tr.legs, last))
            if missing and gap == "worst":
                mark = 0.0 if all(l.qty > 0 for l in tr.legs) else -100 * (max(l.strike for l in tr.legs) - min(l.strike for l in tr.legs))
        changes.append(mark - prev)
        prev = mark
    return dates, np.asarray(changes), fee


@dataclass
class Bundle:
    t0: object
    dates: list
    pnl: np.ndarray
    cost: float
    fee: float
    risk: float
    info: dict


def n7_build(iwm, rut, source, cal, gap):
    exp = source.legs[0].exp
    short = next(l for l in source.legs if l.qty < 0)
    wing = next(l for l in source.legs if l.qty > 0)
    iq = next((r for r in entries(iwm, source.t0, exp) if r["strike"] == short.strike), None)
    rr = entries(rut, source.t0, exp)
    sellers = [r for r in rr if r["bid"] > 0 and np.isfinite(r["F"]) and r["F"] > 0]
    if iq is None or not sellers or not np.isfinite(iq["F"]) or iq["F"] <= 0:
        return None
    rf = float(np.median([r["F"] for r in sellers]))
    ratio = rf / iq["F"]
    n = math.floor(ratio + 0.5)
    if n < 1:
        return None
    rs = min(sellers, key=lambda r: (abs(r["strike"] - short.strike * ratio), r["strike"]))
    buyers = [r for r in rr if r["strike"] <= wing.strike * ratio + 1e-9 and r["strike"] < rs["strike"]]
    if not buyers:
        return None
    rl = max(buyers, key=lambda r: r["strike"])
    a = rut.open(source.t0, [Leg(exp, "P", rs["strike"], -1), Leg(exp, "P", rl["strike"], 1)])
    b = iwm.open(source.t0, [Leg(exp, "P", short.strike, n)], risk="debit")
    if a is None or b is None or a.cost0 >= 0:
        return None
    ad, ap, af = held_path(rut, a, cal, gap)
    bd, bp, bf = held_path(iwm, b, cal, gap)
    if ad != bd:
        return None
    risk = exact_risk(a.legs, a.cost0, rut.fee) + b.cost0 + 2 * n * iwm.fee
    return Bundle(source.t0, ad, ap + bp, a.cost0 + b.cost0, af + bf, risk, dict(stream=source.info["stream"], n=n))


def n7_account(cal, bundles, capital):
    by = {}
    for b in bundles:
        by.setdefault(b.t0, []).append(b)
    cash = equity = float(capital)
    active = None
    rows = []
    for d in cal:
        daypnl = 0.0
        if active is not None:
            b, n, k, cum = active
            daypnl += n * b.pnl[k]
            cum += b.pnl[k]
            k += 1
            if k == len(b.dates):
                cash += n * (b.cost + b.fee + cum)
                active = None
            else:
                active = (b, n, k, cum)
        for b in by.get(d, []):
            if active is not None:
                continue
            budget = min(equity, cash)
            n = max(0, math.floor(budget / b.risk))
            if not n:
                continue
            cash -= n * (b.cost + b.fee)
            daypnl += n * b.pnl[0]
            active = (b, n, 1, b.pnl[0])
        equity += daypnl
        rows.append((d, equity))
    return pl.DataFrame(rows, orient="row", schema=[("date", pl.Date), ("equity", pl.Float64)]).with_columns(pl.col("equity") / capital)


# ------------------------------------------------------------------ 阶段
def stage_pools():
    for slip in (0.5, 1.0):
        n2, n3 = build_pools(slip)
        n6 = build_n6(slip)
        print(slip, "N2", sum(v is not None for v in n2.values()), "/", len(n2), "N3", sum(v is not None for v in n3.values()), "/", len(n3),
              "N6", sum(v is not None for v in n6.values()), "/", len(n6), flush=True)
        (C.OUT / f"u2_i3_b_pools_{slip}.pkl").write_bytes(pickle.dumps(dict(n2=n2, n3=n3, n6=n6)))


def load_pools(slip):
    return pickle.loads((C.OUT / f"u2_i3_b_pools_{slip}.pkl").read_bytes())


def base_strikes(x):
    return ER.X.strikes(x)


def make_n2_map(pools, slip, name):
    n2 = pools["n2"]

    def fn(trs, sym):
        out = []
        for x in trs:
            if sym[x.info["stream"]] == "IWM" and x.info["stream"] in STREAMS6 and x.exit == "expiry":
                c = n2.get(((x.t0, x.legs[0].exp), name))
                if c is not None:
                    hi, lo = c.legs[0].strike, c.legs[1].strike
                    cost = ER.min_cost("IWM", c.legs[0].exp, hi, lo, slip, 0.0025, "min")[0]
                    pnl = c.pnl.copy()
                    pnl[-1] -= cost
                    out.append(replace(c, pnl=pnl, info=dict(x.info)))
                    continue
            out.append(x)
        return out
    return fn


def make_n3_map(pools, delta):
    n3 = pools["n3"]

    def fn(trs, sym):
        out = []
        for x in trs:
            if sym[x.info["stream"]] == "IWM" and x.info["stream"] in STREAMS6 and x.exit == "expiry":
                c = n3.get(((x.t0, x.legs[0].exp), delta))
                if c is not None:
                    legs = x.legs + c.legs
                    cost0 = x.cost0 + c.cost0
                    out.append(replace(x, legs=legs, cost0=cost0, risk=exact_risk(legs, cost0), pnl=x.pnl + c.pnl))
                    continue
            out.append(x)
        return out
    return fn


def n1_attach(slip, hs, dl, h, sym):
    T = pickle.loads((MEDIR / "out" / f"n1_trades_{slip}.pkl").read_bytes())

    def attach(tr):
        if tr.info["stream"] != "iwm_fri1_w4":
            return None
        g, s = T.get((tr.t0, hs, f"long{dl}")), T.get((tr.t0, "IWM", "short"))
        if g is None or s is None:
            return None
        return g, h * s.info["spot"] / g.info["spot"]
    return attach


def n6_attach(pools, h, sym):
    pool = pools["n6"]

    def attach(tr):
        if sym[tr.info["stream"]] != "IWM" or tr.exit != "expiry":
            return None
        g = pool.get((tr.t0, tr.legs[0].exp, tr.legs[0].strike))
        if g is None:
            return None
        return g, h * g.info["iwm_forward"] / g.info["rut_forward"]
    return attach


def row(item, tier, var, slip, cap, res, **kw):
    m = {k: float(v) for k, v in E.mt(res["eq"]).items()}
    return dict(item=item, tier=tier, var=var, slip=slip, capital=cap, **m, n=len(res["done"]), nh=sum(u for _, u in res["hdone"]),
                **E.scen_cols(res), **kw)


def job(a):
    tier, slip = a
    pools = load_pools(slip)
    _, sym, _, _ = E.u_trades(tier, slip)
    out = []
    for cap in (25_000, 100_000, 1_000_000):
        out.append(row(0, tier, "base", slip, cap, E.run_tier(tier, slip, cap)))
        for hs in ("SPY", "QQQ"):
            for dl in (0.2, 0.3):
                for h in (0.25, 0.5, 1.0):
                    out.append(row(4, tier, f"N1_{hs}_{dl}_h{h}", slip, cap, E.run_tier(tier, slip, cap, attach=n1_attach(slip, hs, dl, h, sym))))
        for h in (0.5, 1.0):
            out.append(row(7, tier, f"N6_h{h}", slip, cap, E.run_tier(tier, slip, cap, attach=n6_attach(pools, h, sym))))
        for nm in CANDS_N2:
            out.append(row(8, tier, f"N2_{nm}", slip, cap, E.run_tier(tier, slip, cap, trade_map=make_n2_map(pools, slip, nm))))
        for d in CALL_DELTAS:
            out.append(row(8, tier, f"N3_c{d}", slip, cap, E.run_tier(tier, slip, cap, trade_map=make_n3_map(pools, d))))
    print("done", tier, slip, flush=True)
    return out


def stage_run():
    with Pool(3) as p:
        rows = [r for rr in p.map(job, [(t, s) for t in TIERS for s in (0.5, 1.0)], chunksize=1) for r in rr]
    pl.DataFrame(rows).write_csv(C.OUT / "u2_i3_b.csv")


def stage_n7():
    X = E.ctx()
    days = X["days"]
    iq = (pl.scan_parquet(C.OPT / "_enriched" / "IWM_dte50.parquet").filter((pl.col("right") == "P")
          & ((pl.col("expiration") - pl.col("date")).dt.total_days() <= 5)).select(COLS).collect())
    rq = (pl.scan_parquet(MEDIR / "out" / "enriched_RUTW.parquet").filter((pl.col("right") == "P")
          & ((pl.col("expiration") - pl.col("date")).dt.total_days() <= 5)).select(COLS).collect())
    d = C.yf_daily("^RUT")
    rset = dict(zip(d["date"].to_list(), d["close"].to_list()))
    rows = []
    for slip in (0.5, 1.0):
        iwm, rut = Book(iq, iwm_settle(), FEE, slip), Book(rq, rset, RUT_FEE, slip)
        srcs = [x for x in union_trades(slip) if x.info["stream"] in ("iwm_fri1_w4", "iwm_mon2")]
        for gap in ("last", "worst"):
            bundles = [b for s in srcs if (b := n7_build(iwm, rut, s, days, gap)) is not None]
            print("N7", slip, gap, "bundles", len(bundles), "of", len(srcs), flush=True)
            for cap in (25_000, 100_000, 1_000_000):
                eq = n7_account(days, bundles, cap)
                m = {k: float(v) for k, v in E.mt(eq).items()}
                rows.append(dict(var=f"N7_{gap}", slip=slip, capital=cap, n_bundles=len(bundles), n_sources=len(srcs), **m))
    pl.DataFrame(rows).write_csv(C.OUT / "u2_i3_b_n7.csv")


def stage_n1scr():
    rows = []
    for slip in (0.5, 1.0):
        T = pickle.loads((MEDIR / "out" / f"n1_trades_{slip}.pkl").read_bytes())
        days = sorted({k[0] for k in T if k[1] == "IWM"})
        for hs in ("QQQ", "SPY"):
            for dl in (0.20, 0.30):
                for h in (0.0, 0.25, 0.5, 1.0):
                    rets = []
                    for t in days:
                        s = T[(t, "IWM", "short")]
                        g = T.get((t, hs, f"long{dl}"))
                        if g is None:
                            continue
                        ks, kl = base_strikes(s)
                        cost = ER.min_cost("IWM", s.legs[0].exp, ks, kl, slip, 0.0025, "min")[0]
                        n = h * s.info["spot"] / g.info["spot"]
                        rets.append((s.total - cost + n * g.total) / (s.risk + n * g.risk))
                    r = np.array(rets)
                    srt = np.sort(r)
                    rows.append(dict(slip=slip, hedge=hs, delta=dl, h=h, n=len(r), mean=float(r.mean()), std=float(r.std()), worst=float(srt[0]),
                                     worst3=float(srt[:3].mean()), sharpe_wk=float(r.mean() / r.std())))
    df = pl.DataFrame(rows)
    df.write_csv(C.OUT / "u2_i3_b_n1scr.csv")
    pl.Config.set_tbl_rows(100)
    print(df.with_columns((pl.col(pl.Float64).exclude("sharpe_wk") * 100).round(2), pl.col("sharpe_wk").round(3)))


def stage_n4():
    code = r"""
import numpy as np, pandas as pd, polars as pl, sys
import n4_credit as N
adj, close = N.panel()
pred, models, val = N.predict_all(adj, close)
rows = []
for (name, h), (p, rate) in pred.items():
    p = p[(p.index >= pd.Timestamp('2023-06-01')) & (p.index <= pd.Timestamp('2026-09-23'))].dropna()
    rows.append(dict(model=name, horizon=h, n_days=len(p), rate=rate, threshold=2 * rate, p_max=float(p.max()), p_max_date=str(p.idxmax().date()),
                     n_flag=int((p >= 2 * rate).sum()), p_q99=float(p.quantile(0.99)),
                     flag_dates=";".join(str(t.date()) for t in p.index[p >= 2 * rate])))
pl.DataFrame(rows).write_csv(sys.argv[1])
print(pl.DataFrame(rows).drop("flag_dates"))
"""
    out = C.OUT / "u2_i3_b_n4.csv"
    r = subprocess.run([sys.executable, "-B", "-c", code, str(out)], cwd=MEDIR, capture_output=True, text=True, env={**__import__("os").environ, "PYTHONUTF8": "1"})
    print(r.stdout, r.stderr[-2000:])
    # 原 N4 的账户规则 = 达到 2 × 训练事件率的那天不开新单。标记日上 U 各档有没有新单：没有 = 规则零动作，6 个条件与基线逐位相同。
    import datetime as dt
    import u2_i2_lib as X
    d = pl.read_csv(out)
    flags = sorted({dt.date.fromisoformat(s) for v in d["flag_dates"].drop_nulls().to_list() for s in v.split(";") if s})
    print("标记日（任一模型 / 期限）：", ", ".join(map(str, flags)))
    for t in ("B4G", "B4XG", "C80G", "B4", "B4X"):
        for slip in (0.5, 1.0):
            tr, _ = X.build(X.tier(t)[0], slip)
            hit = sorted({str(x.t0) for x in tr if x.t0 in flags})
            print(f"{t} slip {slip}：标记日新单 {sum(x.t0 in flags for x in tr)} 笔 {hit}")


def stage_n23scr():
    rows = []
    for slip in (0.5, 1.0):
        pools = load_pools(slip)
        srcs = union_trades(slip)
        for fam, keys in (("N2", list(CANDS_N2)), ("N3", list(CALL_DELTAS))):
            for kk in keys:
                for stream in STREAMS6:
                    new, old = [], []
                    ss = [s for s in srcs if s.info["stream"] == stream]
                    for s in ss:
                        c = pools["n2" if fam == "N2" else "n3"].get(((s.t0, s.legs[0].exp), kk))
                        if c is None:
                            continue
                        base_r = s.total / exact_risk(s.legs, s.cost0)
                        if fam == "N2":
                            cost = ER.min_cost("IWM", c.legs[0].exp, c.legs[0].strike, c.legs[1].strike, slip, 0.0025, "min")[0]
                            new.append((c.total - cost) / c.risk)
                        else:
                            legs = s.legs + c.legs
                            new.append((s.total + c.total) / exact_risk(legs, s.cost0 + c.cost0))
                        old.append(base_r)
                    if not new:
                        continue
                    a, b = np.array(new), np.array(old)
                    d = lambda x: (x.mean(), x.mean() / x.std() if x.std() else np.nan, np.sort(x)[:3].mean())  # noqa: E731
                    (am, ar, aw), (bm, br, bw) = d(a), d(b)
                    rows.append(dict(fam=fam, cand=str(kk), stream=stream, slip=slip, n=len(a), cover=len(a) / len(ss), new_mean=am, new_rr=ar, new_w3=aw,
                                     base_mean=bm, base_rr=br, base_w3=bw, passed=bool(len(a) / len(ss) >= 0.95 and am >= bm and ar >= br and aw >= bw)))
    df = pl.DataFrame(rows)
    df.write_csv(C.OUT / "u2_i3_b_n23scr.csv")
    s = df.group_by("fam", "cand", "stream").agg(pl.col("passed").sum().alias("pass_of_2"))
    print("pass counts (2 slips):", s.filter(pl.col("pass_of_2") == 2).height, "of", s.height, "stream-cands")
    pl.Config.set_tbl_rows(200)
    print(df.filter(pl.col("slip") == 0.5).with_columns(pl.col(pl.Float64).round(4)))


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.set_start_method("spawn")  # Linux 默认 fork 会继承 polars 线程池，子进程第一次并行调用就卡死；spawn 与原 Windows 环境一致
    {"pools": stage_pools, "run": stage_run, "n7": stage_n7, "n1scr": stage_n1scr, "n4": stage_n4, "n23scr": stage_n23scr}[sys.argv[1]]()
