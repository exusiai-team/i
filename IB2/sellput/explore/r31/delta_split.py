"""#41 R31：周五卖出的 iwm_fri2 在周一 09:45 → 13:30 的中间价变动，拆成 Δ × 远期变动（方向）与残差（时间价值 + 波动率）。
远期取两个分钟快照里该到期的平价远期，Δ 用 09:45 各腿中间价反推的 IV。按 × 100 × 张数记美元。
在 IB2/ 下运行：python -B sellput/explore/r31/delta_split.py（要 VS15AM 已建好 09:45 分钟快照）"""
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

A, B = time(9, 45), time(13, 30)


def forward(market, day, minute, E):
    arr = market.chain_arrays("IWM", day, minute)
    if arr is None:
        return np.nan
    exp, K, call, b, a = arr
    m = exp == day_number(E)
    return forward_from_cols(K[m], call[m], b[m], a[m], 1.0) if m.any() else np.nan


def main():
    market = load_market([registry.get("VS15AM")])
    trades = pl.read_parquet(CACHE / "VS15_FULL_25000" / "trades.parquet").filter(pl.col("tag") == "iwm_fri2_d25_w2")
    rows = []
    for t in trades.iter_rows(named=True):
        legs = parse_legs(t["legs"])
        if {x.contract.underlying for x in legs} != {"IWM"}:
            continue
        days = market.days(t["opened"].date(), t["closed"].date())
        if len(days) < 3:
            continue
        d, E = days[1], t["expiration"]
        cs = [x.contract for x in legs]
        (b1, a1), (b2, a2) = market.quotes(cs, d, A), market.quotes(cs, d, B)
        m1, m2 = (b1 + a1) / 2, (b2 + a2) / 2
        F1, F2 = forward(market, d, A, E), forward(market, d, B, E)
        if not (np.all(np.isfinite(m1)) and np.all(np.isfinite(m2)) and np.isfinite(F1) and np.isfinite(F2)):
            continue
        T = (datetime.combine(E, spec.MARKET_CLOSE) - datetime.combine(d, A)).total_seconds() / 86400 / 365
        K = np.array([c.strike for c in cs])
        iv = implied_vol(m1, F1, K, T, False)
        r = np.array([x.ratio for x in legs], float)
        dv = float(r @ (m2 - m1))                                   # 持仓损益（mid_net 之差）
        delta = float(r @ put_delta(F1, K, T, iv)) * (F2 - F1)
        k = spec.MULTIPLIER * t["qty"]
        rows.append({"day": d, "sample": "IS" if t["opened"].date() <= spec.IS_END else "OOS", "dF": F2 / F1 - 1,
                     "pnl": dv * k, "delta_part": delta * k, "residual": (dv - delta) * k, "res_per_credit": (dv - delta) / -t["open_net"]})
    f = pl.DataFrame(rows)
    print(f.group_by("sample").agg(pl.len(), pl.col("pnl").sum().round(0), pl.col("delta_part").sum().round(0),
                                   pl.col("residual").sum().round(0), pl.col("res_per_credit").median().round(4).alias("res_med"),
                                   (pl.col("residual") > 0).mean().round(2).alias("res_win"), pl.col("dF").mean().round(5).alias("mean_dF"),
                                   (pl.col("dF") > 0).mean().round(2).alias("up_share")).sort("sample"))
    print(f.with_columns(up=pl.col("dF") > 0).group_by("sample", "up").agg(pl.len(), pl.col("pnl").sum().round(0),
                                                                            pl.col("residual").sum().round(0)).sort("sample", "up"))


if __name__ == "__main__":
    main()
