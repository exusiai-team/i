"""S7 按盘中訊號择时：不固定开仓时刻，而是在开仓日盘中某个条件成立时才开（或当天跳过），平仓用随波动率与剩余时间伸缩的 Δ 止损。

面板：isig.py（10 条现行 / 新档 IWM 流 × 开仓日 × 10:00 → 15:50 每 10 分钟），门槛 union（isim.gate_days，开仓时一定已知）。
政策（每天只看该分钟及以前的信息，最多开一笔）：
  fix_HHMM        固定时刻（对照；15:50 = 现行，13:30 = S6）
  trg_<特征><阈>@<起点>/<兜底>   起点之后第一个满足条件的 10 分钟格开仓；到 15:50 都没触发就按兜底（1550 = 照常 15:50 开，skip = 当天不开）
                  条件：r_open ≤ −x（日内回落）/ ≥ x（日内走强）、dd_hi ≤ −x（离日高回落）、r_30 ≤ −x / ≥ x（近 30 分钟）、
                  反弹（up_lo ≥ x 且日低已过 30 分钟）、cr_rel ≥ k（权利金 / 风险 ≥ 同流同分钟近 20 次中位数 × k）、
                  vrp ≥ v（平价隐含波动 − 开盘以来已实现波动）、skew ≥ k（短腿隐含波动 / 平价 − 1，put 偏斜贵）、
                  iv_rel ≥ k（平价隐含波动 / 同流同分钟近 20 次中位数）
  skp_<特征><阈>@<时刻>    在该时刻开仓，但条件成立就当天不开（r_prev ≤ −x、r_open ≤ −x、rv ≥ v、vrp ≤ v、skew ≤ k、iv_rel ≥ k）
  mdl_q@<起点>   岭回归：用训练段拟合"此刻开仓 − 15:50 开仓"的每笔收益差，起点之后预测值 ≥ 训练段预测的 q 分位就开，否则 15:50（每折重拟合）
  Δ 止损 ds35 / ds50 / ds65（isig）：套在 15:50、13:30 与选中的訊號政策上比。
评分：每条流"每个可开仓日的平均每 1 美元风险收益"（跳过记 0）与按开仓日累加的年化 / |回撤|，10 条流平均。
向前滚动：每折只用训练段在每个族里挑最好的政策（以及全部族里最好的一个），报告测试段；SEL 全段挑出的再看保留段 HOLD 与按周重抽。
输出 out/s7_policy.csv、out/s7_pick.csv、out/s7_boot.csv、out/s7_dstop.csv。用法：THETADATA_TIER=value python -B s7_signal.py
"""
from __future__ import annotations

from datetime import timedelta

import numpy as np
import polars as pl

import iq
import isim as I
import s3_exit as S3
import s6_midday as S6

K = ["wd", "H", "delta", "width"]
KD = K + ["t0"]
M1550, M1330, M1200, M1000 = (iq.mi_of(x) for x in ("15:50", "13:30", "12:00", "10:00"))
SEGS = {"SEL": (S3.S0, S3.SEL_END), "HOLD": S3.HOLD, **S3.FOLDS,
        **{f"{k}tr": (S3.S0, a - timedelta(days=1)) for k, (a, _) in S3.FOLDS.items()}}
XCOLS = ["r_prev", "r_open", "r_30", "r_60", "rv", "dd_hi", "up_lo", "lo_age", "iv_atm", "iv_s", "cr", "cr_rel", "vrp", "skew", "iv_rel",
         "tod"]


def load(gate="union", streams="tier") -> pl.DataFrame:
    """streams = "tier"：只用现行与新档的 10 条流（S7 的研究面）；None：面板里全部流（s7_tiers 的成交查表用，不按门槛筛，
    门槛由 s7_tiers.gate_ok 逐笔判断）。"""
    import ipaths as P
    d = pl.read_parquet(I.OUT / "sig_IWM.parquet")
    if streams == "tier":
        d = d.join(pl.DataFrame(list(P.TIER_STREAMS), schema=K, orient="row"), on=K)
        keep = [dict(wd=k[0], H=k[1], delta=k[2], width=k[3], t0=t)
                for k in {tuple(r) for r in d.select(K).unique().iter_rows()} for t in I.gate_days(k, gate)]
        d = d.join(pl.DataFrame(keep), on=KD)
    d = d.sort(K + ["mi", "t0"]).with_columns(
        (pl.col("cr") / pl.col("cr").rolling_median(20, min_samples=5).shift(1).over(K + ["mi"])).alias("cr_rel"),
        (pl.col("iv_atm") - pl.col("rv")).alias("vrp"), (pl.col("mi") / 390).alias("tod"),
        (pl.col("iv_s") / pl.col("iv_atm") - 1).alias("skew"),
        (pl.col("iv_atm") / pl.col("iv_atm").rolling_median(20, min_samples=5).shift(1).over(K + ["mi"])).alias("iv_rel"),
        (pl.col("lo_age") / 390).alias("lo_age"),
        *[pl.when(pl.col(c).is_nan()).then(pl.col("ret05")).otherwise(pl.col(c)).alias(c) for c in ("ds35", "ds50", "ds65")])
    base = d.filter(pl.col("mi") == M1550).select(KD + [pl.col("ret05").alias("b05")])
    return d.join(base, on=KD).with_columns((pl.col("ret05") - pl.col("b05")).alias("gain")).sort(KD + ["mi"])


