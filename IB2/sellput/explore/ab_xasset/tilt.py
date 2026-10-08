"""去漂移重抽样（R1 第 3 项，方法与 opt/r1_robust/time_robust.py 第 4 节相同）：A5、C80、B4 在 README 口径（$25k、slip 0.5）下。

按 ISO 周把逐日收益分块；每周两个特征 = IWM 周末涨跌（周一收盘 / 上周五收盘）、周一→周三涨跌。
指数倾斜把这两个特征的加权均值拉回 2000-06 → 2023-05 的长期水平，再按权重有放回抽周（5000 次，种子 0）。
三个档位共用同一组周权重和随机数。输出 out/tilt.csv。
"""
from __future__ import annotations

import sys

import numpy as np
import polars as pl
from scipy.optimize import minimize

import common as C
import feedback as F
import gapfill as GF
import transfer as TR

sys.path.insert(0, str(C.OPT / "r1_robust"))


def curve(label: str):
    lib = TR._lib()
    S = lib.S
    w, tier = {"A5": (dict(S.TIERS["A5"]), "A5"), "B4": (dict(S.TIERS["B4"]), "B4"),
               "C80": ({n: x * 0.80 for n, x in S.TIERS["C"].items()}, "C")}[label]
    import tail
    tr, sym = F.build(w, 0.5, lib.Gates(), False, 99)
    eq, _, _ = tail.portfolio_tail(tr, lib.CAL, 0.1, 25_000, lib.SPOT, sym, S.tail_scen(tier), S.TAIL_CAP.get(tier))
    return eq


def mdd(p):
    return float((p / np.maximum.accumulate(p) - 1).min())


def main():
    iw = C.yf_daily("IWM").sort("date")
    idates, ic = iw["date"].to_list(), iw["adj"].to_numpy()
    byw: dict = {}
    for i, d in enumerate(idates):
        byw.setdefault(d.strftime("%G-%V"), []).append(i)

    def feats(w):
        ii = byw[w]
        wk = ic[ii[0]] / ic[ii[0] - 1] - 1 if ii[0] > 0 else 0.0
        wed = [i for i in ii if idates[i].weekday() <= 2]
        return wk, (ic[wed[-1]] / ic[wed[0]] - 1 if len(wed) > 1 else 0.0)

    curves = {k: curve(k) for k in ("A5", "C80", "B4")}
    e = curves["A5"]
    wks = e["date"].dt.strftime("%G-%V").to_list()[1:]
    order = list(dict.fromkeys(wks))
    X = np.array([feats(w) for w in order])
    lr = np.array([feats(w) for w in byw if "2000-22" < w < "2023-22" and byw[w][0] > 0]).mean(0)
    mu, sd = X.mean(0), X.std(0)
    Z, Tz = (X - mu) / sd, (lr - mu) / sd
    res = minimize(lambda l: np.log(np.exp(Z @ l - (Z @ l).max()).sum()) + (Z @ l).max() - l @ Tz, np.zeros(2), method="BFGS")
    pi = np.exp(Z @ res.x - (Z @ res.x).max())
    pi /= pi.sum()
    k = len(order)
    yrs = (e["date"][-1] - e["date"][0]).days / 365.25
    rows = []
    for label, eq in curves.items():
        v = eq["equity"].to_numpy()
        r = v[1:] / v[:-1] - 1
        blocks = {w: [] for w in order}
        for w, x in zip(wks, r):
            blocks[w].append(x)
        Bk = [np.array(blocks[w]) for w in order]
        for kind, p in (("plain", None), ("tilted", pi)):
            rng = np.random.default_rng(0)
            c, d = [], []
            for _ in range(5000):
                idx = rng.integers(0, k, k) if p is None else rng.choice(k, k, p=p)
                path = np.cumprod(1 + np.concatenate([Bk[i] for i in idx]))
                c.append(path[-1] ** (1 / yrs) - 1)
                d.append(mdd(path))
            c, d = np.array(c), np.array(d)
            rows.append(dict(tier=label, kind=kind, cagr_p5=np.percentile(c, 5), cagr_p50=np.median(c),
                             cagr_p95=np.percentile(c, 95), dd_p50=np.median(d), dd_p5=np.percentile(d, 5)))
    df = pl.DataFrame(rows)
    df.write_csv(C.OUT / "tilt.csv")
    print(f"有效样本 {1 / np.sum(pi ** 2):.0f}/{k}；长期目标 周末 {lr[0]:.3%} 周一→周三 {lr[1]:.3%}")
    print(df.with_columns(pl.col(c).round(3) for c in df.columns if c not in ("tier", "kind")))


if __name__ == "__main__":
    main()
