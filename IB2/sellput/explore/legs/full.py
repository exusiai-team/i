"""IWMWG60 选腿重做：在现行 IB2/scripts 框架上逐格完整回测（只研究，变体不进 strategy/、不登记）。

每格 = IWMWG60 只换一条流的 Δ / 宽度，其余（RV60 门槛、尾部预算 c = 0.5、M5 限价、S3、15:50 买回短腿、比例与额度顺序）全不动：
  fri2  换 iwm_fri2 的 (Δ, 宽)，iwm_mon1 固定 Δ0.25 / 宽 2%
  mon1  换 iwm_mon1 的 (Δ, 宽)，iwm_fri2 固定
  alt   同 fri2，另给挂牌前替身流（Tier.alt：同 Δ / 宽的周五 → 周一），窗口 2022-01-03 起（看 2022 熊市）
流在这里临时注册进 weekday.STREAMS（名字同现有规则 iwm_<星期><h>_d<Δ>_w<宽>），不改 plugin。
指标：FULL 回测 $25k 的年化 / 回撤 / Calmar / Sharpe；挂牌起（2024-04-19 →）、IS、OOS 按同一条净值切段算（挂牌前净值不动，切段等于从 $25k 起）；
同跌 3% / 12%（IS，evaluate.stress.same_drop）；成交笔数。

在 IB2/ 下运行：python -B sellput/explore/legs/full.py [fri2|mon1|alt ...]   输出 sellput/explore/legs/out/full_<组>.parquet"""
import math
import sys
import time
from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))

from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.evaluate.stress import same_drop  # noqa: E402
from scripts.plugin.weekday import STREAMS, Stream  # noqa: E402
from strategy.iwmw import IWMW, VARIANTS  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
DELTAS = (0.10, 0.15, 0.20, 0.25, 0.30, 0.35, 0.40, 0.50)
WIDTHS = (0.01, 0.015, 0.02, 0.03, 0.04, 0.06)
BASE = VARIANTS["IWMWG60"]
FRI, MON = "iwm_fri2_d25_w2", "iwm_mon1_d25_w2"
LISTED = date(2024, 4, 19)
ALT_START = date(2022, 1, 3)
SPLIT = date(2026, 8, 28)


def sname(wd: str, h: int, d: float, w: float) -> str:
    return f"iwm_{wd}{h}_d{round(d * 100)}_w{w * 100:g}"


def stream(wd: str, h: int, d: float, w: float) -> str:
    n = sname(wd, h, d, w)
    if n not in STREAMS:
        STREAMS[n] = Stream(n, "IWM", 4 if wd == "fri" else 0, h, d, w, None, 2.0)
    return n


def tier(group: str, d: float, w: float):
    if group == "mon1":
        new = stream("mon", 1, d, w)
        return replace(BASE, weights={(new if n == MON else n): x for n, x in BASE.weights.items()})
    new = stream("fri", 2, d, w)
    t = replace(BASE, weights={(new if n == FRI else n): x for n, x in BASE.weights.items()})
    return replace(t, alt={new: stream("fri", 1, d, w)}) if group == "alt" else t


def seg(eq: pl.DataFrame, a: date, b: date, cap: float = spec.CAPITAL) -> dict:
    """净值切段 [a, b]：段前一日的净值作起点。"""
    before = eq.filter(pl.col("date") < a)
    v0 = float(before["equity"][-1]) if before.height else cap
    e = eq.filter((pl.col("date") >= a) & (pl.col("date") <= b))
    v = np.concatenate([[v0], e["equity"].to_numpy()])
    r = v[1:] / v[:-1] - 1
    yrs = ((e["date"][-1] - e["date"][0]).days + 1) / spec.YEAR_DAYS
    cagr = (v[-1] / v0) ** (1 / yrs) - 1
    dd = float(np.min(v / np.maximum.accumulate(v) - 1))
    sh = float(np.mean(r) / np.std(r, ddof=1) * math.sqrt(spec.ANN_DAYS)) if np.std(r) > 0 else float("nan")
    return dict(cagr=cagr, mdd=dd, calmar=cagr / -dd if dd < 0 else float("nan"), sharpe=sh)


def one(market, group: str, d: float, w: float) -> dict:
    name = f"{group}_d{round(d * 100)}_w{w * 100:g}"
    t = tier(group, d, w)
    st = type("Leg", (IWMW,), {"VARIANTS": {name: t}})(name)
    a = ALT_START if group == "alt" else spec.S0
    res = backtest(st, market, spec.CAPITAL, (a, spec.DATA_END))
    eq = res.equity
    row = dict(group=group, delta=d, width=w, n=res.trades.height)
    for k, (x, y) in {"full": (a, spec.DATA_END), "listed": (LISTED, spec.DATA_END),
                      "is": (max(a, spec.S0), spec.IS_END), "oos": spec.OOS}.items():
        for m, v in seg(eq, x, y).items():
            row[f"{k}_{m}"] = v
    # 2026-08-28 周五：限价单成交与否在格子间随机分叉（现行格没成交），是邻格回撤的主因。
    # adj_* = 从净值里扣掉那笔（平仓日起整段减去其损益，近似：之后的张数不重算）
    hit = res.trades.filter(pl.col("opened").cast(pl.Date) == SPLIT)
    pnl = float(hit["pnl"].sum()) if hit.height else 0.0
    row["f0828"] = pnl if hit.height else None
    if hit.height:
        cut = hit["closed"].cast(pl.Date).max()
        eq = eq.with_columns(pl.when(pl.col("date") >= cut).then(pl.col("equity") - pnl).otherwise(pl.col("equity")).alias("equity"))
    for k, (x, y) in {"adj_full": (a, spec.DATA_END), "adj_listed": (LISTED, spec.DATA_END)}.items():
        for m, v in seg(eq, x, y).items():
            row[f"{k}_{m}"] = v
    if group != "alt":
        sd = same_drop(res, market.close, window=spec.WINDOWS["IS"])
        row |= {"drop3": sd.get(0.03), "drop12": sd.get(0.12)}
    else:
        y22 = seg(eq, date(2022, 1, 3), date(2022, 12, 30))
        row |= {"y2022_cagr": y22["cagr"], "y2022_mdd": y22["mdd"]}
    return row


def main():
    OUT.mkdir(exist_ok=True)
    groups = sys.argv[1:] or ["fri2", "mon1", "alt"]
    probe = IWMW("IWMWG60")
    market = load_market([probe])
    for g in groups:
        rows, t0 = [], time.perf_counter()
        for d in DELTAS:
            for w in WIDTHS:
                rows.append(one(market, g, d, w))
                r = rows[-1]
                print(f"{g} d{d} w{w}  listed {r['listed_cagr']:.1%} / {r['listed_mdd']:.1%}  n {r['n']}  "
                      f"{time.perf_counter() - t0:.0f}s", flush=True)
        pl.DataFrame(rows).write_parquet(OUT / f"full_{g}.parquet")
    print("done")


if __name__ == "__main__":
    main()
