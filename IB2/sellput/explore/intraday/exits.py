"""按档出场（strategy.STOP_BY_TIER）接进 L 口径的账户层回测。

L 的成交表（s12_resel.table() 的 IWM 13:30、l_spy1550.table() 的 SPY 15:50）按流的几何 (wd, H, Δ, 宽) 索引，
出场是建表时写死的现行规则（止盈 + 收盘 2 倍停损），不知道档。STOP_BY_TIER 改了出场的档，在评估该档前要先换表：
  hook(LS)  包住 u_long_select 的 cur_spec：每次 cur_spec(tier) 时，把 tier 有改动的流的成交换成按 strategy.stream_of(tier, 流)
            的出场（止盈 ct_tp、收盘停损 cs_stop、VIX 停损 vx_T，取最早触发）重算的成交，其余流恢复原表。
            eval_job、tail_job、s26 的 full_eq / tail_is 都先调 cur_spec(tier) 再 U.run，所以单进程顺序跑时口径自动对上。
重算用 e9_stops 的分钟路径（out/e9_paths.pkl，先 `e9_stops.py paths`），只覆盖有路径的开仓日；其余日子（IWM 2021-10-15 前、RUTW 补位）保持原表。
现行档没有改动时，换表是空操作；VS15 的换表结果与 e9_stops.py acct 的 abs_vx_30 逐位相同（见 main 的核对）。
不进 spawn 子进程（补丁挂在模块上）。
"""
from __future__ import annotations

import e9_stops as E9
import isim as I
import rules as R

_state = {"orig": None, "cache": {}}


def _rule(s):
    fs = [R.make(x) for x in ((f"ct_{s.tp:g}" if s.tp is not None else None), (f"cs_{s.stop:g}" if s.stop is not None else None)) if x]
    if s.vix_stop is not None:
        fs.append(E9.vix_rule(float(s.vix_stop), False))
    if not fs:
        return None
    if len(fs) == 1:
        return fs[0]

    def first(c):
        ks = [k for k in (f(c) for f in fs) if k is not None]
        return min(ks) if ks else None
    return first


def _tables():
    import l_spy1550 as L
    import s12_resel as S12
    return {"IWM": S12.table(), "SPY": L.table()}, (S12, L)


def _rebuilt(tier, n):
    key = (tier, n)
    if key not in _state["cache"]:
        S = I.TR._lib().S
        s = S.stream_of(tier, n)
        rl = _rule(s)
        out = {}
        for slip in (0.5, 1.0):
            m = {}
            for nn, p, F in E9.load():
                if nn == n:
                    y = I.to_trade(p, F, slip, rl)
                    if y is not None:
                        m[p["t0"]] = (y, p["F0"])
            out[slip] = m
        _state["cache"][key] = out
    return _state["cache"][key]


def apply(tier: str | None):
    """把成交表换成 tier 的出场（None 或无改动 = 全部恢复原表）。"""
    S = I.TR._lib().S
    tabs, mods = _tables()
    over = S.STOP_BY_TIER.get(tier, {}) if tier else {}
    if _state["orig"] is None:
        _state["orig"] = {}
        for t_, d in S.STOP_BY_TIER.items():
            for n in d:
                if n not in E9.STREAMS:
                    raise ValueError(f"{t_} 的 {n} 没有 e9_stops 的分钟路径，先把它加进 e9_stops.STREAMS 再建路径")
                sym, wd, H, dl, w, *_r = E9.STREAMS[n]
                for slip in (0.5, 1.0):
                    k = ((wd, H, dl, w), slip)
                    _state["orig"][(sym, k)] = tabs[sym].get(k)
    for (sym, k), v in _state["orig"].items():
        tabs[sym][k] = v
    for n in over:
        sym, wd, H, dl, w, *_r = E9.STREAMS[n]
        new = _rebuilt(tier, n)
        for slip in (0.5, 1.0):
            k = ((wd, H, dl, w), slip)
            tabs[sym][k] = {**(_state["orig"][(sym, k)] or {}), **new[slip]}
    for m in mods:
        m._union.cache_clear()


def original(LS):
    """没挂 hook 的 cur_spec（旧出场对照用：先 apply(None) 再调它）。s15_lbasis 导入时已经挂过 hook，
    所以 e1_account.LS["cur_spec"] 本身可能已是包装后的版本，不能直接当原版用。"""
    f = LS["cur_spec"]
    return getattr(f, "_orig", f)


def hook(LS):
    """包住 LS["cur_spec"] 与 u_long_select 模块全局里的 cur_spec，之后 cur_spec(tier) 会先 apply(tier)。可重复调用。"""
    f = LS["cur_spec"]
    if getattr(f, "_exits_hooked", False):
        return
    if not I.TR._lib().S.STOP_BY_TIER:
        return

    def cur_spec(tier, *a, **k):
        apply(tier if isinstance(tier, str) else None)
        return f(tier, *a, **k)
    cur_spec._exits_hooked = True
    cur_spec._orig = f
    LS["cur_spec"] = cur_spec
    # runpy.run_path 返回的是模块全局的副本：eval_job / tail_job 查的是它们自己的 __globals__，那里也要换
    for g in {id(v.__globals__): v.__globals__ for k in ("eval_job", "tail_job") if callable(v := LS.get(k))}.values():
        g["cur_spec"] = cur_spec


if __name__ == "__main__":
    # 核对：VS15 经 hook 的 $1M 全段，与 e9_stops.py acct 的 abs_vx_30 相同；VS1 与 base 相同
    import os
    os.environ["U_EXEC"] = "L"
    import e1_account as A
    import polars as pl
    A.CAP = 1_000_000
    hook(A.LS)
    ref = pl.read_csv(I.OUT / "e9_acct_1m_vx.csv")
    for tier, var in (("VS15", "abs_vx_30"), ("VS1", "base"), ("VS15", "abs_vx_30")):
        (eq, done, _), _ = A.run(tier, None, (I.C.W.S0, I.C.W.DATA_END))
        c, dd = A.stats(eq)
        r = ref.filter((pl.col("tier") == tier) & (pl.col("var") == var)).row(0, named=True)
        print(tier, var, round(c, 6), round(dd, 6), "参考", round(r["FULL_cagr"], 6), round(r["FULL_dd"], 6),
              "OK" if abs(c - r["FULL_cagr"]) < 1e-12 and abs(dd - r["FULL_dd"]) < 1e-12 else "不同")
