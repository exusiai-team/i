"""#41 第26轮诊断：持有 ≥ 2 天的流，在到期前一交易日收盘（"到期前夜"）按对手价整组平掉，逐笔会差多少。
每笔给出：前夜收盘短腿离标的收盘的距离（%）与按该到期平值隐含波动折成的一天 σ 倍数 z，前夜平仓的盈亏与实际盈亏。
只读，不改策略；用来决定要不要登记"到期前夜按 σ 距离平仓"的变体。

用法（IB2/ 下）：python -B sellput/explore/r26/eve.py [变体名，默认 VS15]  → out/eve_<变体>.parquet
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from anatomy import OUT, atm_iv, parse_legs  # noqa: E402
from scripts import spec  # noqa: E402
from scripts.__main__ import CACHE, load_market  # noqa: E402
from scripts.engine.contract import OptionContract  # noqa: E402
from scripts.plugin import registry  # noqa: E402


def main(name="VS15"):
    st = registry.get(name)
    t = pl.read_parquet(CACHE / f"{name}_FULL_25000" / "trades.parquet")
    m = load_market([st])
    rows = []
    for r in t.iter_rows(named=True):
        u, E, Ks, Kl = parse_legs(r["legs"])
        if u == "RUTW":
            continue
        d0 = r["opened"].date()
        days = m.days(d0, E)
        if len(days) < 3:                     # 持有 1 天的流：前夜就是开仓当天
            continue
        eve = days[-2]
        if r["closed"].date() < eve or (r["closed"].date() == eve and r["exit"] in ("stop", "tp")):
            continue                          # 前夜收盘前已经平了
        c = [OptionContract(u, E, Ks, "P"), OptionContract(u, E, Kl, "P")]
        bid, ask = m.quotes(c, eve, None)
        cost = float(ask[0] - bid[1])        # 买回短腿按 ask、卖出长腿按 bid
        S = m.close(u, eve)
        irx = (m.close("^IRX", eve) or 4.0) / 100
        got, T = atm_iv(m, u, eve, None, E, irx)
        iv = got[1] if got else None
        z = math.log(S / Ks) / (iv * math.sqrt(1 / 252)) if (iv and S) else None
        credit = -r["open_net"]
        # 开仓 + 平仓各两腿的佣金
        pnl_eve = ((credit - cost) * spec.MULTIPLIER - 4 * spec.FEE_PER_CONTRACT) * r["qty"] if np.isfinite(cost) else None
        rows.append(dict(id=r["id"], tag=r["tag"], d0=d0, eve=eve, E=E, qty=r["qty"], pnl=r["pnl"], pnl_eve=pnl_eve,
                         dist=S / Ks - 1, iv=iv, z=z, cost=cost, credit=credit, width=Ks - Kl, exit=r["exit"]))
    df = pl.DataFrame(rows)
    df.write_parquet(OUT / f"eve_{name}.parquet")
    print(df.height, "rows")


if __name__ == "__main__":
    main(*sys.argv[1:])
