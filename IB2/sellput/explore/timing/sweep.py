"""专题二·择时 第 1 步：IWMWG60 只换开仓时刻（两条流同一时刻），其余全不动，在现行 IB2/scripts 框架上逐个完整回测（只研究，变体不进 strategy/、不登记）。

限价单照现行：中间价 + 0.5 × 半个对手价差，挂 29 分钟（13:30 → 13:59 的同样长度），没成交不补单。
做法：临时改 weekday.ENTRY["IWM"] / LIMIT_TILL["IWM"]（模块常量，needs() 也从它取），每个时刻各自 load_market（分钟快照按时刻缓存）。
IWMWG60 挂牌（2024-04-23）前不开仓，FULL 实际就是挂牌起约 2.4 年。
输出 sellput/explore/timing/out/sweep.parquet（每时刻一行指标）、out/trades_<HHMM>.parquet（逐笔，给第 2 步逐周对比）。

在 IB2/ 下运行：python -B sellput/explore/timing/sweep.py [HHMM ...]"""
import os
import sys
import time as _t
from dataclasses import replace
from datetime import datetime, time, timedelta
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "sellput" / "explore" / "legs"))

from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.plugin import weekday  # noqa: E402
from strategy.iwmw import IWMW  # noqa: E402
from full import seg  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
TIMES = tuple(f"{h:02d}{m:02d}" for h in range(10, 16) for m in range(0, 60, 10) if (h, m) <= (15, 30))
HOLD = timedelta(minutes=29)
MKT = os.environ.get("TIMING_MKT") == "1"      # 1 = 开仓改市价单（去掉限价成交与否的随机性），产出加 _mkt
SUF = "_mkt" if MKT else ""


def at(s: str) -> time:
    return time(int(s[:2]), int(s[2:]))


def one(hhmm: str) -> dict:
    t = at(hhmm)
    weekday.ENTRY["IWM"] = t
    weekday.LIMIT_TILL["IWM"] = min((datetime.combine(spec.S0, t) + HOLD).time(), time(15, 59))
    st = IWMW("IWMWG60")
    if MKT:
        st = type("Mkt", (IWMW,), {"VARIANTS": {"IWMWG60": replace(IWMW.VARIANTS["IWMWG60"], entry=None)}})("IWMWG60")
    market = load_market([st])
    res = backtest(st, market, spec.CAPITAL, (spec.S0, spec.DATA_END))
    res.trades.write_parquet(OUT / f"trades{SUF}_{hhmm}.parquet")
    row = dict(t=hhmm, n=res.trades.height,
               unfilled=sum(e["kind"] == "limit_unfilled" for e in res.events.iter_rows(named=True)))
    for k, (a, b) in {"full": (spec.S0, spec.DATA_END), "is": (spec.S0, spec.IS_END), "oos": spec.OOS}.items():
        for m, v in seg(res.equity, a, b).items():
            row[f"{k}_{m}"] = v
    return row


def main():
    OUT.mkdir(exist_ok=True)
    rows = []
    for h in sys.argv[1:] or TIMES:
        t0 = _t.perf_counter()
        rows.append(one(h))
        r = rows[-1]
        print(f"{h}  full {r['full_cagr']:.1%} / {r['full_mdd']:.1%} / {r['full_calmar']:.2f}  "
              f"oos {r['oos_cagr']:.1%} / {r['oos_mdd']:.1%}  n {r['n']}  未成交 {r['unfilled']}  {_t.perf_counter() - t0:.0f}s", flush=True)
    old = OUT / f"sweep{SUF}.parquet"
    df = pl.DataFrame(rows)
    if old.exists():
        df = pl.concat([pl.read_parquet(old).filter(~pl.col("t").is_in(df["t"].implode())), df], how="diagonal_relaxed")
    df.sort("t").write_parquet(old)
    print("done")


if __name__ == "__main__":
    main()
