"""#41 R31：iwm_fri2 在周一、周二（到期日）盘中按时刻拆衰减，看利润落在上午还是下午。

只读消费 scripts 回测的 trades.parquet 与真实 1 分钟 NBBO，不改策略。每个检查点取截至该分钟最后一个
两腿都有报价的中间价净价（mid_net，收钱为负），相邻检查点之差 × 100 × 张数 = 该时段按中间价的持仓损益。

在 IB2/ 下运行：python -B sellput/explore/r31/decay_clock.py [变体名 ...]
输出：sellput/explore/r31/out/decay_clock_<变体>.csv 与终端汇总。
"""
from __future__ import annotations

import sys
from datetime import time
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "sellput" / "explore" / "r30"))

from anatomy import CACHE, load_market, parse_legs, registry  # noqa: E402
from scripts import spec  # noqa: E402
from scripts.engine.fill import mid_net  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
TAG = "iwm_fri2_d25_w2"
CHECK = (time(9, 31), time(9, 45), time(10, 30), time(11, 30), time(12, 30), time(13, 30), time(14, 30), time(15, 30), time(15, 50))


def marks(market, legs, day):
    """各检查点截至该分钟的最后有效中间价净价；没有就 NaN。"""
    times, bid, ask = market.minute_path([x.contract for x in legs], day, time(9, 30), time(16, 0))
    out = np.full(len(CHECK), np.nan)
    if not times:
        return out
    m = mid_net(legs, bid, ask)
    ok = np.isfinite(m)
    mins = np.array([t.hour * 60 + t.minute for t in times])
    for i, c in enumerate(CHECK):
        sel = np.flatnonzero(ok & (mins <= c.hour * 60 + c.minute))
        if len(sel):
            out[i] = m[sel[-1]]
    return out


def analyse(name: str) -> pl.DataFrame:
    market = load_market([registry.get(name)])
    trades = pl.read_parquet(CACHE / f"{name}_FULL_25000" / "trades.parquet").filter(pl.col("tag") == TAG)
    rows = []
    for t in trades.iter_rows(named=True):
        legs = parse_legs(t["legs"])
        if {x.contract.underlying for x in legs} != {"IWM"}:
            continue
        days = market.days(t["opened"].date(), t["closed"].date())[1:]
        for k, day in enumerate(days):
            v = marks(market, legs, day)
            eod = market.quotes([x.contract for x in legs], day, None)
            close = float(mid_net(legs, *eod))
            seq = np.append(v, close)
            for i in range(len(seq) - 1):
                a, b = seq[i], seq[i + 1]
                rows.append({"id": t["id"], "opened": t["opened"].date(), "day": day,
                             "which": "expiry" if day == t["expiration"] else "mon",
                             "sample": "IS" if t["opened"].date() <= spec.IS_END else "OOS",
                             "seg": f"{CHECK[i]:%H%M}-" + (f"{CHECK[i + 1]:%H%M}" if i + 1 < len(CHECK) else "eod"),
                             "credit": -float(t["open_net"]), "qty": int(t["qty"]), "risk": float(t["risk"]),
                             "amount": (b - a) * spec.MULTIPLIER * t["qty"] if np.isfinite(a) and np.isfinite(b) else None,
                             "per_credit": (b - a) / -float(t["open_net"]) if np.isfinite(a) and np.isfinite(b) else None,
                             "exited": t["closed"].date() == day and t["exit"] != "expiry"})
    return pl.DataFrame(rows)


def main():
    OUT.mkdir(exist_ok=True)
    pl.Config.set_tbl_rows(60)
    pl.Config.set_tbl_width_chars(200)
    for name in sys.argv[1:] or ["VS15"]:
        f = analyse(name)
        f.write_csv(OUT / f"decay_clock_{name}.csv")
        s = (f.group_by("which", "sample", "seg")
             .agg(pl.col("amount").sum().round(0).alias("usd"), pl.col("per_credit").mean().round(4).alias("mean_per_credit"),
                  pl.col("per_credit").median().round(4).alias("median_per_credit"),
                  (pl.col("amount") > 0).mean().round(2).alias("win"), pl.col("amount").is_not_null().sum().alias("n"))
             .sort("which", "sample", "seg", descending=[True, False, False]))
        print(name)
        print(s)


if __name__ == "__main__":
    main()
