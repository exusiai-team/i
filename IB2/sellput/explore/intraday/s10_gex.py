"""S10 持仓量訊號（gex.py：做市商净 gamma、零 gamma 翻转点、put / call 持仓比，开盘前已知）能否挑掉 R1 的坏单。

研究面：现行 R1 的 4 条流，EOD 成交（opt 面板、收盘门槛、止盈 / 收盘 2 倍停损照流定义），2020-12-01 → 2026-09-23。
每笔 = 每 1 美元风险收益 ret；按流权重加总（Σ w × ret，跳过记 0）。特征取开仓日 t0 的 SPY 与 IWM 两套（s_ / i_ 前缀），
另加 252 个交易日滚动 z 分数（只用过去，_z 后缀）。
  quint   SEL（→ 2025-09-24）上按 SEL 分位切 5 组，各组平均 ret；HOLD 用同一组切点
  wf      跳过规则族：特征 ≤ 训练段 q 分位（lo）或 ≥ 1 − q 分位（hi），q ∈ {0.1, 0.2, 0.3}；
          每折只用训练段（2020-12 → 折前一天）挑"加权收益 − 不跳"最大的一条，报告测试段 F1 / F2 / F3；SEL 挑出的看 HOLD 与按周重抽
  tiers   选中的规则在 R1 / R15 / R2 的 U 回测里（IWM 13:30 现行执行）
输出 out/s10_{quint,wf,tiers}.csv。用法：THETADATA_TIER=value python -B s10_gex.py quint | wf | tiers [规则名 ...]
"""
from __future__ import annotations

import multiprocessing as mp
import sys
from datetime import date, timedelta
from functools import lru_cache

import numpy as np
import polars as pl

import isim as I
import s3_exit as S3

FEATS = ["gex_n", "gex_n7", "flip", "pcr", "pcr7"]
S0, SEL_END = date(2020, 12, 1), S3.SEL_END
FOLDS = S3.FOLDS
HOLD = S3.HOLD
QS = (0.1, 0.2, 0.3)


@lru_cache(maxsize=None)
def feats() -> pl.DataFrame:
    out = None
    for sym, p in (("SPY", "s_"), ("IWM", "i_")):
        d = pl.read_parquet(I.OUT / f"gex_{sym}.parquet").select(["date"] + FEATS).sort("date")
        d = d.with_columns(*[((pl.col(c) - pl.col(c).rolling_mean(252, min_samples=120).shift(1))
                              / pl.col(c).rolling_std(252, min_samples=120).shift(1)).alias(f"{c}_z") for c in FEATS])
        d = d.rename({c: p + c for c in d.columns if c != "date"})
        out = d if out is None else out.join(d, on="date", how="full", coalesce=True)
    return out.sort("date")


def cols():
    return [c for c in feats().columns if c != "date"]


@lru_cache(maxsize=None)
def trades() -> pl.DataFrame:
    lib = I.TR._lib()
    S = lib.S
    rows = []
    for n, w in S.TIERS["R1"].items():
        for x in lib.trades_of(lib.stream_def(n), 0.5, lib.Gates(basis="patched")):
            if S0 <= x.t0 <= HOLD[1]:
                rows.append(dict(stream=n, w=w, t0=x.t0, ret=x.total / x.risk))
    return pl.DataFrame(rows).join(feats(), left_on="t0", right_on="date", how="left").sort("t0", "stream")


def seg(d, a, z):
    return d.filter(pl.col("t0").is_between(a, z))


def quint():
    d = trades()
    sel, hold = seg(d, S0, SEL_END), seg(d, *HOLD)
    rows = []
    for c in cols():
        x = sel.drop_nulls(c).filter(pl.col(c).is_finite())
        if len(x) < 100:
            continue
        cut = np.quantile(x[c].to_numpy(), [0.2, 0.4, 0.6, 0.8])
        for name, s in (("SEL", sel), ("HOLD", hold)):
            s = s.drop_nulls(c).filter(pl.col(c).is_finite())
            g = np.searchsorted(cut, s[c].to_numpy())
            r = s["ret"].to_numpy()
            rows.append(dict(feat=c, seg=name, n=len(s), **{f"q{k + 1}": float(r[g == k].mean() * 100) if (g == k).any() else None
                                                           for k in range(5)},
                             rho=float(pl.DataFrame({"a": s[c], "b": s["ret"]}).select(pl.corr("a", "b", method="spearman")).item())))
    df = pl.DataFrame(rows)
    df.write_csv(I.OUT / "s10_quint.csv")
    pl.Config.set_tbl_rows(100); pl.Config.set_tbl_width_chars(200)
    print(df.with_columns(pl.col(pl.Float64).round(2)).sort("seg", "feat"))


def rule_mask(d, c, side, thr):
    v = d[c].to_numpy()
    ok = np.isfinite(v)
    return ok & ((v <= thr) if side == "lo" else (v >= thr))


