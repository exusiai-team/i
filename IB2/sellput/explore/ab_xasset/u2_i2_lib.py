"""u2_i2 公共层：在唯一口径 U 上重测"试错"表被否方向所需的引擎、对比与前沿工具（只读本地真实 EOD 缓存）。

U 的定义见 unified.py。这里不改 U，只把 R3.portfolio 的账户循环抽成带钩子的 `port()`，不挂钩子时与
R3.portfolio / unified.run 逐位相同（`selfcheck()` 核对 B4G / B4XG / C80G / B4 / B4X / C80 / A5 在 6 个条件上的权益曲线差 0）。

钩子（都在 ctx 里拿到当日状态：t、eq、open_pos = [(trade, units, k)]、hist = 逐日权益列表）
  order(todays, ctx)      → 当日新单的抢额度顺序
  size_mult(tr, ctx)      → 本单目标张数的倍数（旧仓亏损加仓 / 减仓、按星期几放大等）
  eq_basis(ctx)           → 定仓用权益（默认上一日权益；平滑 / 滞后定仓用）
  skip(tr, ctx)           → True 则不开
  cash(t_prev, t, eq)     → 现金利息（美元，记进当日损益；u3_cash.py）
  extra_caps              → 额外的账本级情景上限 [(scen, caps)]，与 caps 同口径同检查；scen 可以是 callable(t) → 当日情景
  tail_kind               → "intrinsic"（默认，到期内在价值）| "net"（内在价值 + 旧仓当前盯市，R2 的 B4N）
  交易 info["nobook"]=True → 不进尾部账本、不受情景上限（B7 的保护腿 exec 口径：只占额度）
外部流（panel 里没有的 cell，如 iwm_mon3_w4、qqq_fri1_w4）用 opt/b4_streams、opt/b5_fillers 缓存的真实原始成交，
门槛与 lib._trades 同款（VIX ≤ 30、周五 VIX/VIX3M < 1、h ≥ 2 持有期无补全日历 FOMC）。

比较工具：run6 / dual / front / nb_cal / summ。出 CSV 与日志放 out/u2_i2_*。
"""
from __future__ import annotations

import importlib.util
import math
import sys
from dataclasses import replace
from functools import lru_cache

import numpy as np
import polars as pl

import common as C
import expiry_rule as ER
import gapfill as GF
import r3_gapaware as R3
import transfer as TR
import unified as U

sys.path.insert(0, str(C.OPT / "r1_robust"))

CONDS = U.CONDS
MON_TUE = ("iwm_mon1", "iwm_mon1_w4")
QQQ_BETA = 1.2                       # b4_streams 的冻结假设：QQQ 跌幅 = 1.2 × SPY 跌幅


def lib():
    return TR._lib()


def S():
    return lib().S


def tail():
    import tail as T
    return T


def metrics(eq) -> dict:
    return {k: float(v) for k, v in lib().metrics(eq).items()}


# ---------------------------------------------------------------- 现价（含 QQQ）
_SP = None


def spot():
    global _SP
    if _SP is None:
        _SP = dict(U.spot())
        _SP["QQQ"] = {r["date"]: float(r["close"]) for r in C.yf_daily("QQQ").iter_rows(named=True)}
    return _SP


# ---------------------------------------------------------------- 外部流（panel 里没有的 cell）
EXT = {  # name -> (Stream 参数, 缓存来源)
    "iwm_mon3_w4": ("IWM", 0, 3, 0.20, 0.04, "b5"),
    "iwm_fri3_w4": ("IWM", 4, 3, 0.20, 0.04, "b5"),
    "iwm_thu2_w4": ("IWM", 3, 2, 0.20, 0.04, "b5"),
    "iwm_fri2_exitMon": ("IWM", 4, 2, 0.20, 0.04, "b5"),
    "spy_mon1_w4": ("SPY", 0, 1, 0.20, 0.04, "b5"),
    "spy_mon2_b5": ("SPY", 0, 2, 0.30, 0.02, "b5"),
    "spy_fri2_w4": ("SPY", 4, 2, 0.20, 0.04, "b5"),
    "qqq_fri1_w4": ("QQQ", 4, 1, 0.20, 0.04, "b4"),
    "spy_fri1_w4": ("SPY", 4, 1, 0.20, 0.04, "b4"),
    "qqq_mon1_w4": ("QQQ", 0, 1, 0.20, 0.04, "b4"),
}


