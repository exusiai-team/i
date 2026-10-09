"""S6 午后开仓的稳健性：S2 里 IWM 流在 12:30–14:30 开仓、各折与保留段都比 15:50 好。这里查它是不是真的。

1. 门槛的未来信息：U 的 VIX ≤ 30 / 周五期限结构门槛用开仓日收盘值，早开仓时偷看了收盘。换成 prev（前一交易日收盘，开仓时已知）
   与 union（任一通过就开，崩盘下午也算进去）再比（isim.gate_days）。
2. 细网格：12:00 → 15:15 每 15 分钟（ipaths entry2），看是平台还是尖峰（逐档只跑 12:00 → 15:00 每 30 分钟与 15:50）。
3. 成交价：slip 0.5 与 1.0（午盘价差比尾盘宽时 slip 1.0 会把好处吃掉）。
4. 逐档：6 档的 IWM 流都改在该分钟开仓，窗口 IWMI / SEL / 3 折测试段 / HOLD，$25k 与 $1M。
5. 逐笔差的按周重抽（同一开仓日 13:30 − 15:50，每笔 1 美元风险），给 SEL 与 HOLD 的 95% 区间。
输出 out/s6_stream.csv、out/s6_tiers.csv、out/s6_boot.csv。用法：THETADATA_TIER=value python -B s6_midday.py
"""
from __future__ import annotations

import multiprocessing as mp
from datetime import date

import numpy as np
import polars as pl

import ipaths as P
import iq
import isim as I
import s1_exec as S1
import s3_exit as S3

GATES = ("close", "prev", "union")
WINS = {**S1.WIN, **{k: v for k, v in S3.FOLDS.items()}}


def trades_for(key, e, slip, gate):
    idx, fwd = I.paths("entry2")
    ps = idx.get((*key, iq.mi_of(e)), {})
    days = I.gate_days(key, gate)
    return {t0: y for t0, p in sorted(ps.items()) if t0 in days
            for y in [I.to_trade(p, fwd[(p["t0"], p["E"], p["mi0"])]["F"], slip)] if y is not None}


def stream_job(a):
    key, slip, gate = a
    cal = I.L.cal_long()
    per = {e: trades_for(key, e, slip, gate) for e in P.ENTRIES2}
    base = per[P.MAIN]
    rows = []
    for e, tr in per.items():
        for s, (a_, z) in S3.SEGS.items():
            m = S3.seg_metrics(list(tr.values()), cal, a_, z)
            if not m:
                continue
            common = [t for t in tr if t in base and a_ <= t <= z]
            dif = np.array([tr[t].total / tr[t].risk - base[t].total / base[t].risk for t in common])
            rows.append(dict(wd=key[0], H=key[1], delta=key[2], width=key[3], entry=e, slip=slip, gate=gate, seg=s, **m,
                             d_vs_1550=float(dif.mean()) if len(dif) else np.nan,
                             se=float(dif.std() / np.sqrt(len(dif))) if len(dif) > 1 else np.nan))
    return rows


def tier_job(a):
    t, e, (slip, cap), win, gate = a
    w, scen, caps, gates = I.tier_spec(t)
    eq, done, sym, st = I.run(w, scen, caps, slip, cap, S1.cal_of(*WINS[win]), gates, kind="entry2", mi0=iq.mi_of(e), gate=gate)
    s = I.LS.stats_of(eq)
    v = eq["equity"].to_numpy()
    return dict(tier=t, entry=e, slip=slip, capital=cap, window=win, gate=gate, n=len(done), ret=float(v[-1] - 1), **s, **st)


def boot(rows: pl.DataFrame, a, z, n=2000, seed=0) -> tuple:
    d = rows.filter((pl.col("t0") >= a) & (pl.col("t0") <= z))
    wk = d.with_columns(pl.col("t0").dt.truncate("1w").alias("wk")).group_by("wk").agg(pl.col("dif").sum(), pl.len())
    s, c = wk["dif"].to_numpy(), wk["len"].to_numpy()
    rng = np.random.default_rng(seed)
    k = rng.integers(0, len(s), (n, len(s)))
    m = s[k].sum(1) / c[k].sum(1)
    return float(s.sum() / c.sum()), float(np.quantile(m, 0.025)), float(np.quantile(m, 0.975)), int(c.sum())


def main():
    pl.Config.set_tbl_rows(400); pl.Config.set_tbl_width_chars(260); pl.Config.set_tbl_cols(-1)
    ctx = mp.get_context("spawn")
    with ctx.Pool(4) as pool:
        rows = [r for x in pool.imap_unordered(stream_job, [(k, s, g) for k in P.TIER_STREAMS for s in (0.5, 1.0) for g in GATES])
                for r in x]
        sdf = pl.DataFrame(rows)
        sdf.write_csv(I.OUT / "s6_stream.csv")
        ents = ("12:00", "12:30", "13:00", "13:30", "14:00", "14:30", "15:00", "15:50")
        conds = {w: ((0.5, 25_000), (1.0, 25_000), (0.5, 1_000_000)) if w in ("IWMI", "HOLD") else ((0.5, 25_000),)
                 for w in ("IWMI", "SEL", "HOLD", "F1", "F2", "F3")}
        jobs = [(t, e, c, w, g) for t in I.TIERS6 for e in ents for w, cs in conds.items() for c in cs for g in ("close", "union")]
        tdf = pl.DataFrame(pool.map(tier_job, jobs, chunksize=4))
    tdf.write_csv(I.OUT / "s6_tiers.csv")
    # 逐笔差的按周重抽：所有现行 / 新档 IWM 流合在一起，每个 (流, 开仓日) 一笔
    bt = []
    for e in ("13:00", "13:30", "14:00", "14:30"):
        for slip in (0.5, 1.0):
            for g in ("close", "union"):
                d = []
                for key in P.TIER_STREAMS:
                    a, b = trades_for(key, e, slip, g), trades_for(key, P.MAIN, slip, g)
                    d += [(t, a[t].total / a[t].risk - b[t].total / b[t].risk) for t in a if t in b]
                df = pl.DataFrame(d, schema=["t0", "dif"], orient="row")
                for seg, (a_, z) in (("SEL", (S3.S0, S3.SEL_END)), ("HOLD", S3.HOLD), *S3.FOLDS.items()):
                    m, lo, hi, n = boot(df, a_, z)
                    bt.append(dict(entry=e, slip=slip, gate=g, seg=seg, n=n, mean=m, lo=lo, hi=hi))
    bdf = pl.DataFrame(bt)
    bdf.write_csv(I.OUT / "s6_boot.csv")
    print(bdf.with_columns(pl.col(pl.Float64).round(5)))
    print(sdf.filter(pl.col("seg").is_in(["SEL", "HOLD", "F1", "F2", "F3"])).group_by("gate", "slip", "seg", "entry")
          .agg(pl.col("d_vs_1550").mean().round(5)).pivot(on="seg", index=["gate", "slip", "entry"], values="d_vs_1550")
          .sort("gate", "slip", "entry"))
    m = tdf.filter((pl.col("slip") == 0.5) & (pl.col("capital") == 25_000)).with_columns(
        (pl.col("cagr").round(3).cast(str) + "/" + pl.col("dd").round(3).cast(str)).alias("v"))
    print(m.pivot(on="entry", index=["gate", "tier", "window"], values="v").sort("gate", "window", "tier"))


if __name__ == "__main__":
    main()
