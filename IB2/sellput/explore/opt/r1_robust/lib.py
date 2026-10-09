"""R1 稳健性研究的公共层：从 g01 路径面板（真实 EOD 盘口）重建任意流 → 与 b4/verify.py 同口径的账户回测。

为什么用面板：g01 覆盖 IWM / SPY 全部 (星期几, h, Δ, 宽度) 网格，扰动 Δ、宽度、门槛时不用再跑 Book；
g_lib.to_trade 与 bt.Book.realize 逐项一致，repro.py 核对过与正式交易缓存逐笔相同。

口径（README）：$25k 起、整数张、无利息、slip 0.5、上一日权益定仓、在场最大亏损合计 ≤ 100% 权益、
日历 = gate_lib.Offline().calendar()（2023-06-01 → 2026-09-23）、FOMC 用仓库现行 events.parquet（不补 2023-06-14）。
只读本地缓存、禁网（gate_lib.Offline 负责）。
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
OPT = HERE.parent
OUT = HERE / "out"
for p in (OPT / "b2_gate_research", OPT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
import gate_lib as gl  # noqa: E402

OFF = gl.Offline()                     # 禁网 + 只读 yf_daily；进程内 strategy._FOMC 已补 2023-06-14
import g_lib  # noqa: E402
import strategy as S  # noqa: E402
import tail  # noqa: E402
from final import _sig  # noqa: E402
from g17_verify import sharpe_full  # noqa: E402

FOMC_PATCHED = S._FOMC
FOMC_README = frozenset(FOMC_PATCHED - {gl.FOMC_PATCH})
CAL = OFF.calendar()
SPOT = {s: {r["date"]: float(r["close"]) for r in OFF.yf_daily(s).iter_rows(named=True)} for s in ("IWM", "SPY")}
CAPITALS = gl.CAPITALS
SLIPS = gl.SLIPS


@dataclass(frozen=True)
class Gates:
    vix_max: float = 30.0
    ts_max: float | None = 1.0            # 周五流的 VIX/VIX3M 上限；None = 不设
    fomc: bool = True                     # h ≥ 2 的流持有期内有 FOMC 不开
    basis: str = "readme"                 # readme = 不补 2023-06-14；patched = 补


def stream_def(name: str):
    s = S.STREAMS[name]
    return dict(sym=s.sym, wd=s.weekday, H=s.h, delta=s.delta, width=s.width, tp=s.tp, stop=s.stop)


@lru_cache(maxsize=None)
def _trades(sym, wd, H, delta, width, tp, slip, gates: Gates) -> tuple:
    sig = _sig()
    fomc = FOMC_PATCHED if gates.basis == "patched" else FOMC_README
    rule = None if tp is None else g_lib.tp_rule(tp)
    out = []
    for t0, p in sorted(g_lib.panel(sym).get((wd, H, delta, width), {}).items()):
        s = sig.get(t0)
        if s is None or (s["vix"] or 99) > gates.vix_max:
            continue
        if wd == 4 and gates.ts_max is not None and not (s["ts"] is not None and s["ts"] < gates.ts_max):
            continue
        if gates.fomc and H >= 2 and any(t0 < d <= p["E"] for d in fomc):
            continue
        x = g_lib.to_trade(p, rule, slip)
        if x is not None:
            out.append(x)
    return tuple(out)


@lru_cache(maxsize=None)
def _trades_stop(sym, wd, H, delta, width, tp, slip, gates: Gates, stop: float) -> tuple:
    """_trades 加收盘停损（strategy.Stream.stop）：到期前某个收盘亏损 ≥ stop × 权利金就平，止盈照旧。"""
    sig = _sig()
    fomc = FOMC_PATCHED if gates.basis == "patched" else FOMC_README
    rule = lambda st: (tp is not None and st["gain"] >= tp) or st["gain"] <= -stop  # noqa: E731
    out = []
    for t0, p in sorted(g_lib.panel(sym).get((wd, H, delta, width), {}).items()):
        s = sig.get(t0)
        if s is None or (s["vix"] or 99) > gates.vix_max:
            continue
        if wd == 4 and gates.ts_max is not None and not (s["ts"] is not None and s["ts"] < gates.ts_max):
            continue
        if gates.fomc and H >= 2 and any(t0 < d <= p["E"] for d in fomc):
            continue
        x = g_lib.to_trade(p, rule, slip)
        if x is not None:
            out.append(x)
    return tuple(out)


def trades_of(d: dict, slip, gates: Gates, sym: str | None = None) -> tuple:
    """一条流（stream_def 字典）的成交；sym 覆盖标的（RUTW 补位）。流带 stop 时走 _trades_stop，
    除非 u_long_select 的 U_VARIANT 停损补丁（_stop）已经把 _trades 换成对所有流都停损的版本。"""
    args = (sym or d["sym"], d["wd"], d["H"], d["delta"], d["width"], d["tp"], slip, gates)
    if d.get("stop") and globals().get("_stop") is None:
        return _trades_stop(*args, d["stop"])
    return _trades(*args)


def trades(defs: dict, weights: dict, slip=0.5, gates: Gates = Gates()) -> tuple[list, dict]:
    """defs[name] = stream_def 字典；weights 的顺序 = 抢额度顺序。返回 (交易列表, {stream: sym})。"""
    out, sym = [], {}
    for name, w in weights.items():
        d = defs[name]
        sym[name] = d["sym"]
        for x in trades_of(d, slip, gates):
            out.append(replace(x, info={"w": w / 0.1, "stream": name}))
    return out, sym


def run(defs, weights, slip=0.5, capital=25_000, gates: Gates = Gates(), scen=S.TAIL_SCEN, caps=None, cal=None):
    tr, sym = trades(defs, weights, slip, gates)
    eq, done, cut = tail.portfolio_tail(tr, cal or CAL, 0.1, capital, SPOT, sym, scen, caps)
    return eq.with_columns(pl.col("equity") / capital), done, cut


def tier_defs(tier: str) -> tuple[dict, dict]:
    w = dict(S.TIERS[tier])
    return {n: stream_def(n) for n in w}, w


def metrics(eq: pl.DataFrame) -> dict:
    r = OFF.report(eq)
    cagr, dd = r["cagr"], r["dd"]
    return dict(cagr=cagr, dd=dd, calmar=cagr / -dd if dd < 0 else np.inf, sharpe=sharpe_full(eq),
                P0=r["P0"], DEV=r["DEV"], REP=r["REP"], REP_dd=r["REP_dd"], IS=r["IS"], IS_dd=r["IS_dd"],
                worst_m=r["worst_m"])


def b4(slip=0.5, capital=25_000, gates: Gates = Gates(), cal=None):
    defs, w = tier_defs("B4")
    return run(defs, w, slip, capital, gates, S.tail_scen("B4"), S.TAIL_CAP["B4"], cal)


def fmt(m: dict) -> str:
    return (f"{m['cagr']:7.1%} {m['dd']:7.2%} Calmar {m['calmar']:5.1f} Sh {m['sharpe']:.2f} | "
            f"P0 {m['P0']:4.0%} DEV {m['DEV']:4.0%} REP {m['REP']:4.0%}/{m['REP_dd']:6.1%}")
