"""#41 R37：每单位"实际卡住的尾部预算"收到多少——按结构（Δ、宽度）比，只研究、不加变体。

记录 75 用"残差 ÷ 宽度"比各流的单位溢价；那是把宽度当成尾部预算。但 iwm_fri2 的张数 99% 卡在尾部预算，
卡住它的是分级上限下的某个小跌情景（记录 79：(4%, 2%) 64 次、(3%, 3%) 32 次），每组占的预算 =
max_k（情景 k 下每组到期亏损 ÷ 情景 k 的上限）。宽度变窄或短腿更近，亏满宽度的跌幅更小、落在上限更低的情景里，
所以同样一份预算买到的组数不按宽度反比变。这里按真实的卡点算：

  b = max_k  −payoff(参考价 × (1 − 跌幅_k)) × 乘数 ÷ cap_k        （cap_k = weekday.cap_table(0.5)，c 对各结构同比例，不影响比较）
  该结构独占预算时的权益收益 = 每组损益 ÷ b

每个开仓日都按 VS15 的选腿规则（WeekdaySpreads._pick）在开仓分钟开 1 组，不看门槛、不受预算、不受在场上限；
持有到期按标的到期日收盘价的内在价值结算（不模拟到期买回短腿），开仓费 2 × $0.65。
另报：按限价开仓（中间价 + 0.5 × 半个对手价差，假设成交，M5 的价）；h = 2 的流在中间那个收盘按对手价 ≥ 4 × 权利金就平（S3）。
方向 / 残差的拆法同 r32（逐段 Δ × 平价远期变动）。全部真实报价与真实收盘价。

在 IB2/ 下运行：python -B sellput/explore/r37/budget_unit.py
输出：sellput/explore/r37/out/bu_<结构>.csv（逐笔）与终端汇总。"""
import math
import sys
from datetime import date, datetime
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "sellput" / "explore" / "r32"))

from vrp_decay import forward, spread_delta, years  # noqa: E402
from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.contract import Leg  # noqa: E402
from scripts.engine.fill import executable_net  # noqa: E402
from scripts.engine.market import MarketView  # noqa: E402
from scripts.plugin import registry  # noqa: E402
from scripts.plugin.weekday import ENTRY, TAIL_SCEN, cap_table, entry_limit, normal_gap  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
FEE = 2 * spec.FEE_PER_CONTRACT
CAPS = cap_table(0.5)
IWM_TUE = date(2024, 4, 19)            # IWM 周二到期挂牌后的第一个周五
# (名字, 标的, 开仓星期几, h, Δ, 宽度, 起点)
FLOWS = [(f"iwm_fri2_d{round(d * 100)}_w{w:g}", "IWM", 4, 2, d, w / 100, IWM_TUE)
         for d in (0.20, 0.25, 0.30) for w in (1, 1.5, 2)]
FLOWS += [(f"iwm_mon1_d25_w{w:g}", "IWM", 0, 1, 0.25, w / 100, date(2024, 4, 22)) for w in (1, 2)]
FLOWS += [(f"spy_fri2_d15_w{w:g}", "SPY", 4, 2, 0.15, w / 100, date(2022, 11, 1)) for w in (1, 2)]


def budget(legs, ref: float, sym: str) -> tuple[float, int]:
    """(每组占的预算 $, 卡住的情景序号)：max_k 情景 k 下到期亏损 ÷ cap_k。"""
    best, arg = 0.0, -1
    for k, ((di, ds), c) in enumerate(zip(TAIL_SCEN, CAPS)):
        px = ref * (1 - (ds if sym == "SPY" else di))
        loss = -sum(x.ratio * x.contract.intrinsic(px) for x in legs) * spec.MULTIPLIER
        if loss / c > best:
            best, arg = loss / c, k
    return best, arg


