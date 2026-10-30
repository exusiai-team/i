"""唯一口径 U：把 README 口径、补缺口口径、到期处理口径合成一个，所有档位与候选都按它报数。

为什么只要一个口径：README 口径缺了 IWM 周二到期挂牌前（2024-04 前）的周一→周二 / 周五→周二流，躲过了 2024-02-13；
补缺口口径只报 $100k / $1M；到期处理成本又是另报的。三个数各说一部分，比较时容易挑对自己有利的那个。

U 的定义
  数据      IWM / SPY 真实 EOD 盘口；IWM 周二到期挂牌前，iwm_mon1 / iwm_mon1_w4 / iwm_fri2 用同一指数 RUTW 同参数的真实成交补位
            （gapfill.py 的做法：单独成流、紧跟原流抢额度、尾部情景与 IWM 同跌）。RUTW 一张约等于 10 张 IWM，补位单按 0.1 张取整，
            所以 $25k 也能报，且与 IWM 的取整颗粒度一致。
  日历      FOMC 用补上 2023-06-14 的完整日历（gate_lib 的 patched；events.parquet 漏了这一天）。
  到期      IBKR 规则：现价在两行权价之间或离短腿 < 0.25% 时收盘前按到期日真实收盘盘口买回短腿（expiry_rule.py 的 MIN_0.25%）；
            RUTW 补位单现金结算，零成本。
  账户      $25k 起、整数张、不算利息、上一日权益定仓、在场最大亏损 ≤ 100% 权益。
  主数      $25k、slip 0.5。稳健性条件：slip ∈ {0.5, 1.0} × 资金 ∈ {$25k, $100k, $1M}，共 6 个。
输出 out/unified.csv（每档 6 个条件）。
"""
from __future__ import annotations

import sys
from multiprocessing import Pool

import polars as pl

import common as C
import expiry_rule as ER
import r3_gapaware as R3
import transfer as TR

sys.path.insert(0, str(C.OPT / "r1_robust"))

CONDS = [(s, c) for s in (0.5, 1.0) for c in (25_000, 100_000, 1_000_000)]
EXPIRY = "min_0.0025"
LOT = {"RUTW": 0.1}


def spot():
    if R3._SPOT is None:
        lib = TR._lib()
        R3._SPOT = {**lib.SPOT, "RUTW": {r["date"]: float(r["close"]) for r in C.yf_daily("^RUT").iter_rows(named=True)}}
    return R3._SPOT


_RV: dict | None = None


def rv_prev() -> dict:
    """{t: strategy.rv20(IWM、SPY 到 t 前一交易日为止的收盘)}：V 系（strategy.VOL_SIZE）的定仓输入，不用当天收盘。"""
    global _RV
    if _RV is None:
        S = TR._lib().S
        per = {}
        for sym in ("IWM", "SPY"):
            d = C.yf_daily(sym).sort("date")
            ds, c = d["date"].to_list(), d["close"].to_list()
            per[sym] = {ds[i]: c[i - 21:i] for i in range(21, len(ds))}
        _RV = {t: S.rv20({s: per[s][t] for s in per}) for t in per["IWM"] if t in per["SPY"]}
    return _RV


def vol_size(tier: str):
    """V 系的 size 钩子（当天新单倍数 = strategy.vol_mult），其余档 None。"""
    S = TR._lib().S
    if tier not in getattr(S, "VOL_SIZE", {}):
        return None
    rv = rv_prev()
    return lambda t, eq, peak: S.vol_mult(tier, rv[t]) if t in rv else 1.0


def cap_scale(tier: str):
    """VSC15 / VC2 的 cap_scale 钩子（当天尾部上限倍数 = strategy.cap_mult），其余档 None。"""
    S = TR._lib().S
    if tier not in getattr(S, "CAP_VOL", {}):
        return None
    rv = rv_prev()
    one = (1.0,) * len(S.tail_scen(tier))
    return lambda t: S.cap_mult(tier, rv[t]) if t in rv else one


def run(weights: dict, scen, caps, slip=0.5, capital=25_000, trade_filter=None, expiry=True, gates: dict | None = None,
        cal=None, cash=None, size=None, cap_scale=None, trade_scale=None, priority=None):
    """U 口径的一条权益曲线。trade_filter(trade) → bool 可在定仓前剔除个别开仓（开仓门槛研究用）；
    gates 覆盖 r1_robust.lib.Gates 的字段（如 {"ts_max": None}）；cal 换起止日（默认 lib.CAL 全段）；
    cash(t_prev, t, eq) → 现金利息（美元，记进当日损益；u3_cash.py，缺省不算利息）；
    size(t, eq, peak) → 当天新单的定仓倍数（u_long_select 的 ddbrake / vix 变体，缺省 1）。
    cap_scale(t) → 当天尾部上限逐情景的倍数（R3.portfolio，缺省不变）。
    trade_scale(tr) → 逐笔定仓倍数（R3.portfolio，缺省不变）。
    priority(tr, pay, caps) → 当天新单抢尾部额度的优先级（R3.portfolio，缺省按开仓时点）。
    返回 (逐日权益 / 本金, [(trade, units)], {stream: sym})。"""
    lib = TR._lib()
    tr, sym = R3.build(weights, slip, lib.Gates(basis="patched", **(gates or {})), True)
    if trade_filter is not None:
        tr = [x for x in tr if trade_filter(x)]
    if expiry:
        tr = ER.adjust(tr, sym, slip, EXPIRY)
    eq, done = R3.portfolio(tr, cal or lib.CAL, capital, spot(), sym, scen, caps, LOT, cash, size, cap_scale, trade_scale, priority)
    return eq.with_columns(pl.col("equity") / capital), done, sym


def run_tier(tier: str, slip=0.5, capital=25_000, **kw):
    S = TR._lib().S
    return run(dict(S.TIERS[tier]), S.tail_scen(tier), S.TAIL_CAP.get(tier), slip, capital, **{"size": vol_size(tier), "cap_scale": cap_scale(tier), **kw})


def one(args):
    tier, (slip, cap) = args
    eq, done, _ = run_tier(tier, slip, cap)
    v = eq["equity"].to_numpy()
    r = v[1:] / v[:-1] - 1
    return dict(tier=tier, slip=slip, capital=cap, n=len(done), worst_day=float(r.min()),
                worst_day_date=str(eq["date"][int(r.argmin()) + 1]), **TR._lib().metrics(eq))


def main():
    tiers = list(TR._lib().S.TIERS)
    with Pool(14) as pool:
        rows = pool.map(one, [(t, c) for t in tiers for c in CONDS])
    df = pl.DataFrame(rows)
    df.write_csv(C.OUT / "unified.csv")
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(250)
    main_ = df.filter((pl.col("slip") == 0.5) & (pl.col("capital") == 25_000))
    opp = df.filter((pl.col("slip") == 1.0) & (pl.col("capital") == 25_000)).select("tier", opp_cagr="cagr", opp_dd="dd")
    med = df.group_by("tier").agg(med_cagr=pl.col("cagr").median(), med_dd=pl.col("dd").median(), dd_worst=pl.col("dd").min())
    out = main_.join(opp, on="tier").join(med, on="tier").with_columns(pl.col(pl.Float64).round(4)).sort("calmar", descending=True)
    print(out.select("tier", "cagr", "dd", "calmar", "sharpe", "opp_cagr", "opp_dd", "P0", "DEV", "REP", "REP_dd", "worst_m",
                     "worst_day", "worst_day_date", "med_cagr", "med_dd", "dd_worst"))


if __name__ == "__main__":
    main()