def trg(d, cond, start, fb):
    days = d.filter(pl.col("mi") == M1550).select(KD)
    hit = d.filter((pl.col("mi") >= start) & cond).group_by(KD).agg(pl.col("mi").min())
    ch = days.join(hit, on=KD, how="left")
    ch = ch.with_columns(pl.col("mi").fill_null(M1550)) if fb == "1550" else ch.drop_nulls("mi")
    return ch


def skp(d, cond, at):
    days = d.filter(pl.col("mi") == M1550).select(KD)
    bad = d.filter((pl.col("mi") == at) & cond).select(KD)
    return days.join(bad, on=KD, how="anti").with_columns(pl.lit(at).alias("mi"))


def policies(d) -> dict:
    c = pl.col
    P = {f"fix_{iq.hhmm(m).replace(':', '')}": d.filter(c("mi") == m).select(KD + ["mi"])
         for m in sorted(d["mi"].unique()) if m >= M1000}
    conds = {**{f"ropen<-{x}": c("r_open") <= -x / 100 for x in (0.25, 0.5, 1.0)},
             **{f"ropen>{x}": c("r_open") >= x / 100 for x in (0.25, 0.5)},
             **{f"ddhi<-{x}": c("dd_hi") <= -x / 100 for x in (0.5, 1.0)},
             **{f"r30<-{x}": c("r_30") <= -x / 100 for x in (0.2, 0.4)},
             **{f"r30>{x}": c("r_30") >= x / 100 for x in (0.2, 0.4)},
             **{f"bounce{x}": (c("up_lo") >= x / 100) & (c("lo_age") >= 30 / 390) for x in (0.3, 0.6)},
             **{f"crrel>{k}": c("cr_rel") >= k for k in (1.05, 1.1, 1.2)},
             **{f"vrp>{v}": c("vrp") >= v / 100 for v in (2, 5, 8)},
             **{f"skew>{k}": c("skew") >= k for k in (0.05, 0.1, 0.2)},
             **{f"ivrel>{k}": c("iv_rel") >= k for k in (1.05, 1.1, 1.2)}}
    for n, cond in conds.items():
        for st in (M1000, M1200):
            for fb in ("1550", "skip"):
                P[f"trg_{n}@{iq.hhmm(st).replace(':', '')}/{fb}"] = trg(d, cond, st, fb)
    sk = {**{f"rprev<-{x}": c("r_prev") <= -x / 100 for x in (0.5, 1.0, 1.5)},
          **{f"ropen<-{x}": c("r_open") <= -x / 100 for x in (0.5, 1.0)},
          **{f"rv>{v}": c("rv") >= v / 100 for v in (25, 35)},
          **{f"vrp<{v}": c("vrp") <= v / 100 for v in (-5, 0)},
          **{f"skew<{k}": c("skew") <= k for k in (0.0, 0.05)},
          **{f"ivrel>{k}": c("iv_rel") >= k for k in (1.2, 1.4)}}
    for n, cond in sk.items():
        for at in (M1330, M1550):
            P[f"skp_{n}@{iq.hhmm(at).replace(':', '')}"] = skp(d, cond, at)
    return P


def family(name):
    return name.split("_")[0] if name.startswith(("fix", "mdl")) else name.split("_")[0] + "_" + "".join(
        ch for ch in name.split("_", 1)[1].split("@")[0] if ch.isalpha())


