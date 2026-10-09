"""S13 现行 R1 的 3 条 IWM 流在 13:30 开仓下的平仓规则（S3 是旧档的流、15:50 开仓、基准持有到期）。

流：isig.CAND_STREAMS（iwm_fri1_d25_w20、iwm_mon1_d25_w8、iwm_fri2_d20_w2），开仓日 13:30 按当时的链选腿，门槛 union（s7_tiers.gate_ok）。
基准 = 现行实盘：持有 ≥ 2 天的加收盘 2 倍停损（rules.cs_2.0），持有 1 天的持有到期。
规则 = rules.ALL 的全部族，加收盘止盈 ct_p；持有 ≥ 2 天的流每条规则都叠加 cs_2.0（"规则 + cs_2.0"，取最早触发）。
评分、切分同 S3：每折只用训练段挑每个族里 3 条流平均"年化 / |回撤|"提升最大的参数，看测试段；再看选参段挑出的在保留段。
  paths  建 13:30 路径 → out/paths_r1_1330_IWM.pkl（不入库，可重建）
  run    → out/s13_{stream,pick,summary}.csv
用法：THETADATA_TIER=value python -B s13_exit.py paths | run
"""
from __future__ import annotations

import multiprocessing as mp
import pickle
import sys
import time
from datetime import date

import polars as pl

import ipaths as P
import iq
import isig
import isim as I
import rules as R
import s3_exit as S3

MI = iq.mi_of("13:30")
KEYS = isig.CAND_STREAMS
OUTP = I.OUT / "paths_r1_1330_IWM.pkl"
FAMS = {**{k: v for k, v in R.FAMILIES.items() if k != "hold"}, "ct": [f"ct_{p}" for p in (0.3, 0.5, 0.7, 0.9)]}


def _job(idx):
    cal = P.calendar()
    days = P.Days()
    paths, fwds = [], {}
    for i in idx:
        wd = cal[i].weekday()
        for (w, H, d, wi) in KEYS:
            if w != wd:
                continue
            ps, f = P.one(days, cal, i, wd, H, MI, [(d, wi)])
            paths += ps
            if f is not None:
                fwds[(f["t0"], f["E"], f["mi0"])] = f
    return paths, fwds


def build_paths():
    cal = P.calendar()
    have = {p.stem.split("_")[1] for p in iq.CACHE.glob("IWM_*.parquet")}
    idx = [i for i, t in enumerate(cal) if t.weekday() in (0, 4) and f"{t:%Y%m}" in have and t >= date(2021, 10, 15)]
    t0, paths, fwds = time.time(), [], {}
    with mp.get_context("spawn").Pool(3) as pool:
        for ps, fs in pool.imap_unordered(_job, [idx[k:k + 8] for k in range(0, len(idx), 8)]):
            paths += ps
            fwds.update(fs)
    OUTP.write_bytes(pickle.dumps(dict(paths=paths, fwd=fwds), protocol=5))
    print(f"写出 {OUTP.name}：{len(paths)} 笔，{time.time() - t0:.0f}s")


def _base(H):
    return "cs_2.0" if H >= 2 else "hold"


def _name(r, H):
    return r if H < 2 else ("cs_2.0" if r == "hold" else f"{r}+cs_2.0")


def job(a):
    import s7_tiers as T
    key, slip = a
    d = pickle.loads(OUTP.read_bytes())
    fwd = d["fwd"]
    ps = sorted((p for p in d["paths"] if (p["wd"], p["H"], round(p["delta"], 2), round(p["width"], 2)) == key), key=lambda p: p["t0"])
    ps = [p for p in ps if T.gate_ok(key, p["t0"], p["E"], "union")]
    cal = I.L.cal_long()
    rows = []
    for fam, rs in {"base": ["hold"], **FAMS}.items():
        for r in rs:
            rn = _name(r, key[1])
            rule = R.make(rn)
            tr = [y for p in ps for y in [I.to_trade(p, fwd[(p["t0"], p["E"], p["mi0"])]["F"], slip, rule)] if y is not None]
            for s, (a_, z) in S3.SEGS.items():
                m = S3.seg_metrics(tr, cal, a_, z)
                if m:
                    rows.append(dict(wd=key[0], H=key[1], delta=key[2], width=key[3], rule=r, family=fam, slip=slip, seg=s, **m))
    return rows


def run():
    pl.Config.set_tbl_rows(300); pl.Config.set_tbl_width_chars(250); pl.Config.set_tbl_cols(-1)
    with mp.get_context("spawn").Pool(3) as pool:
        rows = [r for x in pool.imap_unordered(job, [(k, s) for k in KEYS for s in (0.5, 1.0)]) for r in x]
    df = pl.DataFrame(rows)
    df.write_csv(I.OUT / "s13_stream.csv")
    k = ["wd", "H", "delta", "width", "slip", "seg"]
    base = df.filter(pl.col("family") == "base").select(*k, b_ratio="ratio", b_ann="ann", b_mdd="mdd", b_mean="mean")
    d = df.filter(pl.col("family") != "base").join(base, on=k).with_columns(
        d_ratio=pl.col("ratio") - pl.col("b_ratio"), d_ann=pl.col("ann") - pl.col("b_ann"),
        d_mdd=pl.col("mdd") - pl.col("b_mdd"), d_mean=pl.col("mean") - pl.col("b_mean"))
    agg = [pl.col("d_ratio").mean(), pl.col("d_mean").mean(), pl.col("d_mdd").mean(), (pl.col("d_mean") > 0).mean().alias("frac_up")]
    picks = []
    for f, tr_seg, te_segs in [*[(f, f"{f}tr", [f]) for f in S3.FOLDS], ("HOLD", "SEL", ["HOLD"])]:
        for slip in (0.5, 1.0):
            g = d.filter((pl.col("slip") == slip))
            for fam in FAMS:
                tr = g.filter((pl.col("seg") == tr_seg) & (pl.col("family") == fam)).group_by("rule").agg(*agg).sort("d_ratio", descending=True)
                if tr.is_empty():
                    continue
                b = tr.row(0, named=True)
                for s in te_segs:
                    t = g.filter((pl.col("seg") == s) & (pl.col("rule") == b["rule"])).select(*agg).row(0, named=True)
                    picks.append(dict(fold=f, slip=slip, family=fam, rule=b["rule"], tr_d_ratio=b["d_ratio"], tr_d_mean=b["d_mean"],
                                      te_d_ratio=t["d_ratio"], te_d_mean=t["d_mean"], te_d_mdd=t["d_mdd"], te_frac_up=t["frac_up"]))
    pk = pl.DataFrame(picks)
    pk.write_csv(I.OUT / "s13_pick.csv")
    print(pk.filter(pl.col("slip") == 0.5).with_columns(pl.col(pl.Float64).round(4)).sort("family", "fold"))
    summ = (d.filter(pl.col("seg").is_in(["SEL", "HOLD"])).group_by("seg", "slip", "family", "rule").agg(*agg, pl.col("early").mean())
            .sort("seg", "slip", "d_ratio", descending=[False, False, True]))
    summ.write_csv(I.OUT / "s13_summary.csv")
    print(summ.filter(pl.col("slip") == 0.5).head(30).with_columns(pl.col(pl.Float64).round(4)))
    print(summ.filter((pl.col("slip") == 0.5) & (pl.col("seg") == "HOLD")).head(15).with_columns(pl.col(pl.Float64).round(4)))


if __name__ == "__main__":
    {"paths": build_paths, "run": run}[sys.argv[1]]()