@lru_cache(maxsize=None)
def _b5():
    spec = importlib.util.spec_from_file_location("u2_b5lib", C.OPT / "b5_fillers" / "lib.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@lru_cache(maxsize=None)
def _b4():
    spec = importlib.util.spec_from_file_location("u2_b4lib", C.OPT / "b4_streams" / "lib.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@lru_cache(maxsize=None)
def ext_trades(name: str, slip: float) -> tuple:
    """外部流的真实成交，过 U 的三道门槛（补全 FOMC）。"""
    from final import _sig
    sym, wd, H, dl, w, src = EXT[name]
    sig, fomc = _sig(), lib().FOMC_PATCHED
    if src == "b5":
        b5 = _b5()
        key = "spy_mon2" if name == "spy_mon2_b5" else name
        raw = b5.gen_raw(key, slip)
    else:
        b4 = _b4()
        raw = b4.gen_raw(b4.make_stream(name), slip)
    out = []
    cal_end = lib().CAL[-1]
    for x in raw:
        s = sig.get(x.t0)
        if s is None or (s["vix"] or 99) > 30.0:
            continue
        if wd == 4 and not (s["ts"] is not None and s["ts"] < 1.0):
            continue
        if H >= 2 and any(x.t0 < d <= x.legs[0].exp for d in fomc):
            continue
        if x.dates[-1] > cal_end:
            continue
        out.append(x)
    return tuple(out)


# ---------------------------------------------------------------- 交易构建
def build(weights: dict, slip=0.5, gates=None, fill=True, gate_by_stream=None, adjust=True):
    """U 口径的成交列表与 {流: 标的}。weights 的顺序 = 抢额度顺序。
    gate_by_stream：{流名: Gates} 覆盖单条流的门槛（如 SPY 长持有流不挂 FOMC）。外部流名见 EXT。"""
    L = lib()
    g0 = gates or L.Gates(basis="patched")
    out, sym = [], {}
    for n, rf in weights.items():
        if rf <= 0:
            continue
        if n in EXT:
            sym[n] = EXT[n][0]
            for x in ext_trades(n, slip):
                out.append(replace(x, info={"w": rf / 0.1, "stream": n}))
            continue
        d = L.stream_def(n)
        sym[n] = d["sym"]
        g = (gate_by_stream or {}).get(n, g0)
        for x in L._trades(d["sym"], d["wd"], d["H"], d["delta"], d["width"], d["tp"], slip, g):
            out.append(replace(x, info={"w": rf / 0.1, "stream": n}))
        if fill and d["sym"] == "IWM" and (d["wd"], d["H"]) in GF.FILL_SLOTS:
            t1 = GF.first_iwm(d["wd"], d["H"], d["delta"], d["width"])
            m = n + "~rutw"
            sym[m] = "RUTW"
            for x in L._trades("RUTW", d["wd"], d["H"], d["delta"], d["width"], d["tp"], slip, g):
                if x.t0 < t1:
                    out.append(replace(x, info={"w": rf / 0.1, "stream": m}))
    if adjust:
        out = ER.adjust(out, sym, slip, U.EXPIRY)
    return out, sym


def register(name: str, sym: str, wd: int, h: int, delta: float, width: float, tp=None):
    """在进程内登记一条 panel 里有 cell 的新流（只改进程内存，不改 strategy.py）。"""
    from strategy import Stream
    s = S()
    if name not in s.STREAMS:
        s.STREAMS[name] = Stream(name, sym, wd, h, delta, width, tp)


# ---------------------------------------------------------------- 账户循环
OPEN_FEE = 1.30                       # 开仓佣金 $0.65 × 2 腿（g01 面板的 p["fee"]）；盯市 m_k = cost0 + fee + Σ pnl[:k+1]


def net_v(tr, k: int) -> float:
    """已消耗 k 个 pnl 项（含今天）后的每张负债 V = −m_{k−1}（r2_net 的 V），即"现在平掉"相对开仓的价值的相反数。"""
    return -(tr.cost0 + OPEN_FEE + float(tr.pnl[:k].sum()))


def port(trades, sym_of, scen, caps, capital, cal=None, lot=None, max_util=1.0, order=None, size_mult=None,
         eq_basis=None, skip=None, extra_caps=(), tail_kind="intrinsic", frac=None, cash=None):
    """R3.portfolio 的带钩子版。lot 缺省 {"RUTW": 0.1}（U 的取整）；frac = 目标张数的取整单位覆盖（连续松弛用）；
    cash(t_prev, t, eq) → 美元：上一收盘到今天收盘之间的现金利息，记进今天的损益（u3_cash.py；缺省 None 与 U 逐位相同）。"""
    T = tail()
    cal = cal or lib().CAL
    lot = U.LOT if lot is None else lot
    sp = spot()
    by_t0 = {}
    for tr in trades:
        by_t0.setdefault(tr.t0, []).append(tr)
    eq = float(capital)
    open_pos, rows, done, hist = [], [], [], [eq]
    cut = 0
    t_prev = None
    for t in cal:
        day_pnl, keep = 0.0, []
        if cash is not None and t_prev is not None:
            day_pnl += cash(t_prev, t, eq)
        t_prev = t
        for tr, u, k in open_pos:
            while k < len(tr.dates) and tr.dates[k] <= t:
                day_pnl += u * tr.pnl[k]
                k += 1
            if k < len(tr.dates):
                keep.append((tr, u, k))
        open_pos = keep
        used = sum(u * tr.risk for tr, u, _ in open_pos)
        todays = by_t0.get(t, [])
        ctx = dict(t=t, eq=eq, open_pos=open_pos, hist=hist, done=done)
        if order is not None and todays:
            todays = order(todays, ctx)
        blocks = []                                   # [(scen, caps, shocked, book)]
        day_caps = caps.get(t.weekday()) if isinstance(caps, dict) else caps
        specs = []
        if day_caps is not None and todays:
            specs.append((scen, day_caps))
        for sc2, cp2 in extra_caps:
            c2 = cp2.get(t.weekday()) if isinstance(cp2, dict) else cp2
            if c2 is not None and todays:
                specs.append((sc2, c2))
        for sc, cp in specs:
            if callable(sc):                          # 逐日情景（如按隐含波动缩放）：sc(t) → [(IWM 跌幅, SPY 跌幅)]
                sc = sc(t)
            sh = [{"IWM": sp["IWM"][t] * (1 - di), "SPY": sp["SPY"][t] * (1 - ds), "RUTW": sp["RUTW"][t] * (1 - di),
                   "QQQ": sp["QQQ"].get(t, sp["SPY"][t]) * (1 - QQQ_BETA * ds)} for di, ds in sc]
            book = [sum(u * T.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym_of[tr.info["stream"]]])
                        for tr, u, _ in open_pos if not tr.info.get("nobook")) for x in sh]
            if tail_kind == "net":                    # 内在价值 + 旧仓当前负债 V = −盯市（从当前权益算起的真实盈亏，r2_net 口径）
                v_open = sum(u * net_v(tr, k) for tr, u, k in open_pos)
                book = [b + v_open for b in book]
            blocks.append([sc, cp, sh, book])
        base_eq = eq if eq_basis is None else eq_basis(ctx)
        for tr in todays:
            if skip is not None and skip(tr, ctx):
                continue
            s = sym_of[tr.info["stream"]]
            q = lot.get(s, 1.0) if frac is None else frac
            mult = 1.0 if size_mult is None else size_mult(tr, ctx)
            u = math.floor(0.1 * tr.info["w"] * mult * base_eq / tr.risk / q + 1e-9) * q
            room = max_util * eq - used
            if u * tr.risk > room:
                u = math.floor(room / tr.risk / q + 1e-9) * q
            pays = []
            for sc, cp, sh, book in (() if tr.info.get("nobook") else blocks):
                pay = [T.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[s]) + (net_v(tr, 1) if tail_kind == "net" else 0.0)
                       for x in sh]
                pays.append(pay)
                for p, b, c in zip(pay, book, cp):
                    if p < 0:
                        u = min(u, math.floor((c * eq + b) / -p / q + 1e-9) * q)
            u = max(u, 0.0)
            if u <= 0:
                continue
            for blk, pay in zip(blocks if pays else (), pays):
                blk[3] = [b + u * p for b, p in zip(blk[3], pay)]
            day_pnl += u * tr.pnl[0]
            used += u * tr.risk
            done.append((tr, u))
            if len(tr.dates) > 1:
                open_pos.append((tr, u, 1))
        eq += day_pnl
        hist.append(eq)
        rows.append((t, eq))
    df = pl.DataFrame(rows, orient="row", schema=[("date", pl.Date), ("equity", pl.Float64)])
    return df.with_columns(pl.col("equity") / capital), done


