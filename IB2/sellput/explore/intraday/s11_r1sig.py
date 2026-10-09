"""S11 在现行 R1 的 3 条 IWM 流上重找开仓訊號，基准换成现行实盘的固定 13:30（S7 的研究面是旧档的 10 条流、基准 15:50）。

面板：isig.py 的 CAND_STREAMS（iwm_fri1_d25_w20、iwm_mon1_d25_w8、iwm_fri2_d20_w2），门槛 union（s7_tiers.gate_ok 逐笔）。
政策：S7 的全部 trg / skp / fix，加
  盘中期限结构 ts_iv（本笔到期的平价隐含波动 / 下一个到期的，isig）：skp_ts>k@1330（近端贵就不开）、skp_ts<k@1330、trg_ts>k@1000|1200/1330
  开盘前已知的持仓量（gex.py，SPY 与 IWM）：skp_<特征>_lo|hi@1330（该特征在训练段的 20% 尾部就不开，切点每折只用训练段）
评分、向前滚动、SEL → HOLD 与按周重抽同 S7，只是 d_edge 相对 fix_1330。
输出 out/s11_{policy,pick,boot}.csv。用法：THETADATA_TIER=value python -B s11_r1sig.py
"""
from __future__ import annotations

from datetime import timedelta

import numpy as np
import polars as pl

import isig
import iq
import s10_gex as G
import s3_exit as S3
import s7_signal as S7
import s7_tiers as T

K, KD = S7.K, S7.KD
M1330, M1000, M1200 = S7.M1330, S7.M1000, S7.M1200
REF = "fix_1330"
GEXF = ["s_gex_n", "s_flip", "s_pcr7", "i_gex_n", "i_flip", "i_pcr7"]


def load() -> pl.DataFrame:
    d = S7.load(streams=None).join(pl.DataFrame(list(isig.CAND_STREAMS), schema=K, orient="row"), on=K)
    ok = [T.gate_ok(tuple(r[:4]), r[4], r[5], "union") for r in d.select(KD + ["E"]).iter_rows()]
    d = d.filter(pl.Series(ok))
    return d.join(G.feats().select(["date"] + GEXF), left_on="t0", right_on="date", how="left")


def policies(d, a, z) -> dict:
    """S7 的政策 + 本轮新加的；持仓量的切点用训练段 [a, z] 的分位数。"""
    c = pl.col
    P = S7.policies(d)
    for k in (1.0, 1.05, 1.1, 1.2):
        P[f"skp_ts>{k}@1330"] = S7.skp(d, c("ts_iv") >= k, M1330)
        P[f"skp_ts<{k}@1330"] = S7.skp(d, c("ts_iv") <= k, M1330)
        for st in (M1000, M1200):
            P[f"trg_ts>{k}@{iq.hhmm(st).replace(':', '')}/1330"] = _trg_fb(d, c("ts_iv") >= k, st, M1330)
    tr = d.filter(c("t0").is_between(a, z) & (c("mi") == M1330))
    for f in GEXF:
        v = tr[f].drop_nulls().to_numpy()
        v = v[np.isfinite(v)]
        if len(v) < 50:
            continue
        lo, hi = np.quantile(v, [0.2, 0.8])
        P[f"skp_{f}lo@1330"] = S7.skp(d, c(f) <= lo, M1330)
        P[f"skp_{f}hi@1330"] = S7.skp(d, c(f) >= hi, M1330)
    return P


def _trg_fb(d, cond, start, fb_mi):
    days = d.filter(pl.col("mi") == S7.M1550).select(KD)
    hit = d.filter((pl.col("mi") >= start) & cond).group_by(KD).agg(pl.col("mi").min())
    return days.join(hit, on=KD, how="left").with_columns(pl.col("mi").fill_null(fb_mi))


def family(name):
    return S7.family(name)