def score(d, ch, a, z, col="ret05") -> dict:
    """10 条流平均：每个可开仓日平均收益（跳过 = 0）、年化 / |回撤|、开仓率。"""
    days = d.filter((pl.col("mi") == M1550) & pl.col("t0").is_between(a, z)).select(KD)
    r = days.join(ch.join(d.select(KD + ["mi", col]), on=KD + ["mi"]), on=KD, how="left").with_columns(pl.col(col).fill_null(0.0))
    out = []
    for _, g in r.sort("t0").group_by(K, maintain_order=True):
        v = g[col].to_numpy()
        if len(v) < 10:
            continue
        eq = np.cumsum(v)
        mdd = float((np.maximum.accumulate(np.r_[0, eq]) - np.r_[0, eq]).max())
        yrs = max((z - a).days, 1) / 365.25
        out.append((v.mean(), eq[-1] / yrs / mdd if mdd > 0 else np.nan, float(g["mi"].is_not_null().mean()), mdd))
    if not out:
        return {}
    o = np.array(out)
    return dict(edge=float(o[:, 0].mean()), ratio=float(np.nanmean(o[:, 1])), take=float(o[:, 2].mean()), mdd=float(o[:, 3].mean()))


def ridge(X, y, lam=10.0):
    mu, sd = X.mean(0), X.std(0) + 1e-12
    Z = (X - mu) / sd
    w = np.linalg.solve(Z.T @ Z + lam * np.eye(Z.shape[1]), Z.T @ (y - y.mean()))
    return lambda X2: ((X2 - mu) / sd) @ w + y.mean()


def model_policies(d, a, z) -> dict:
    """训练段 [a, z] 拟合，返回各阈值的政策（应用于全样本，只在训练段以外的测试段读结果才算样本外）。"""
    c = pl.col
    tr = d.filter(c("t0").is_between(a, z) & (c("mi") >= M1200) & (c("mi") < M1550)).drop_nulls(XCOLS)
    f = ridge(tr.select(XCOLS).to_numpy(), np.clip(tr["gain"].to_numpy(), -0.1, 0.1))
    dd = d.drop_nulls(XCOLS)
    dd = dd.with_columns(pl.Series("pred", f(dd.select(XCOLS).to_numpy())))
    qs = np.quantile(f(tr.select(XCOLS).to_numpy()), [0.5, 0.75, 0.9])
    out = {}
    for q, thr in zip((50, 75, 90), qs):
        for st in (M1000, M1200):
            out[f"mdl_q{q}@{iq.hhmm(st).replace(':', '')}"] = trg(dd, c("pred") >= thr, st, "1550")
    return out


def boot(d, ch, ref, a, z, n=2000, seed=0):
    """每 (流, 日) 收益差（跳过 = 0）按周重抽，95% 区间。"""
    def r(x):
        days = d.filter((pl.col("mi") == M1550) & pl.col("t0").is_between(a, z)).select(KD)
        return days.join(x.join(d.select(KD + ["mi", "ret05"]), on=KD + ["mi"]), on=KD, how="left").with_columns(
            pl.col("ret05").fill_null(0.0))
    x = r(ch).join(r(ref), on=KD, suffix="_b").with_columns((pl.col("ret05") - pl.col("ret05_b")).alias("dif"))
    wk = x.with_columns(pl.col("t0").dt.truncate("1w").alias("wk")).group_by("wk").agg(pl.col("dif").sum(), pl.len())
    s, cnt = wk["dif"].to_numpy(), wk["len"].to_numpy()
    k = np.random.default_rng(seed).integers(0, len(s), (n, len(s)))
    m = s[k].sum(1) / cnt[k].sum(1)
    return float(s.sum() / cnt.sum()), float(np.quantile(m, 0.025)), float(np.quantile(m, 0.975)), int(cnt.sum())


