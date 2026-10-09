"""S5 分情境的盘中止损：S3 里止损 / 标的触价只在 2022 熊市（F1 训练段）有用、2023 起处处变差。
这里只在开仓时就知道的"弱势情境"里启用止损，其余持有到期，看能不能保住 2022 的好处又不拖累平静段。

情境（开仓日收盘，事先定，不扫阈值）：
  vix20   开仓日 VIX ≥ 20
  ma50    IWM 收盘 < 50 日均线
  both    两者同时成立
规则：S3 的 sl_2.0、sl_3.0、uz_0.0、uz_-0.005、tE_1400；其余单持有到期（到期日 15:50 按 IBKR 规则）。
流层面同 s3_exit（每笔 1 美元风险，SEL、HOLD、3 折）；输出 out/s5_regime.csv。
用法：THETADATA_TIER=value python -B s5_regime.py
"""
from __future__ import annotations

import multiprocessing as mp

import numpy as np
import polars as pl

import isim as I
import rules as R
import s3_exit as S3

RULES = ("sl_2.0", "sl_3.0", "uz_0.0", "uz_-0.005", "tE_1400")


def regimes() -> dict:
    v = I.iq.data.yf_daily("^VIX")
    vix = dict(zip(v["date"].to_list(), v["close"].to_list()))
    w = I.iq.data.yf_daily("IWM").filter(pl.col("close").is_not_null()).sort("date")
    ma = w.with_columns(pl.col("close").rolling_mean(50).alias("ma"))
    below = {d: (c < m) if m is not None else False for d, c, m in zip(ma["date"].to_list(), ma["close"].to_list(), ma["ma"].to_list())}
    out = {}
    for d in below:
        a, b = (vix.get(d) or 0) >= 20, below[d]
        out[d] = {"vix20": a, "ma50": b, "both": a and b}
    return out


def job(a):
    key, slip = a
    idx, fwd = I.paths("grid")
    ps = idx[(*key, I.DECIDE)]
    days = S3.GATED[key]
    reg = regimes()
    cal = I.L.cal_long()
    rows = []
    for rn in RULES:
        rule = R.make(rn)
        for g in ("vix20", "ma50", "both"):
            tr = []
            for t0, p in sorted(ps.items()):
                if t0 not in days:
                    continue
                on = reg.get(t0, {}).get(g, False)
                y = I.to_trade(p, fwd[(p["t0"], p["E"], p["mi0"])]["F"], slip, rule if on else None)
                if y is not None:
                    tr.append(y)
            for s, (a_, z) in S3.SEGS.items():
                m = S3.seg_metrics(tr, cal, a_, z)
                if m:
                    rows.append(dict(wd=key[0], H=key[1], delta=key[2], width=key[3], rule=rn, regime=g, slip=slip, seg=s,
                                     on_frac=float(np.mean([reg.get(x.t0, {}).get(g, False) for x in tr if a_ <= x.t0 <= z])), **m))
    return rows


def main():
    pl.Config.set_tbl_rows(300); pl.Config.set_tbl_width_chars(250); pl.Config.set_tbl_cols(-1)
    with mp.get_context("spawn").Pool(4, initializer=S3._init) as pool:
        rows = [r for x in pool.imap_unordered(job, [(k, s) for k in S3.TIER_KEYS for s in (0.5, 1.0)]) for r in x]
    df = pl.DataFrame(rows)
    df.write_csv(I.OUT / "s5_regime.csv")
    base = pl.read_csv(I.OUT / "s3_stream.csv").filter(pl.col("rule") == "hold").select(
        "wd", "H", "delta", "width", "slip", "seg", b_ann="ann", b_mdd="mdd", b_mean="mean", b_worst="worst")
    d = df.join(base, on=["wd", "H", "delta", "width", "slip", "seg"])
    print(d.filter(pl.col("slip") == 0.5).group_by("seg", "regime", "rule").agg(
        d_ann=(pl.col("ann") - pl.col("b_ann")).mean().round(4), d_mdd=(pl.col("mdd") - pl.col("b_mdd")).mean().round(4),
        d_mean=(pl.col("mean") - pl.col("b_mean")).mean().round(5), d_worst=(pl.col("worst") - pl.col("b_worst")).mean().round(4),
        on=pl.col("on_frac").mean().round(3)).sort("seg", "regime", "rule"))


if __name__ == "__main__":
    main()