def main():
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(250); pl.Config.set_tbl_cols(-1)
    d = load()
    print(f"{len(d)} 行，{d.select(KD).unique().height} 个 (流, 开仓日)")
    S0 = d["t0"].min()
    segs = {"SEL": (S0, S3.SEL_END), "HOLD": S3.HOLD, **S3.FOLDS,
            **{f"{k}tr": (S0, a - timedelta(days=1)) for k, (a, _) in S3.FOLDS.items()}}
    fits = {**{f: segs[f"{f}tr"] for f in S3.FOLDS}, "HOLD": segs["SEL"]}
    rows, PS = [], {}
    for fit, (a, z) in fits.items():
        P = policies(d, a, z)
        PS[fit] = P
        for s in ([f"{fit}tr", fit] if fit != "HOLD" else ["SEL", "HOLD"]):
            for name, ch in P.items():
                m = S7.score(d, ch, *segs[s])
                if m:
                    rows.append(dict(policy=name, family=family(name), seg=s, fit=fit, **m))
    df = pl.DataFrame(rows, infer_schema_length=None)
    base = df.filter(pl.col("policy") == REF).select("seg", "fit", b_edge="edge", b_ratio="ratio", b_mdd="mdd")
    df = df.join(base, on=["seg", "fit"]).with_columns(d_edge=pl.col("edge") - pl.col("b_edge"),
                                                       d_ratio=pl.col("ratio") - pl.col("b_ratio"), d_mdd=pl.col("mdd") - pl.col("b_mdd"))
    df.write_csv(iq.HERE / "out" / "s11_policy.csv")
    picks = []
    for f in S3.FOLDS:
        tr = df.filter((pl.col("seg") == f"{f}tr") & (pl.col("fit") == f))
        te = df.filter((pl.col("seg") == f) & (pl.col("fit") == f))
        for fam in sorted(set(tr["family"])) + ["ALL", "ALLsig"]:
            g = tr if fam == "ALL" else tr.filter(pl.col("family") != "fix") if fam == "ALLsig" else tr.filter(pl.col("family") == fam)
            if g.is_empty():
                continue
            b = g.sort("d_edge", descending=True).row(0, named=True)
            t = te.filter(pl.col("policy") == b["policy"])
            if t.is_empty():
                continue
            t = t.row(0, named=True)
            picks.append(dict(fold=f, family=fam, policy=b["policy"], tr_d_edge=b["d_edge"], te_d_edge=t["d_edge"],
                              te_d_ratio=t["d_ratio"], te_d_mdd=t["d_mdd"], te_take=t["take"]))
    pk = pl.DataFrame(picks)
    pk.write_csv(iq.HERE / "out" / "s11_pick.csv")
    summ = (pk.group_by("family").agg(pl.col("te_d_edge").mean().round(5), (pl.col("te_d_edge") > 0).sum().alias("folds_up"),
                                      pl.col("te_d_ratio").mean().round(3), pl.col("te_d_mdd").mean().round(4), pl.col("policy"))
            .sort("te_d_edge", descending=True))
    print(summ)
    sel = df.filter((pl.col("seg") == "SEL") & (pl.col("fit") == "HOLD"))
    hold = df.filter((pl.col("seg") == "HOLD") & (pl.col("fit") == "HOLD"))
    bt = []
    P = PS["HOLD"]
    for fam in sorted(set(sel["family"])) + ["ALLsig"]:
        g = sel.filter(pl.col("family") != "fix") if fam == "ALLsig" else sel.filter(pl.col("family") == fam)
        b = g.sort("d_edge", descending=True).row(0, named=True)
        h = hold.filter(pl.col("policy") == b["policy"]).row(0, named=True)
        for s in ("SEL", "HOLD"):
            m, lo, hi, n = S7.boot(d, P[b["policy"]], P[REF], *segs[s])
            bt.append(dict(family=fam, policy=b["policy"], seg=s, sel_d_edge=b["d_edge"], hold_d_edge=h["d_edge"],
                           hold_d_ratio=h["d_ratio"], hold_d_mdd=h["d_mdd"], take=h["take"], mean=m, lo=lo, hi=hi, n=n))
    bdf = pl.DataFrame(bt)
    bdf.write_csv(iq.HERE / "out" / "s11_boot.csv")
    print(bdf.with_columns(pl.col(pl.Float64).round(5)).sort("seg", "mean", descending=[False, True]))


if __name__ == "__main__":
    main()