def gain(d, skip):
    r, w = d["ret"].to_numpy(), d["w"].to_numpy()
    return float((-(r * w)[skip]).sum() / max(len(d), 1) * 100)       # 跳过掉的加权收益取负 = 跳过带来的增益，每笔平均（%）


def fit(tr):
    """训练段挑一条：返回 (名字, 特征, 方向, 阈值, 训练增益)。"""
    best = ("none", None, None, None, 0.0)
    for c in cols():
        v = tr[c].to_numpy()
        v = v[np.isfinite(v)]
        if len(v) < 100:
            continue
        for q in QS:
            for side, thr in (("lo", np.quantile(v, q)), ("hi", np.quantile(v, 1 - q))):
                g = gain(tr, rule_mask(tr, c, side, thr))
                if g > best[4]:
                    best = (f"{c}_{side}{q}", c, side, float(thr), g)
    return best


def boot(d, skip, n=2000, seed=0):
    x = d.with_columns(pl.Series("g", np.where(skip, -d["ret"].to_numpy() * d["w"].to_numpy(), 0.0)),
                       pl.col("t0").dt.truncate("1w").alias("wk")).group_by("wk").agg(pl.col("g").sum(), pl.len())
    s, cnt = x["g"].to_numpy(), x["len"].to_numpy()
    k = np.random.default_rng(seed).integers(0, len(s), (n, len(s)))
    m = s[k].sum(1) / cnt[k].sum(1) * 100
    return float(np.quantile(m, 0.025)), float(np.quantile(m, 0.975))


def wf():
    d = trades()
    rows = []
    tests = {**FOLDS, "HOLD": HOLD}
    for f, (a, z) in tests.items():
        tr = seg(d, S0, a - timedelta(days=1))
        te = seg(d, a, z)
        name, c, side, thr, g_tr = fit(tr)
        sk = rule_mask(te, c, side, thr) if c else np.zeros(len(te), bool)
        lo, hi = boot(te, sk)
        rows.append(dict(fold=f, rule=name, thr=thr, train_gain=g_tr, test_gain=gain(te, sk), ci_lo=lo, ci_hi=hi,
                         n=len(te), skipped=int(sk.sum()), base=float((te["ret"] * te["w"]).sum() / len(te) * 100)))
    # 预先写定的假设：SPY 净 gamma 为负（做市商追涨杀跌）就不开
    for f, (a, z) in {**tests, "SEL": (S0, SEL_END)}.items():
        te = seg(d, a, z)
        for c, side, thr in (("s_gex_n", "lo", 0.0), ("s_flip", "lo", 0.0), ("i_flip", "lo", 0.0)):
            sk = rule_mask(te, c, side, thr)
            lo, hi = boot(te, sk)
            rows.append(dict(fold=f, rule=f"pre:{c}<0", thr=thr, train_gain=None, test_gain=gain(te, sk), ci_lo=lo, ci_hi=hi,
                             n=len(te), skipped=int(sk.sum()), base=float((te["ret"] * te["w"]).sum() / len(te) * 100)))
    df = pl.DataFrame(rows)
    df.write_csv(I.OUT / "s10_wf.csv")
    pl.Config.set_tbl_rows(100); pl.Config.set_tbl_width_chars(200)
    print(df.with_columns(pl.col(pl.Float64).round(3)))


def keep_fn(c, side, thr):
    f = feats()
    v = dict(zip(f["date"].to_list(), f[c].to_list()))

    def keep(x, sym):
        y = v.get(x.t0)
        if y is None or not np.isfinite(y):
            return True
        return not ((y <= thr) if side == "lo" else (y >= thr))
    return keep


def _tjob(a):
    import s9_spy as S9
    t, rule, win = a
    keep = None if rule == "base" else keep_fn(*rule)
    r = S9.run(t, "eod", win=win, keep=keep)
    r["rule"] = rule if rule == "base" else f"{rule[0]}_{rule[1]}{rule[2]:.3g}"
    return r


def tiers(rules):
    jobs = [(t, r, w) for t in ("R1", "R15", "R2") for r in ["base"] + rules for w in ("FULL", "SEL", "HOLD", "F1", "F2", "F3")]
    with mp.get_context("spawn").Pool(3) as pool:
        df = pl.DataFrame(pool.map(_tjob, jobs, chunksize=1))
    df.write_csv(I.OUT / "s10_tiers.csv")
    m = df.with_columns(((pl.col("cagr") * 100).round(1).cast(str) + "/" + (pl.col("dd") * 100).round(1).cast(str)).alias("v"))
    pl.Config.set_tbl_rows(100); pl.Config.set_tbl_width_chars(220)
    print(m.pivot(on="rule", index=["tier", "window"], values="v").sort("tier", "window"))


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "tiers":
        tiers([(a.split(":")[0], a.split(":")[1], float(a.split(":")[2])) for a in sys.argv[2:]])
    else:
        {"quint": quint, "wf": wf}[cmd]()
