"""#41 R31：iwm_fri2 整个持有期的损益拆成方向（Δ × 远期变动，逐段重估 Δ）与残差（时间价值 + 波动率 + gamma + 成交成本）。
标记点：开仓（周五 13:30）→ 周五收盘 → 周一 09:45 → 13:30 → 收盘 → 周二 09:45 → 13:30 → 到期收盘（标的收盘价）。
每段 Δ 用段首各腿中间价反推的 IV；最后残差 = 交易表 pnl − Σ 方向，所以两部分严格加总到 pnl。
在 IB2/ 下运行：python -B sellput/explore/r31/full_delta.py [变体 [流名]]（要 09:45 分钟快照已建好）"""
import sys
from datetime import datetime, time
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "sellput" / "explore" / "r30"))

from anatomy import CACHE, load_market, parse_legs, registry  # noqa: E402
from scripts import spec  # noqa: E402
from scripts.engine.market import day_number  # noqa: E402
from scripts.plugin.greeks import forward_from_cols, implied_vol, put_delta  # noqa: E402

MARKS = (time(9, 45), time(13, 30), None)          # 每个持有日的标记点；None = 收盘 EOD


def forward(market, sym, day, minute, E):
    arr = market.chain_arrays(sym, day, minute)
    if arr is None:
        return np.nan
    exp, K, call, b, a = arr
    m = exp == day_number(E)
    return forward_from_cols(K[m], call[m], b[m], a[m], 1.0) if m.any() else np.nan


def delta_of(legs, mid, F, T):
    K = np.array([x.contract.strike for x in legs])
    r = np.array([x.ratio for x in legs], float)
    return float(r @ put_delta(F, K, T, implied_vol(mid, F, K, T, False)))


def main(name="VS15", tag="iwm_fri2_d25_w2"):
    market = load_market([registry.get("VS15AM")])
    trades = pl.read_parquet(CACHE / f"{name}_FULL_25000" / "trades.parquet").filter(pl.col("tag") == tag)
    rows = []
    for t in trades.iter_rows(named=True):
        legs = parse_legs(t["legs"])
        sym = legs[0].contract.underlying
        if {x.contract.underlying for x in legs} != {sym} or sym not in ("IWM", "SPY"):
            continue
        E, cs = t["expiration"], [x.contract for x in legs]
        marks = [(t["opened"].date(), t["opened"].time())]
        for d in market.days(t["opened"].date(), t["closed"].date()):
            for m in MARKS:
                if d == t["opened"].date() and m is not None:
                    continue
                if d == t["closed"].date() and m is None:
                    continue
                marks.append((d, m))
        delta_sum, ok = 0.0, True
        for (d0, m0), (d1, m1) in zip(marks, marks[1:] + [(t["closed"].date(), "end")]):
            b, a = market.quotes(cs, d0, m0)
            mid, F0 = (b + a) / 2, forward(market, sym, d0, m0, E)
            F1 = market.close(sym, d1) if m1 == "end" else forward(market, sym, d1, m1, E)
            if not (np.all(np.isfinite(mid)) and np.isfinite(F0) and F1 is not None and np.isfinite(F1)):
                ok = False
                continue
            t0 = datetime.combine(d0, m0 or spec.MARKET_CLOSE)
            T = max((datetime.combine(E, spec.MARKET_CLOSE) - t0).total_seconds(), 600) / 86400 / 365
            dl = delta_of(legs, mid, F0, T)
            if np.isfinite(dl):
                delta_sum += dl * (F1 - F0)
        k = spec.MULTIPLIER * t["qty"]
        rows.append({"opened": t["opened"].date(), "sample": "IS" if t["opened"].date() <= spec.IS_END else "OOS",
                     "complete": ok, "pnl": t["pnl"], "direction": delta_sum * k, "residual": t["pnl"] - delta_sum * k,
                     "credit_usd": -t["open_net"] * k})
    f = pl.DataFrame(rows)
    out = Path(__file__).resolve().parent / "out"
    out.mkdir(exist_ok=True)
    f.write_csv(out / f"full_delta_{name}_{tag}.csv")
    pl.Config.set_tbl_width_chars(200)
    pl.Config.set_tbl_cols(12)
    print(name, tag)
    print(f.group_by("sample").agg(pl.len(), pl.col("pnl").sum().round(0), pl.col("direction").sum().round(0),
                                   pl.col("residual").sum().round(0), pl.col("credit_usd").sum().round(0)).sort("sample"))
    print(f.group_by("sample").agg(pl.col("complete").mean().round(2),
                                   (pl.col("residual") > 0).mean().round(2).alias("res_win"),
                                   (pl.col("residual").sum() / pl.col("credit_usd").sum()).round(3).alias("res_per_credit"),
                                   pl.col("residual").min().round(0).alias("res_worst"), pl.col("direction").min().round(0).alias("dir_worst"))
          .sort("sample"))
    print(f.with_columns(year=pl.col("opened").dt.year()).group_by("year").agg(pl.len(), pl.col("pnl").sum().round(0),
          pl.col("direction").sum().round(0), pl.col("residual").sum().round(0)).sort("year"))
    print("worst 10 trades:")
    print(f.sort("pnl").head(10))


if __name__ == "__main__":
    main(*sys.argv[1:3])
