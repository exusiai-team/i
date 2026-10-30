"""#41 R36：周五卖 IWM 下周五到期的 put 价差、周二收盘提前买回，对照周五→周二到期持有到期（iwm_fri2）。
每个周五按 VS15 的选腿规则（WeekdaySpreads._pick，Δ0.25、宽 2%）开 1 组，不看门槛、不受预算：
  F5X2  到期 = 开仓后第 5 个交易日（下周五），周二收盘按 EOD 对手价买回整组（另报按中间价买回）；
  F5X1  同上，周一收盘买回；
  F5    同一组持有到下周五到期（对照）；
  F2    到期 = 周二（2024-04-19 起才有），持有到期按标的收盘价内在价值结算（与 r32 相同）。
那天 13:30 没有分钟报价（IWM 分钟 2021-06 起）就改到收盘按 EOD 开。费用开平各 2 × $0.65。
损益拆成方向（开仓 → 周五收盘 → 周一收盘 → 平仓，逐段 Δ × 平价远期变动）与残差。全部真实报价。
在 IB2/ 下运行：python -B sellput/explore/r36/early_exit.py"""
import math
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "sellput" / "explore" / "r32"))

from vrp_decay import forward, spread_delta, years  # noqa: E402
from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.fill import executable_net  # noqa: E402
from scripts.engine.contract import Leg  # noqa: E402
from scripts.engine.market import MarketView  # noqa: E402
from scripts.plugin import registry  # noqa: E402
from scripts.plugin.weekday import ENTRY, normal_gap  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
FEE = 2 * spec.FEE_PER_CONTRACT


def one(market, st, cal, i, h, hold, delta=0.25, width=0.02):
    d, sym = cal[i], "IWM"
    E, X = cal[i + h], cal[i + hold]
    if (E - d).days > normal_gap(4, h) or (X - d).days > normal_gap(4, hold) or E > spec.DATA_END:
        return None
    gday, at = cal[i - 1], ENTRY[sym]
    st.reset()
    pick = st._pick(MarketView(market, datetime.combine(d, at)), sym, E, delta, width, at, gday)
    late = pick == "defer"
    if late:
        at = None
        st.reset()
        pick = st._pick(MarketView(market, datetime.combine(d, spec.MARKET_CLOSE)), sym, E, delta, width, None, d)
    if pick is None or pick == "defer":
        return None
    legs, net = pick
    credit, cs = -net, [x.contract for x in legs]
    if X == E:
        settle = market.close(sym, E)
        if settle is None:
            return None
        cost = -sum(x.ratio * x.contract.intrinsic(settle) for x in legs)
        cost_mid, F_end, fees = cost, settle, FEE
    else:
        b, a = market.quotes(cs, X, None)
        if not (np.all(np.isfinite(b)) and np.all(np.isfinite(a))):
            return None
        cost = float(executable_net(tuple(Leg(x.contract, -x.ratio) for x in legs), b, a))
        cost_mid = float(sum(-x.ratio * (bb + aa) / 2 for x, bb, aa in zip(legs, b, a)))
        F_end, fees = forward(market, sym, X, None, E), 2 * FEE
    pnl = (credit - cost) * spec.MULTIPLIER - fees
    marks = [(d, at)] + [(x, None) for x in cal[i:i + hold] if not (x == d and at is None)]
    direction, ok = 0.0, True
    for k, (d0, m0) in enumerate(marks):
        b, a = market.quotes(cs, d0, m0)
        F0 = forward(market, sym, d0, m0, E)
        F1 = forward(market, sym, *marks[k + 1], E) if k + 1 < len(marks) else F_end
        if not (np.all(np.isfinite(b)) and np.all(np.isfinite(a)) and np.isfinite(F0) and np.isfinite(F1)):
            ok = False
            continue
        dl = spread_delta(legs, b, a, F0, years(datetime.combine(d0, m0 or spec.MARKET_CLOSE), E))
        if np.isfinite(dl):
            direction += dl * (F1 - F0) * spec.MULTIPLIER
    w = abs(legs[0].contract.strike - legs[1].contract.strike) * spec.MULTIPLIER
    F0 = forward(market, sym, d, at, E)
    return {"opened": d, "expiration": E, "exit": X, "late": late, "sample": "IS" if d <= spec.IS_END else "OOS",
            "otm": 1 - legs[0].contract.strike / F0, "credit": credit * 100, "width": w, "pnl": pnl,
            "pnl_mid": (credit - cost_mid) * 100 - fees, "direction": direction, "residual": pnl - direction,
            "complete": ok}


def main():
    OUT.mkdir(exist_ok=True)
    pl.Config.set_tbl_rows(60)
    pl.Config.set_tbl_cols(16)
    pl.Config.set_tbl_width_chars(240)
    st = registry.get("VS15")
    market = load_market([st])
    cal = market.days()
    frames = []
    for name, h, hold in (("F5X2", 5, 2), ("F2", 2, 2), ("F5X1", 5, 1), ("F5", 5, 5)):
        rows = [r for i, d in enumerate(cal) if d.weekday() == 4 and i > 0 and i + h < len(cal)
                and (r := one(market, st, cal, i, h, hold)) is not None]
        f = pl.DataFrame(rows).with_columns(pl.lit(name).alias("s"))
        f.write_csv(OUT / f"{name}.csv")
        frames.append(f)
    f = pl.concat(frames).with_columns(
        era=pl.when(pl.col("opened") >= pl.date(2024, 4, 19)).then(pl.lit("2024-04+")).otherwise(pl.lit("<2024-04")),
        yr=pl.col("opened").dt.year())
    agg = [pl.len().alias("n"), pl.col("otm").mean().round(4).alias("otm"), (pl.col("credit") / pl.col("width")).mean().round(3).alias("cw"),
           (pl.col("pnl") / pl.col("width")).mean().round(4).alias("pnl/w"), (pl.col("pnl_mid") / pl.col("width")).mean().round(4).alias("pnl_mid/w"),
           (pl.col("residual") / pl.col("width")).mean().round(4).alias("res/w"), (pl.col("direction") / pl.col("width")).mean().round(4).alias("dir/w"),
           ((pl.col("residual") / pl.col("width")).mean() / (pl.col("residual") / pl.col("width")).std() * math.sqrt(52)).round(2).alias("res_sh"),
           (pl.col("pnl") / pl.col("width")).min().round(3).alias("worst/w"), (pl.col("pnl") > 0).mean().round(2).alias("win")]
    print("== 按段（IS / OOS）× 挂牌前后")
    print(f.group_by("s", "era", "sample").agg(agg).sort("era", "sample", "s"))
    print("== 按年")
    print(f.group_by("s", "yr").agg(agg).sort("yr", "s"))
    both = f.filter(pl.col("s").is_in(["F5X2", "F2"])).pivot(on="s", index="opened", values="pnl").drop_nulls()
    print("== 同一周两者都开（2024-04+）：周损益相关", round(float(np.corrcoef(both["F5X2"], both["F2"])[0, 1]), 3), "周数", both.height)


if __name__ == "__main__":
    main()
