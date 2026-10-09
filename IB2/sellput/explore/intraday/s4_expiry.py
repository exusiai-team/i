"""S4 到期日处理：IBKR 规则"现价在两行权价之间或离短腿 < b 时收盘前只买回短腿"，判断 / 成交分钟与带宽 b 的取值。

现行 U：15:50 判断、b = 0.25%（strategy.EXPIRY_BAND）。这里扫 判断分钟 ∈ {15:00, 15:30, 15:45, 15:50, 15:55, 15:58} × b ∈ {0, 0.25%, 0.5%, 1%, 2%}，
每条现行 / 新档 IWM 流（15:50 开仓），每笔按 1 美元风险；切分同 s3_exit（SEL、HOLD、3 折）。
b 越大越少承担盘后穿价（回测按收盘价结算，看不到盘后风险），代价是更常付买回短腿的半价差。
输出 out/s4_expiry.csv。用法：THETADATA_TIER=value python -B s4_expiry.py
"""
from __future__ import annotations

import multiprocessing as mp

import polars as pl

import iq
import isim as I
import s3_exit as S3

DECIDES = ("15:00", "15:30", "15:45", "15:50", "15:55", "15:58")
BANDS = (0.0, 0.0025, 0.005, 0.01, 0.02)


def job(a):
    key, slip = a
    idx, fwd = I.paths("grid")
    ps = idx[(*key, I.DECIDE)]
    days = S3.GATED[key]
    cal = I.L.cal_long()
    rows = []
    for dc in DECIDES:
        for b in BANDS:
            tr = [y for t0, p in sorted(ps.items()) if t0 in days
                  for y in [I.to_trade(p, fwd[(p["t0"], p["E"], p["mi0"])]["F"], slip, None, iq.mi_of(dc), b)] if y is not None]
            bb = sum(x.exit == "i_buyback" for x in tr) / max(len(tr), 1)
            for s, (a_, z) in S3.SEGS.items():
                m = S3.seg_metrics(tr, cal, a_, z)
                if m:
                    rows.append(dict(wd=key[0], H=key[1], delta=key[2], width=key[3], decide=dc, band=b, slip=slip, seg=s,
                                     buyback=bb, **m))
    return rows


def main():
    pl.Config.set_tbl_rows(300); pl.Config.set_tbl_width_chars(250); pl.Config.set_tbl_cols(-1)
    with mp.get_context("spawn").Pool(4, initializer=S3._init) as pool:
        rows = [r for x in pool.imap_unordered(job, [(k, s) for k in S3.TIER_KEYS for s in (0.5, 1.0)]) for r in x]
    df = pl.DataFrame(rows)
    df.write_csv(I.OUT / "s4_expiry.csv")
    base = df.filter((pl.col("decide") == "15:50") & (pl.col("band") == 0.0025)).select(
        "wd", "H", "delta", "width", "slip", "seg", b_mean="mean", b_ann="ann", b_mdd="mdd", b_worst="worst")
    d = df.join(base, on=["wd", "H", "delta", "width", "slip", "seg"])
    print(d.filter(pl.col("seg").is_in(["SEL", "HOLD"]))
          .group_by("seg", "slip", "decide", "band").agg(
              d_mean=(pl.col("mean") - pl.col("b_mean")).mean().round(5), d_ann=(pl.col("ann") - pl.col("b_ann")).mean().round(4),
              d_mdd=(pl.col("mdd") - pl.col("b_mdd")).mean().round(4), d_worst=(pl.col("worst") - pl.col("b_worst")).mean().round(4),
              buyback=pl.col("buyback").mean().round(3))
          .sort("seg", "slip", "decide", "band"))


if __name__ == "__main__":
    main()