def run(weights, scen=(), caps=None, slip=0.5, capital=25_000, gates=None, gate_by_stream=None, trade_filter=None,
        tr_map=None, **kw):
    """build + port。trade_filter(tr) → bool 剔除；tr_map(tr) → tr 改写（如调整 info.w）。"""
    tr, sym = build(weights, slip, gates, True, gate_by_stream)
    if trade_filter is not None:
        tr = [x for x in tr if trade_filter(x)]
    if tr_map is not None:
        tr = [tr_map(x) for x in tr]
    eq, done = port(tr, sym, scen, caps, capital, **kw)
    return eq, done, sym


def tier(name: str):
    s = S()
    return dict(s.TIERS[name]), s.tail_scen(name), s.TAIL_CAP.get(name)


# ---------------------------------------------------------------- 6 个条件与对比
def run6(fn) -> list[dict]:
    """fn(slip, capital) → eq（已除本金）。返回 6 个条件的指标行。"""
    rows = []
    for slip, cap in CONDS:
        eq = fn(slip, cap)
        rows.append(dict(slip=slip, capital=cap, **metrics(eq)))
    return rows


def tier6(name: str, **kw):
    w, sc, cp = tier(name)
    return run6(lambda s, c: run(w, sc, cp, s, c, **kw)[0])


