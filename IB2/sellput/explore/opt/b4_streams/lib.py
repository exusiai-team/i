"""b4_streams 公共库：离线 Env + 新流成交构建（缓存在本目录）+ 三标的（IWM/SPY/QQQ）尾部预算回测。"""
from __future__ import annotations

import gc
import pickle
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
OPT = HERE.parent
OUT = HERE / "out"
CACHE = OUT / "trades"
sys.path.insert(0, str(OPT))
sys.path.insert(0, str(OPT / "b3"))
sys.path.insert(0, str(OPT / "b2_gate_research"))
import select_k as SK  # noqa: E402  (导入 gate_lib；Env() 时才封网并替换 data.yf_daily)
import gate_lib as gl  # noqa: E402
import tail  # noqa: E402

QQQ_BETA = 1.2
NEW = {   # 冻结候选
    "iwm_fri2": ("IWM", 4, 2, 0.20, 0.04),
    "qqq_fri1_w4": ("QQQ", 4, 1, 0.20, 0.04),
    "spy_fri1_w4": ("SPY", 4, 1, 0.20, 0.04),
    "qqq_mon1_w4": ("QQQ", 0, 1, 0.20, 0.04),
}
WEIGHTS = (0.05, 0.10, 0.20)
IS_END = __import__("datetime").date(2025, 9, 24)


def make_stream(name):
    from strategy import Stream
    sym, wd, h, dl, wd_ = NEW[name]
    return Stream(name, sym, wd, h, dl, wd_, None)


def gen_raw(stream, slip):
    """与 final.gen_trades 相同的逻辑，缓存改写到本目录。要求 _enriched 缓存新鲜（否则拒绝重建）。"""
    import strategy
    spec = strategy.backtest_spec(stream)
    cfg = spec["cfg"]
    import final
    p = CACHE / f"{cfg['sym']}_{stream.name}_{final._key({**cfg, 'slip': slip})}.pkl"
    if p.exists():
        return pickle.loads(p.read_bytes())
    import books
    from data import CACHE as TC, ENRICHED
    from strat import build
    e = ENRICHED / f"{cfg['sym']}_dte{cfg['max_dte']}.parquet"
    src = sorted((TC / cfg["sym"]).glob(f"{cfg['sym']}_eod_dte{cfg['max_dte']}_*.parquet"))
    if not src:
        raise FileNotFoundError(f"缺原始期权数据 {cfg['sym']}")
    if not e.exists() or e.stat().st_mtime <= max(f.stat().st_mtime for f in src):
        raise RuntimeError(f"{e} 不新鲜，拒绝重建")
    b = books.book(cfg["sym"], cfg["max_dte"], slip=slip)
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
        x.info = {}
        trades.append(x)
    del b
    gc.collect()
    CACHE.mkdir(parents=True, exist_ok=True)
    p.write_bytes(pickle.dumps(trades))
    return trades


class Env4(SK.Env):
    def __init__(self):
        super().__init__()
        self.spot["QQQ"] = {r["date"]: float(r["close"]) for r in self.off.yf_daily("QQQ").iter_rows(named=True)}
        self.sym3 = dict(self.sym)
        self._new = {}
        self.calset = set(self.cal)

    def new_trades(self, name, basis, slip, w):
        """过滤后的新流成交，info w = w(最大亏损占权益比例)/RISK_FRAC；只保留开仓日在日历内且能在日历内走完的。"""
        key = (name, basis, slip)
        if key not in self._new:
            st = make_stream(name)
            import final
            import strategy
            spec = strategy.backtest_spec(st)
            gate, sig = final.ENTRY[spec["entry"]], final._sig()
            self.off.strategy._FOMC = self.patched if basis == "patched" else self.unpatched
            try:
                lst = [x for x in gen_raw(st, slip) if x.t0 in sig and gate(sig[x.t0])
                       and strategy.fomc_ok(st, x.t0, x.legs[0].exp)]
            finally:
                self.off.strategy._FOMC = self.patched
            self._new[key] = [x for x in lst if x.t0 in self.calset and x.dates[-1] <= self.cal[-1]]
        self.sym3[name] = make_stream(name).sym
        return [replace(x, info={"w": w / gl.RISK_FRAC, "stream": name}) for x in self._new[key]]

    def run3(self, basis, slip, capital, k, caps, add=(), first=False):
        """add = [(name, w)]；追加在列表末尾（first=True 放最前）。"""
        base = self.trades(basis, slip, k)
        extra = [x for n, w in add for x in self.new_trades(n, basis, slip, w)]
        trades = extra + base if first else base + extra
        eq, done, cut = portfolio_tail3(trades, self.cal, gl.RISK_FRAC, capital, self.spot, self.sym3, SCEN3, caps)
        return eq.with_columns(pl.col("equity") / capital), done, cut