def main():
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(250); pl.Config.set_tbl_cols(-1)
    d = load()
    P = policies(d)
    rows = []
    for name, ch in P.items():
        for s, (a, z) in SEGS.items():
            m = score(d, ch, a, z)
            if m:
                rows.append(dict(policy=name, family=family(name), seg=s, **m))
    # 模型族：每折在训练段拟合，只在该折测试段取数；SEL 全段拟合的只在 HOLD 取数
    fits = {**{f: (S3.S0, S3.FOLDS[f][0] - timedelta(days=1)) for f in S3.FOLDS}, "HOLD": (S3.S0, S3.SEL_END)}
    MP = {}
    for seg, (a, z) in fits.items():
        for name, ch in model_policies(d, a, z).items():
            MP[(seg, name)] = ch
            for s in ([seg, f"{seg}tr"] if seg != "HOLD" else ["HOLD", "SEL"]):
                m = score(d, ch, *SEGS[s])
                if m:
                    rows.append(dict(policy=name, family="mdl", seg=s if s != "SEL" else "SEL", fit=seg, **m))
    df = pl.DataFrame(rows, infer_schema_length=None)
    base = df.filter(pl.col("policy") == "fix_1550").select("seg", b_edge="edge", b_ratio="ratio", b_mdd="mdd")
    df = df.join(base, on="seg").with_columns(d_edge=pl.col("edge") - pl.col("b_edge"), d_ratio=pl.col("ratio") - pl.col("b_ratio"),
                                              d_mdd=pl.col("mdd") - pl.col("b_mdd"))
    df.write_csv(I.OUT / "s7_policy.csv")
    # 向前滚动：每折训练段按 d_edge 挑（每族一个 + 全部里一个），测试段看
    picks = []
    for f in S3.FOLDS:
        tr = df.filter((pl.col("seg") == f"{f}tr") & (pl.col("fit").is_null() | (pl.col("fit") == f)))
        te = df.filter((pl.col("seg") == f) & (pl.col("fit").is_null() | (pl.col("fit") == f)))
        fams = sorted(set(tr["family"])) + ["ALL", "ALLsig"]
        for fam in fams:
            g = tr if fam == "ALL" else tr.filter(~pl.col("family").is_in(["fix"])) if fam == "ALLsig" else tr.filter(pl.col("family") == fam)
            if g.is_empty():
                continue
            b = g.sort("d_edge", descending=True).row(0, named=True)
            t = te.filter(pl.col("policy") == b["policy"]).row(0, named=True)
            picks.append(dict(fold=f, family=fam, policy=b["policy"], tr_d_edge=b["d_edge"], tr_d_ratio=b["d_ratio"],
                              te_d_edge=t["d_edge"], te_d_ratio=t["d_ratio"], te_d_mdd=t["d_mdd"], te_take=t["take"]))
    pk = pl.DataFrame(picks)
    pk.write_csv(I.OUT / "s7_pick.csv")
    print(pk.with_columns(pl.col(pl.Float64).round(4)).sort("family", "fold"))
    summ = (pk.group_by("family").agg(pl.col("te_d_edge").mean().round(5), (pl.col("te_d_edge") > 0).sum().alias("folds_up"),
                                      pl.col("te_d_ratio").mean().round(3), pl.col("te_d_mdd").mean().round(4), pl.col("policy"))
            .sort("te_d_edge", descending=True))
    print(summ)
    # SEL 全段挑 → HOLD（每族一个）与按周重抽（对 15:50 与 13:30）
    sel = df.filter((pl.col("seg") == "SEL") & (pl.col("fit").is_null() | (pl.col("fit") == "HOLD")))
    hold = df.filter((pl.col("seg") == "HOLD") & (pl.col("fit").is_null() | (pl.col("fit") == "HOLD")))
    bt = []
    for fam in sorted(set(sel["family"])):
        b = sel.filter(pl.col("family") == fam).sort("d_edge", descending=True).row(0, named=True)
        h = hold.filter(pl.col("policy") == b["policy"]).row(0, named=True)
        ch = MP[("HOLD", b["policy"])] if fam == "mdl" else P[b["policy"]]
        for ref_name in ("fix_1550", "fix_1330"):
            for seg in ("SEL", "HOLD"):
                m, lo, hi, n = boot(d, ch, P[ref_name], *SEGS[seg])
                bt.append(dict(family=fam, policy=b["policy"], ref=ref_name, seg=seg, sel_d_edge=b["d_edge"], hold_d_edge=h["d_edge"],
                               hold_d_ratio=h["d_ratio"], take=h["take"], mean=m, lo=lo, hi=hi, n=n))
    bdf = pl.DataFrame(bt)
    bdf.write_csv(I.OUT / "s7_boot.csv")
    print(bdf.with_columns(pl.col(pl.Float64).round(5)).sort("ref", "seg", "mean", descending=[False, False, True]))
    # Δ 止损：在 15:50、13:30 与各族 SEL 最好的政策上比持有到期
    ds = []
    for name in ["fix_1550", "fix_1330"] + sorted(set(bdf.filter(pl.col("family") != "mdl")["policy"])):
        for s, (a, z) in SEGS.items():
            base_m = score(d, P[name], a, z)
            for col in ("ds35", "ds50", "ds65"):
                m = score(d, P[name], a, z, col)
                if m and base_m:
                    ds.append(dict(policy=name, stop=col, seg=s, d_edge=m["edge"] - base_m["edge"], d_ratio=m["ratio"] - base_m["ratio"],
                                   d_mdd=m["mdd"] - base_m["mdd"]))
    dsf = pl.DataFrame(ds)
    dsf.write_csv(I.OUT / "s7_dstop.csv")
    print(dsf.filter(pl.col("seg").is_in(["SEL", "HOLD", "F1", "F2", "F3"])).group_by("stop", "seg")
          .agg(pl.col("d_edge").mean().round(5), pl.col("d_ratio").mean().round(3), pl.col("d_mdd").mean().round(4)).sort("stop", "seg"))


if __name__ == "__main__":
    main()