def at(rows, slip=0.5, cap=25_000) -> dict:
    return next(r for r in rows if r["slip"] == slip and r["capital"] == cap)


def dual(rows, base) -> int:
    """6 个条件里年化更高且回撤不深（dd 为负，≥ 即不深）的个数。"""
    return sum(a["cagr"] > b["cagr"] and a["dd"] >= b["dd"] - 1e-12 for a, b in zip(rows, base))


def calmar_better(rows, base) -> int:
    return sum(a["calmar"] > b["calmar"] for a, b in zip(rows, base))


def summ(rows, base=None) -> dict:
    m = at(rows)
    o = dict(cagr=m["cagr"], dd=m["dd"], calmar=m["calmar"], REP=m["REP"],
             med_cagr=float(np.median([r["cagr"] for r in rows])), med_dd=float(np.median([r["dd"] for r in rows])),
             med_cal=float(np.median([r["calmar"] for r in rows])))
    if base is not None:
        o.update(dual=dual(rows, base), cal_hi=calmar_better(rows, base),
                 d_cagr=float(np.median([a["cagr"] - b["cagr"] for a, b in zip(rows, base)])),
                 d_dd=float(np.median([a["dd"] - b["dd"] for a, b in zip(rows, base)])))
    return o


def fmt(o: dict) -> str:
    s = f"{o['cagr']:.1%}/{o['dd']:.1%} Cal {o['calmar']:.1f}"
    if "dual" in o:
        s += f" | 双优 {o['dual']}/6 Calmar高 {o['cal_hi']}/6 ΔCAGR中位 {o['d_cagr'] * 100:+.1f}pp ΔDD中位 {o['d_dd'] * 100:+.2f}pp"
    return s