# ---- 三标的尾部预算：情景 (IWM 跌, SPY 跌, QQQ 跌 = 1.2 × SPY 跌) ----
SCEN3 = tuple((a, b, QQQ_BETA * b) for a, b in __import__("strategy").TAIL_SCEN)
SYMS = ("IWM", "SPY", "QQQ")


def shocked3(spots, scen):
    return [{"IWM": spots["IWM"] * (1 - a), "SPY": spots["SPY"] * (1 - b), "QQQ": spots["QQQ"] * (1 - c)} for a, b, c in scen]


def _pay(tr, x, sym_of):
    return tail.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym_of[tr.info["stream"]]])


def portfolio_tail3(trades, cal, risk_frac, integer_notional, spot, sym_of, scen=(), caps=None, max_util=1.0):
    """tail.portfolio_tail 的三标的版（逻辑逐行一致，只把冲击扩到 QQQ）。"""
    by_t0 = {}
    for tr in trades:
        by_t0.setdefault(tr.t0, []).append(tr)
    eq = float(integer_notional)
    open_pos, rows, done, cut = [], [], [], 0
    for t in cal:
        day_pnl, keep = 0.0, []
        for tr, u, k in open_pos:
            while k < len(tr.dates) and tr.dates[k] <= t:
                day_pnl += u * tr.pnl[k]
                k += 1
            if k < len(tr.dates):
                keep.append((tr, u, k))
        open_pos = keep
        used = sum(u * tr.risk for tr, u, _ in open_pos)
        todays = by_t0.get(t, [])
        sh = book = None
        day_caps = caps.get(t.weekday()) if isinstance(caps, dict) else caps
        if day_caps is not None and todays:
            sh = shocked3({s: spot[s][t] for s in SYMS}, scen)
            book = [sum(u * _pay(tr, x, sym_of) for tr, u, _ in open_pos) for x in sh]
        for tr in todays:
            u = np.floor(risk_frac * tr.info.get("w", 1.0) * eq / tr.risk)
            room = max_util * eq - used
            if u * tr.risk > room:
                u = np.floor(room / tr.risk)
            if sh is not None:
                pay = [_pay(tr, x, sym_of) for x in sh]
                v = tail.cap_units(u, pay, book, day_caps, eq)
                cut += v < u
                u = v
            if u <= 0:
                continue
            if sh is not None:
                book = [b + u * p for b, p in zip(book, pay)]
            day_pnl += u * tr.pnl[0]
            used += u * tr.risk
            done.append((tr, u))
            if len(tr.dates) > 1:
                open_pos.append((tr, u, 1))
        eq += day_pnl
        rows.append((t, eq, used / eq if eq > 0 else np.nan))
    df = pl.DataFrame(rows, orient="row", schema=[("date", pl.Date), ("equity", pl.Float64), ("util", pl.Float64)])
    return df, done, cut


def book_worst3(done, cal, spot, sym_of, scen, equity_prev, weekdays=None):
    by = {}
    for tr, u in done:
        by.setdefault(tr.t0, []).append((tr, u))
    live, worst = [], [0.0] * len(scen)
    for t in cal:
        live = [(tr, u) for tr, u in live if tr.dates[-1] > t]
        if t in by:
            live += by[t]
            if weekdays is not None and t.weekday() not in weekdays:
                continue
            sh = shocked3({s: spot[s][t] for s in SYMS}, scen)
            for j, x in enumerate(sh):
                v = sum(u * _pay(tr, x, sym_of) for tr, u in live)
                worst[j] = min(worst[j], v / equity_prev[t])
    return worst
