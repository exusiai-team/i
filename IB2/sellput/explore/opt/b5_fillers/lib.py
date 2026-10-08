"""b5_fillers 公共库：离线 Env + 新流成交构建（缓存在本目录 out/trades）。"""
from __future__ import annotations

import gc
import hashlib
import json
import pickle
import sys
from dataclasses import replace
from datetime import date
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
import select_k as SK  # noqa: E402
import gate_lib as gl  # noqa: E402
import tail  # noqa: E402
import strategy  # noqa: E402
from strategy import Stream  # noqa: E402

IS_END = date(2025, 9, 24)
# 冻结候选：name -> (Stream, exit_mode)
CAND = {
    "iwm_fri2": (Stream("iwm_fri2", "IWM", 4, 2, 0.20, 0.04, None), None),          # 基线流（重建，用于对账）
    "spy_mon1_w4": (Stream("spy_mon1_w4", "SPY", 0, 1, 0.20, 0.04, None), None),
    "iwm_mon3_w4": (Stream("iwm_mon3_w4", "IWM", 0, 3, 0.20, 0.04, None), None),
    "spy_mon2": (Stream("spy_mon2", "SPY", 0, 2, 0.30, 0.02, 0.3), None),
    "iwm_fri3_w4": (Stream("iwm_fri3_w4", "IWM", 4, 3, 0.20, 0.04, None), None),
    "spy_fri2_w4": (Stream("spy_fri2_w4", "SPY", 4, 2, 0.20, 0.04, None), None),
    "iwm_fri2_exitMon": (Stream("iwm_fri2_exitMon", "IWM", 4, 2, 0.20, 0.04, None), "mon"),   # 入场同 iwm_fri2，周一收盘平
    "iwm_thu2_w4": (Stream("iwm_thu2_w4", "IWM", 3, 2, 0.20, 0.04, None), None),
}
SYM_OF = {n: s.sym for n, (s, _) in CAND.items()}


def _cfg(name):
    st, ex = CAND[name]
    spec = strategy.backtest_spec(st)
    return st, ex, spec


def raw_path(name, slip):
    st, ex, spec = _cfg(name)
    key = hashlib.md5(json.dumps({**spec["cfg"], "slip": slip, "exit": ex}, sort_keys=True, default=str).encode()).hexdigest()[:10]
    return CACHE / f"{st.sym}_{name}_{key}.pkl"


def build_all(sym, slip, log):
    """一次载入 sym 的 Book，构建该 sym 全部候选的原始成交（未过 ENTRY/FOMC 过滤）。"""
    names = [n for n in CAND if CAND[n][0].sym == sym]
    todo = [n for n in names if not raw_path(n, slip).exists()]
    if not todo:
        return
    import books
    from data import CACHE as TC, ENRICHED
    from strat import build
    e = ENRICHED / f"{sym}_dte50.parquet"
    src = sorted((TC / sym).glob(f"{sym}_eod_dte50_*.parquet"))
    if not src:
        raise FileNotFoundError(sym)
    if not e.exists() or e.stat().st_mtime <= max(f.stat().st_mtime for f in src):
        raise RuntimeError(f"{e} 不新鲜，拒绝重建")
    b = books.book(sym, 50, slip=slip)
    for name in todo:
        st, ex, spec = _cfg(name)
        cfg = spec["cfg"]
        trades, st_log = [], dict(days=0, no_legs=0, cost_nonneg_or_none=0, no_path=0, ffill_exit=0, exit_not_mon=0)
        for t in b.dates:
            if t.weekday() != st.weekday:
                continue
            st_log["days"] += 1
            legs = build(b, t, cfg["spec"])
            if not legs:
                st_log["no_legs"] += 1
                continue
            tr = b.open(t, legs)
            if tr is None or tr.cost0 >= 0:
                st_log["cost_nonneg_or_none"] += 1
                continue
            P = b.path(tr)
            if not P["dates"]:
                st_log["no_path"] += 1
                continue
            if ex == "mon":
                # 周一收盘平仓：只用该 Tuesday 到期价差在周一的真实报价（ser 里有周一行才算真实，否则 ffill 计入 gap）
                if len(P["dates"]) < 2 or P["dates"][1].weekday() != 0:
                    st_log["exit_not_mon"] += 1
                    continue
                mon = P["dates"][1]
                have = all(mon in b.series(lg) for lg in tr.legs)
                if not have:
                    st_log["ffill_exit"] += 1
                    continue          # 不用 ffill 价平仓：丢掉这笔（并计数）
                x = b.realize(tr, P, exit_on=lambda k, PP: k == 1)
                assert x.exit == "signal" and x.dates[-1] == mon, (x.exit, x.dates)
            else:
                x = b.realize(tr, P, **cfg["rule"])
            x.info = {}
            trades.append(x)
        log[f"{name}|{slip}"] = dict(st_log, built=len(trades))
        raw_path(name, slip).write_bytes(pickle.dumps(trades))
    del b
    gc.collect()


def gen_raw(name, slip):
    return pickle.loads(raw_path(name, slip).read_bytes())


class Env5(SK.Env):
    def __init__(self):
        super().__init__()
        self.sym5 = dict(self.sym)
        self.sym5.update(SYM_OF)
        self.calset = set(self.cal)
        self._new = {}
        self._b3 = {}

    def new_trades(self, name, basis, slip, w=0.10):
        key = (name, basis, slip)
        if key not in self._new:
            st, ex, spec = _cfg(name)
            import final
            gate, sig = final.ENTRY[spec["entry"]], final._sig()
            self.off.strategy._FOMC = self.patched if basis == "patched" else self.unpatched
            try:
                lst = [x for x in gen_raw(name, slip) if x.t0 in sig and gate(sig[x.t0])
                       and strategy.fomc_ok(st, x.t0, x.legs[0].exp)]
            finally:
                self.off.strategy._FOMC = self.patched
            self._new[key] = [x for x in lst if x.t0 in self.calset and x.dates[-1] <= self.cal[-1]]
        return [replace(x, info={"w": w / gl.RISK_FRAC, "stream": name}) for x in self._new[key]]

    def b3(self, basis, slip, k=1.14):
        return self.trades(basis, slip, k)

    def run5(self, basis, slip, capital, add=(), k=1.14, kscale=1.0, caps=None):
        """B3(k) + add=[(name,w)] 依次追加末尾；kscale 再整体缩放（含 add）。"""
        tr = self.b3(basis, slip, k) + [x for n, w in add for x in self.new_trades(n, basis, slip, w)]
        if kscale != 1.0:
            tr = [SK._scaled(x, kscale) for x in tr]
        caps = strategy.TAIL_CAP["B4"] if caps is None else caps
        eq, done, cut = tail.portfolio_tail(tr, self.cal, gl.RISK_FRAC, capital, self.spot, self.sym5,
                                            strategy.TAIL_SCEN, caps)
        return eq.with_columns(pl.col("equity") / capital), done, cut
