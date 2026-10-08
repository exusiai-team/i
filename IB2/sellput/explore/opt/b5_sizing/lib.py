"""b5_sizing 公共库：B4 交易加载、带 sizing_equity 钩子的 portfolio_tail 拷贝、指标。只读缓存、禁网。"""
from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
OPT = HERE.parent
sys.path.insert(0, str(OPT))
sys.path.insert(0, str(OPT / "b2_gate_research"))
import gate_lib as gl  # noqa: E402
import tail  # noqa: E402
from tail import cap_units, shocked, unit_payoff  # noqa: E402

BASES = ("readme", "patched")
MON = ("iwm_mon1", "iwm_mon1_w4", "iwm_mon2")
THU = ("spy_thu6",)


# ---------------- sizing_equity 钩子：hist = 每日收盘权益列表（hist[0] = 初始资金，hist[-1] = 上一日权益） ----------------
class Legacy:
    def reset(self, e0): pass
    def push(self, eq): pass
    def get(self, hist): return hist[-1]


class Min5:            # (ii) min(上一日权益, 5 个交易日前权益)
    def reset(self, e0): pass
    def push(self, eq): pass
    def get(self, hist): return min(hist[-1], hist[max(0, len(hist) - 1 - 5)])


class Ema10:           # (iii) 10 日 EMA（alpha = 2/11，从初始资金起）
    def reset(self, e0): self.v = e0
    def push(self, eq): self.v += (2 / 11) * (eq - self.v)
    def get(self, hist): return self.v


class DDShrink:        # (iv) 上一日权益 × (1 − 当前距峰值回撤)
    def reset(self, e0): self.pk = e0
    def push(self, eq): self.pk = max(self.pk, eq)
    def get(self, hist): return hist[-1] * (1 - max(0.0, 1 - hist[-1] / self.pk))


class Cut20:           # (v) 上一日权益 × (1 + 0.5 × min(0, 20 日收益))
    def reset(self, e0): pass
    def push(self, eq): pass
    def get(self, hist):
        r = hist[-1] / hist[max(0, len(hist) - 1 - 20)] - 1
        return hist[-1] * (1 + 0.5 * min(0.0, r))


HOOKS = {"legacy": Legacy, "min5": Min5, "ema10": Ema10, "ddshrink": DDShrink, "cut20": Cut20}


def portfolio_tail_hook(trades, cal, risk_frac, integer_notional, spot, sym_of, scen=(), caps=None, max_util=1.0, hook=None):
    """tail.portfolio_tail 的拷贝，仅把"定仓权益"（risk_frac 预算与尾部上限两处）换成 hook.get(hist)。
    max_util 的余量仍用真实上一日权益 eq（硬性杠杆上限不随定仓基准变）。hook=Legacy 时逐位一致。"""
    hook = hook or Legacy()
    by_t0 = {}
    for tr in trades:
        by_t0.setdefault(tr.t0, []).append(tr)
    eq = float(integer_notional)
    hook.reset(eq)
    hist = [eq]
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
        se = hook.get(hist)
        if day_caps is not None and todays:
            sh = shocked({s: spot[s][t] for s in ("IWM", "SPY")}, scen)
            book = [sum(u * unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym_of[tr.info["stream"]]])
                        for tr, u, _ in open_pos) for x in sh]
        for tr in todays:
            u = np.floor(risk_frac * tr.info.get("w", 1.0) * se / tr.risk)
            room = max_util * eq - used
            if u * tr.risk > room:
                u = np.floor(room / tr.risk)
            if sh is not None:
                s = sym_of[tr.info["stream"]]
                pay = [unit_payoff([(l.strike, l.qty) for l in tr.legs], x[s]) for x in sh]
                v = cap_units(u, pay, book, day_caps, se)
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
        hist.append(eq)
        hook.push(eq)
        rows.append((t, eq, used / eq if eq > 0 else np.nan))
    df = pl.DataFrame(rows, orient="row", schema=[("date", pl.Date), ("equity", pl.Float64), ("util", pl.Float64)])
    return df, done, cut


class Env:
    def __init__(self):
        import strategy as S
        self.S = S
        self.off = gl.Offline()
        self.patched = S._FOMC
        self.unpatched = frozenset(S._FOMC - {gl.FOMC_PATCH})
        self.sym = {n: S.STREAMS[n].sym for n in S.STREAMS}
        self.spot = {s: {r["date"]: float(r["close"]) for r in self.off.yf_daily(s).iter_rows(named=True)} for s in ("IWM", "SPY")}
        self.cal = self.off.calendar()                       # 先于换档位取（固定日历）
        self.off.tier = S.TIERS["B4"]
        self.caps = S.TAIL_CAP["B4"]
        self._tr = {}

    def base_trades(self, basis, slip):
        key = (basis, slip)
        if key not in self._tr:
            S = self.S
            S._FOMC = self.patched if basis == "patched" else self.unpatched
            self.off._streams_cache.pop(slip, None)
            self._tr[key] = self.off.flatten(self.off.load_streams(slip))
            self.off._streams_cache.pop(slip, None)
            S._FOMC = self.patched
        return self._tr[key]

    def trades(self, basis, slip, mult=None):
        """mult: {stream: 倍数}；未列出 = 1。保持 B4 的流顺序。"""
        tr = self.base_trades(basis, slip)
        if not mult:
            return tr
        return [x if mult.get(x.info["stream"], 1.0) == 1.0
                else replace(x, info={**x.info, "w": x.info["w"] * mult[x.info["stream"]]}) for x in tr]

    def run(self, basis, slip, cap, mult=None, hook="legacy"):
        eq, done, cut = portfolio_tail_hook(self.trades(basis, slip, mult), self.cal, gl.RISK_FRAC, cap, self.spot, self.sym,
                                            self.S.TAIL_SCEN, self.caps, hook=HOOKS[hook]())
        return eq.with_columns(pl.col("equity") / cap), done, cut

    def metrics(self, eq):
        r = self.off.report(eq)
        return dict(cagr=r["cagr"], dd=r["dd"], REP=r["REP"], worst_m=r["worst_m"])


def bootstrap(eq, n=5000, seed=0):
    """b4/verify.py 的原样拷贝。"""
    rng = np.random.default_rng(seed)
    e = eq.with_columns(pl.col("date").dt.strftime("%G-%V").alias("wk"))
    v = e["equity"].to_numpy()
    d = v[1:] / v[:-1] - 1
    blocks = {}
    for w, x in zip(e["wk"].to_list()[1:], d):
        blocks.setdefault(w, []).append(x)
    B = list(blocks.values())
    k = len(B)
    yrs = (e["date"][-1] - e["date"][0]).days / 365.25
    cagr, mdd = [], []
    for _ in range(n):
        path = np.cumprod(1 + np.concatenate([B[i] for i in rng.integers(0, k, k)]))
        cagr.append(path[-1] ** (1 / yrs) - 1)
        mdd.append((path / np.maximum.accumulate(path) - 1).min())
    return np.array(cagr), np.array(mdd)
