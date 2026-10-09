"""S2 开仓时点：现行与新档用到的 IWM 流，在开仓日不同分钟按当时的链开仓（Δ、宽度不变），持有到期（到期日 15:50 按 IBKR 规则）。

门槛与 U 相同（只在 EOD 版会开的日子开）。注意：VIX ≤ 30、周五期限结构门槛用的是开仓日收盘值，早于收盘开仓时是轻微的未来信息
（门槛很少在边界上），结论只看时点之间的相对差。
1. 流层面（out/s2_stream.csv）：每条流 × 开仓分钟，每笔按 1 美元风险的 SEL / HOLD / 各折指标；同一开仓日与 15:50 的逐笔差（均值、标准误）。
2. 逐档（out/s2_tiers.csv）：6 档的全部 IWM 流都改在某一分钟开仓，IWMI / SEL / HOLD 窗口，slip 0.5，$25k 与 $1M。
用法：THETADATA_TIER=value python -B s2_entry.py
"""
from __future__ import annotations

import multiprocessing as mp

import numpy as np
import polars as pl

import ipaths as P
import iq
import isim as I
import s1_exec as S1
import s3_exit as S3


def stream_job(a):
    key, slip = a
    idx, fwd = I.paths("entry")
    days = S3.GATED[key]
    cal = I.L.cal_long()
    base = {}
    rows = []
    per = {}
    for e in P.ENTRIES:
        mi0 = iq.mi_of(e)
        ps = idx.get((*key, mi0), {})
        tr = {t0: y for t0, p in sorted(ps.items()) if t0 in days
              for y in [I.to_trade(p, fwd[(p["t0"], p["E"], p["mi0"])]["F"], slip)] if y is not None}
        per[e] = tr
    base = per[P.MAIN]
    for e, tr in per.items():
        lst = list(tr.values())
        for s, (a_, z) in S3.SEGS.items():
            m = S3.seg_metrics(lst, cal, a_, z)
            if not m:
                continue
            common = [t for t in tr if t in base and a_ <= t <= z]
            dif = np.array([tr[t].total / tr[t].risk - base[t].total / base[t].risk for t in common])
            rows.append(dict(wd=key[0], H=key[1], delta=key[2], width=key[3], entry=e, slip=slip, seg=s, **m,
                             d_vs_1550=float(dif.mean()) if len(dif) else np.nan,
                             se_vs_1550=float(dif.std() / np.sqrt(len(dif))) if len(dif) > 1 else np.nan,
                             credit=float(np.mean([-x.cost0 / x.risk for x in tr.values() if a_ <= x.t0 <= z]))))
    return rows


def tier_job(a):
    t, e, (slip, cap), win = a
    w, scen, caps, gates = I.tier_spec(t)
    eq, done, sym, st = I.run(w, scen, caps, slip, cap, S1.cal_of(*S1.WIN[win]), gates, kind="entry", mi0=iq.mi_of(e))
    s = I.LS.stats_of(eq)
    return dict(tier=t, entry=e, slip=slip, capital=cap, window=win, n=len(done), **s, **st)


def main():
    pl.Config.set_tbl_rows(300); pl.Config.set_tbl_width_chars(250); pl.Config.set_tbl_cols(-1)
    with mp.get_context("spawn").Pool(4, initializer=S3._init) as pool:
        rows = [r for x in pool.imap_unordered(stream_job, [(k, s) for k in P.TIER_STREAMS for s in (0.5, 1.0)]) for r in x]
        df = pl.DataFrame(rows)
        df.write_csv(I.OUT / "s2_stream.csv")
        jobs = [(t, e, c, w) for t in I.TIERS6 for e in P.ENTRIES for c in ((0.5, 25_000), (0.5, 1_000_000))
                for w in ("IWMI", "SEL", "HOLD")]
        td = pl.DataFrame(pool.map(tier_job, jobs, chunksize=2))
    td.write_csv(I.OUT / "s2_tiers.csv")
    print(df.filter((pl.col("slip") == 0.5) & pl.col("seg").is_in(["SEL", "HOLD"]))
          .select("wd", "H", "delta", "width", "seg", "entry", "n", *[pl.col(c).round(4) for c in
                  ("ann", "mdd", "ratio", "mean", "worst", "credit", "d_vs_1550", "se_vs_1550")])
          .sort("seg", "wd", "H", "delta", "width", "entry"))
    print(td.filter(pl.col("capital") == 25_000).select("tier", "window", "entry", "n", *[pl.col(c).round(4) for c in ("cagr", "dd", "sharpe")])
          .sort("window", "tier", "entry"))


if __name__ == "__main__":
    main()