def front(base_w, scen, caps, ks=None, cap_scale=False, **kw):
    """基准档统一缩放前沿：{条件: [(cagr, dd)]}。cap_scale=True 时尾部上限同乘 k（k ≤ 1 才收紧，> 1 不放宽，F2）。"""
    ks = ks or [round(0.5 + 0.05 * i, 2) for i in range(27)]
    out = {c: [] for c in CONDS}
    for k in ks:
        w = {n: v * k for n, v in base_w.items()}
        cp = caps
        if cap_scale and caps is not None:
            kk = min(k, 1.0)
            cp = {wd: tuple(c * kk for c in v) for wd, v in caps.items()} if isinstance(caps, dict) else tuple(c * kk for c in caps)
        for c in CONDS:
            eq = run(w, scen, cp, c[0], c[1], **kw)[0]
            m = metrics(eq)
            out[c].append((m["cagr"], m["dd"]))
    return out


def front_gain(rows, fr) -> list:
    """候选相对前沿的回撤优势（pp，正 = 同年化下回撤更浅）；超出前沿范围为 None。"""
    res = []
    for r in rows:
        pts = fr[(r["slip"], r["capital"])]
        c, d = np.array([p[0] for p in pts]), np.array([p[1] for p in pts])
        o = np.argsort(c)
        c, d = c[o], d[o]
        res.append(None if not (c[0] <= r["cagr"] <= c[-1]) else float((r["dd"] - np.interp(r["cagr"], c, d)) * 100))
    return res


def nb_cal(weights, scen, caps, n=40, **kw) -> dict:
    """邻域（robust.draws，权重 ±10% / 上限 ±5%，$25k slip 0.5，同一组随机数）：Calmar / 回撤 / 年化中位。"""
    import robust
    res = []
    for w, k in robust.draws(weights, n)[1:]:
        eq = run(w, scen, robust.scale_caps(caps, k), 0.5, 25_000, **kw)[0]
        res.append(metrics(eq))
    a = lambda key: np.array([m[key] for m in res])  # noqa: E731
    return dict(nb_cal=float(np.median(a("calmar"))), nb_cal_p10=float(np.quantile(a("calmar"), 0.1)),
                nb_dd=float(np.median(a("dd"))), nb_cagr=float(np.median(a("cagr"))))


# ---------------------------------------------------------------- 自检
def selfcheck():
    import robust  # noqa: F401
    ok = True
    for name in ("B4G", "B4XG", "C80G", "B4", "B4X", "C80", "A5", "C", "B2", "B3", "B4L"):
        w, sc, cp = tier(name)
        for slip, cap in CONDS:
            a = U.run(w, sc, cp, slip, cap)[0]["equity"].to_numpy()
            b = run(w, sc, cp, slip, cap)[0]["equity"].to_numpy()
            d = float(np.max(np.abs(a - b)))
            if d > 1e-9:
                ok = False
                print("MISMATCH", name, slip, cap, d)
    print("selfcheck", "OK" if ok else "FAIL")
    return ok


if __name__ == "__main__":
    selfcheck()
    for n in ("B2", "B3", "B4", "B4G", "B4X", "B4XG", "C", "C80", "C80G", "A5"):
        r = tier6(n)
        m = at(r)
        print(n, f"{m['cagr']:.1%} / {m['dd']:.1%} Cal {m['calmar']:.1f}")