def one(market, st, cal, i, sym, wd, h, delta, width):
    d, at = cal[i], ENTRY[sym]
    E = cal[i + h]
    if (E - d).days > normal_gap(wd, h) or E > spec.DATA_END:
        return None
    st.reset()
    v = MarketView(market, datetime.combine(d, at))
    pick = st._pick(v, sym, E, delta, width, at, cal[i - 1])
    if pick is None or pick == "defer":
        return None
    legs, net = pick
    cs = [x.contract for x in legs]
    b0, a0 = market.quotes(cs, d, at)
    lim = entry_limit(legs, b0, a0, 0.5)
    settle = market.close(sym, E)
    F0 = forward(market, sym, d, at, E)
    if settle is None or lim is None or not np.isfinite(F0):
        return None
    credit, credit_lim = -net, -lim
    payoff = sum(x.ratio * x.contract.intrinsic(settle) for x in legs)
    pnl = (credit + payoff) * spec.MULTIPLIER - FEE
    pnl_lim = (credit_lim + payoff) * spec.MULTIPLIER - FEE
    pnl_s3 = pnl
    if h == 2:                                               # S3：中间那个收盘按对手价 ≥ 4 × 权利金就整组平
        bm, am = market.quotes(cs, cal[i + 1], None)
        if np.all(np.isfinite(bm)) and np.all(np.isfinite(am)):
            cost = float(executable_net(tuple(Leg(x.contract, -x.ratio) for x in legs), bm, am))
            if np.isfinite(cost) and cost >= 4 * credit:
                pnl_s3 = (credit - cost) * spec.MULTIPLIER - 2 * FEE
    marks = [(d, at)] + [(x, None) for x in cal[i:i + h]]
    direction = 0.0
    for k, (d0, m0) in enumerate(marks):
        b, a = market.quotes(cs, d0, m0)
        Fa = forward(market, sym, d0, m0, E)
        Fb = forward(market, sym, *marks[k + 1], E) if k + 1 < len(marks) else settle
        if not (np.all(np.isfinite(b)) and np.all(np.isfinite(a)) and np.isfinite(Fa) and np.isfinite(Fb)):
            continue
        dl = spread_delta(legs, b, a, Fa, years(datetime.combine(d0, m0 or spec.MARKET_CLOSE), E))
        if np.isfinite(dl):
            direction += dl * (Fb - Fa) * spec.MULTIPLIER
    bud, k = budget(legs, F0, sym)
    w = abs(legs[0].contract.strike - legs[1].contract.strike)
    return {"opened": d, "expiration": E, "sample": "IS" if d <= spec.IS_END else "OOS",
            "otm": 1 - legs[0].contract.strike / F0, "width_pct": w / F0, "credit": credit * 100, "credit_lim": credit_lim * 100,
            "width": w * 100, "budget": bud, "bind": f"{TAIL_SCEN[k][0]:g}/{TAIL_SCEN[k][1]:g}", "pnl": pnl, "pnl_lim": pnl_lim,
            "pnl_s3": pnl_s3, "direction": direction, "residual": pnl - direction, "move": settle / F0 - 1}


def main():
    OUT.mkdir(exist_ok=True)
    pl.Config.set_tbl_rows(80)
    pl.Config.set_tbl_cols(20)
    pl.Config.set_tbl_width_chars(260)
    st = registry.get("VS15")
    market = load_market([st])
    cal = market.days()
    frames = []
    for name, sym, wd, h, delta, width, start in FLOWS:
        rows = [r for i, d in enumerate(cal) if d.weekday() == wd and d >= start and 0 < i and i + h < len(cal)
                and (r := one(market, st, cal, i, sym, wd, h, delta, width)) is not None]
        f = pl.DataFrame(rows).with_columns(pl.lit(name).alias("s"))
        f.write_csv(OUT / f"bu_{name}.csv")
        frames.append(f)
        print(name, f.height, flush=True)
    f = pl.concat(frames)
    per = lambda c: (pl.col(c) / pl.col("budget"))                                  # noqa: E731  该结构独占预算时的权益收益
    agg = [pl.len().alias("n"), pl.col("otm").mean().round(4).alias("otm"), pl.col("width_pct").mean().round(4).alias("w%"),
           (pl.col("credit") / pl.col("width")).mean().round(3).alias("cw"),
           (pl.col("width") / pl.col("budget")).mean().round(3).alias("w/b"),
           (per("pnl").mean() * 100).round(3).alias("pnl/b%"), (per("pnl_lim").mean() * 100).round(3).alias("lim/b%"),
           (per("pnl_s3").mean() * 100).round(3).alias("s3/b%"), (per("residual").mean() * 100).round(3).alias("res/b%"),
           (per("direction").mean() * 100).round(3).alias("dir/b%"),
           (per("pnl").mean() / per("pnl").std() * math.sqrt(52)).round(2).alias("sh"),
           (per("pnl").min() * 100).round(2).alias("worst/b%"), (pl.col("pnl") > 0).mean().round(2).alias("win")]
    print("== 按结构 × 段：每组损益 ÷ 每组占的预算（= 独占预算时的权益收益，%/笔）")
    print(f.group_by("s", "sample").agg(agg).sort("sample", "s"))
    print("== 卡住的情景（次数）")
    print(f.group_by("s", "bind").len().pivot(on="bind", index="s", values="len").sort("s"))
    both = f.filter(pl.col("s").str.starts_with("iwm_fri2")).with_columns(r=per("pnl") * 100)
    piv = both.pivot(on="s", index="opened", values="r").drop_nulls()
    base = "iwm_fri2_d25_w2"
    print(f"== 同一周与 {base} 的差（%/笔），配对 t；按年")
    for c in [x for x in piv.columns if x.startswith("iwm_fri2") and x != base]:
        dlt = piv.with_columns(dd=pl.col(c) - pl.col(base), yr=pl.col("opened").dt.year())
        dd = dlt["dd"].to_numpy()
        yrs = dlt.group_by("yr").agg(pl.col("dd").mean().round(3)).sort("yr")
        print(f"  {c}: 平均 {dd.mean():+.3f}  t {dd.mean() / dd.std(ddof=1) * math.sqrt(len(dd)):+.2f}  n {len(dd)}  按年 "
              + " ".join(f"{y}:{m:+.2f}" for y, m in yrs.iter_rows()))


if __name__ == "__main__":
    main()
