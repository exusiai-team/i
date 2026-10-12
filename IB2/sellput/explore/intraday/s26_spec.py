"""S26：评估规范下的各档表（.agents/notes/implemented/process/2026-10-09-evaluation-spec-is-oos-fwd.md）。

执行同 s15_lbasis 的完整 L（IWM 13:30 + 全部 SPY 流 15:50），$25k、slip 0.5；窗口全部来自 explore/windows.py。
  段      IS / OOS / FWD 各从 $25k 重新起步跑一遍（eval_job），报年化、最大回撤、Calmar、Sharpe、累计收益。
  尾部带  同跌 3% / 12% 只取 IS 内周一 / 周四 / 周五开仓后在场亏损的最坏值（tail_is，不看 OOS / FWD 的仓位）；
          同跌 12% 落在 35 / 50 / 65 哪条带，超过 65% 为历史对照。全期值读 out/s15_tail_L.csv，另列 tail*_full，只报不用。
  分数    IS 年化 ÷ |同跌 12%|；带内按分数排，前两名是待选（首次重排不做配对检验）。
  配对    同带两两：全段曲线的 IS 逐周收益差（a − b），4 周一块循环分块重抽 5000 次（种子 0）→ P(均值 > 0)、
          年化差（逐周均值 × 52）的 5% / 50% / 95% 分位；deflated Sharpe（N = trials.csv 的变体数，不含选档网格；
          原假设方差取 1/(T−1)，公式见笔记）。
  去漂移  全段逐周收益对 IWM 周末涨跌（上周最后收盘 → 本周第一收盘）、本周第一收盘 → 周三（或之前最后一天）收盘回归，
          两个因子的样本均值换成 2000-06 → 2023-05 的长期均值后折算年化；只报不判。
用法（先 U_EXEC=L s15_lbasis.py）：THETADATA_TIER=value python -B s26_spec.py → out/s26_spec.csv、out/s26_pairs.csv
"""
import math
import os
from datetime import date
from itertools import combinations

os.environ["U_EXEC"] = "L"
import s15_lbasis as B  # noqa: E402  （挂好完整 L 执行）

import numpy as np  # noqa: E402
import polars as pl  # noqa: E402
from scipy import stats  # noqa: E402

LS, U = B.LS, B.U
C = LS["C"]
W = C.W
OUT = B.iq.HERE / "out"
BANDS = (0.35, 0.50, 0.65)
BAND_TOL = 0.005    # 上限按开仓当天权益卡，情景按前一日权益算，正好卡在上限的档可能略超一点
NB, BLK, SEED = 5000, 4, 0
LONG = (date(2000, 6, 1), date(2023, 5, 31))
GAMMA = 0.5772156649
OBSERVE = {"VSC15", "VC2"}   # 用户 2026-10-09 退回观察（issue #41：按实盘额度顺序重排后领先基本消失），不参与带内排名


def n_trials() -> int:
    t = pl.read_csv(C.HERE.parent / "trials.csv")
    return int(t.filter(pl.col("outcome") != "grid")["n_variants"].sum())


def full_eq(t: str) -> pl.DataFrame:
    w, scen, caps, gates = LS["cur_spec"](t)
    eq, _, _ = U.run(w, scen, caps, 0.5, 25_000, gates=gates, cal=LS["cal_of"](W.S0, W.DATA_END),
                     size=U.vol_size(t), cap_scale=U.cap_scale(t))
    return eq


def tail_is(t: str) -> dict:
    """只用 IS 的同跌情景亏损：IS 内开仓日（周一 / 周四 / 周五）在场仓位到期内在价值 ÷ 前一日权益的最坏值。
    定带与比同跌 3% 都用它，不看 OOS / FWD 的仓位；全期值（s15_tail_L.csv）只报不用。"""
    import u_readme as UR
    w, scen, caps, gates = LS["cur_spec"](t)
    cal = LS["cal_of"](W.S0, W.IS_END)
    eq, done, sym = U.run(w, scen, caps, 0.5, 25_000, gates=gates, cal=cal, size=U.vol_size(t), cap_scale=U.cap_scale(t))
    v = eq["equity"].to_numpy() * 25_000
    prev = dict(zip(cal, np.concatenate([[25_000], v[:-1]])))
    drops = LS["TAIL_DROPS"]
    per_wd = [UR.book_worst(done, cal, U.spot(), sym, [(x, x) for x in drops], prev, wd) for wd in (0, 3, 4)]
    return {round(d, 3): min(x[i] for x in per_wd) for i, d in enumerate(drops)}


def weekly(eq: pl.DataFrame) -> pl.DataFrame:
    """逐日权益 → ISO 周收益（周内逐日连乘）。"""
    v = np.concatenate([[1.0], eq["equity"].to_numpy()])
    d = eq.with_columns(r=pl.Series(v[1:] / v[:-1]), wk=pl.col("date").dt.strftime("%G-%V"))
    return d.group_by("wk", maintain_order=True).agg(pl.col("date").last(), (pl.col("r").product() - 1).alias("r"))


def factors(a: date, z: date) -> pl.DataFrame:
    """IWM 每个 ISO 周的两个因子：周末（上周最后收盘 → 本周第一收盘）、周一→周三（本周第一收盘 → 周三或之前最后一天收盘）。"""
    px = C.yf_daily("IWM").select("date", "close").sort("date").with_columns(
        wk=pl.col("date").dt.strftime("%G-%V"), wd=pl.col("date").dt.weekday())
    g = px.group_by("wk", maintain_order=True).agg(
        pl.col("date").first().alias("d0"), pl.col("close").first().alias("c0"),
        pl.col("close").filter(pl.col("wd") <= 3).last().alias("c_wed"), pl.col("close").last().alias("c_last"))
    g = g.with_columns(prev=pl.col("c_last").shift(1))
    return g.filter((pl.col("d0") >= a) & (pl.col("d0") <= z) & pl.col("prev").is_not_null()).select(
        "wk", wkd=pl.col("c0") / pl.col("prev") - 1, mw=pl.col("c_wed") / pl.col("c0") - 1)


def dedrift(wr: pl.DataFrame, cagr: float, f_long: pl.DataFrame) -> dict:
    d = wr.join(factors(W.S0, W.DATA_END), on="wk", how="inner")
    X = np.column_stack([np.ones(d.height), d["wkd"].to_numpy(), d["mw"].to_numpy()])
    y = d["r"].to_numpy()
    beta = np.linalg.lstsq(X, y, rcond=None)[0]
    shift = beta[1] * (d["wkd"].mean() - f_long["wkd"].mean()) + beta[2] * (d["mw"].mean() - f_long["mw"].mean())
    rbar = y.mean()
    return dict(b_wkd=beta[1], b_mw=beta[2], drift_wk=shift,
                dedrift_cagr=(1 + cagr) * ((1 + rbar - shift) / (1 + rbar)) ** 52 - 1)


def dsr(x: np.ndarray, n: int) -> float:
    T = len(x)
    sr = x.mean() / x.std(ddof=1)
    g3, g4 = stats.skew(x), stats.kurtosis(x, fisher=False)
    emax = 0.0 if n <= 1 else math.sqrt(1 / (T - 1)) * (
        (1 - GAMMA) * stats.norm.ppf(1 - 1 / n) + GAMMA * stats.norm.ppf(1 - 1 / (n * math.e)))
    return float(stats.norm.cdf((sr - emax) * math.sqrt(T - 1) / math.sqrt(1 - g3 * sr + (g4 - 1) / 4 * sr ** 2)))


def block_boot(x: np.ndarray) -> np.ndarray:
    """循环分块（每块 BLK 周）重抽 NB 次的均值。"""
    k = len(x)
    rng = np.random.default_rng(SEED)
    nblk = -(-k // BLK)
    st = rng.integers(0, k, (NB, nblk))
    idx = (st[:, :, None] + np.arange(BLK)) % k
    return x[idx.reshape(NB, -1)[:, :k]].mean(axis=1)


def seg_row(t: str) -> dict:
    out = {}
    for s, win in W.SEGMENTS.items():
        try:
            r = LS["eval_job"]((t, s, t, win, 0.5, 25_000))
        except Exception as e:  # FWD 只有几天时部分指标算不出
            print(t, s, "跳过：", e, flush=True)
            continue
        out |= {f"{s}_ret": r["ret"], f"{s}_n": r["n"]}
        if s != "FWD":
            out |= {f"{s}_cagr": r["cagr"], f"{s}_dd": r["dd"], f"{s}_calmar": r["cagr"] / -r["dd"], f"{s}_sharpe": r["sharpe"]}
    return out


if __name__ == "__main__":
    N = n_trials()
    tail = pl.read_csv(OUT / "s15_tail_L.csv").group_by("label", "drop").agg(pl.col("v").min())
    tl = {(r["label"], round(r["drop"], 3)): r["v"] for r in tail.iter_rows(named=True)}
    base = {r["label"]: r for r in pl.read_csv(OUT / "s15_lbasis_L.csv").iter_rows(named=True)}
    f_long = factors(*LONG)
    rows, wk = [], {}
    for t in B.TIERS:
        eq = full_eq(t)
        wr = weekly(eq)
        wk[t] = weekly(eq.filter(pl.col("date") <= W.IS_END))   # 配对只用 IS：先截日再分周，跨 IS 终点那一周保留 IS 内的几天
        ti = tail_is(t)
        t3, t12 = ti[0.03], ti[0.12]
        band = next((b for b in BANDS if -t12 <= b + BAND_TOL), None)
        row = dict(label=t, band=band, tail3=t3, tail12=t12, tail3_full=tl[(t, 0.03)], tail12_full=tl[(t, 0.12)],
                   full_cagr=base[t]["cagr"], full_dd=base[t]["dd"],
                   full_calmar=base[t]["calmar"], **seg_row(t), **dedrift(wr, base[t]["cagr"], f_long))
        row["score"] = row["IS_cagr"] / -t12
        rows.append(row)
        print(t, f"带 {band}  IS {row['IS_cagr']:.1%} / {row['IS_dd']:.1%}  OOS {row.get('OOS_cagr', float('nan')):.1%}"
                 f"  分数 {row['score']:.2f}  去漂移 {row['dedrift_cagr']:.1%}", flush=True)
    df = pl.DataFrame(rows)
    ranked = pl.col("band").is_not_null() & ~pl.col("label").is_in(list(OBSERVE))
    df = df.with_columns(rank=pl.when(ranked).then(pl.col("score").rank("ordinal", descending=True).over("band", ranked)))
    df = df.with_columns(status=pl.when(pl.col("band").is_null()).then(pl.lit("历史对照"))
                         .when(pl.col("label").is_in(list(OBSERVE))).then(pl.lit("观察"))
                         .when(pl.col("rank") <= 2).then(pl.lit("待选")).otherwise(pl.lit("对照")))
    df.sort("band", "rank", nulls_last=True).write_csv(OUT / "s26_spec.csv")

    pairs = []
    for b in BANDS:
        mem = df.filter(pl.col("band") == b).sort("rank")["label"].to_list()
        for a, z in combinations(mem, 2):
            j = wk[a].join(wk[z], on="wk", suffix="_b")
            x = (j["r"] - j["r_b"]).to_numpy()
            if not np.any(x):
                continue
            m = block_boot(x)
            q = np.percentile(m * 52, (5, 50, 95))
            pairs.append(dict(band=b, a=a, b=z, weeks=len(x), p_boot=float((m > 0).mean()),
                              ann_p5=q[0], ann_p50=q[1], ann_p95=q[2], dsr=dsr(x, N), n_trials=N))
    pl.DataFrame(pairs).write_csv(OUT / "s26_pairs.csv")
    pl.Config.set_tbl_rows(60); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    print(df.select("band", "rank", "status", "label", "tail3", "tail12", "score", "IS_cagr", "IS_dd", "OOS_cagr", "OOS_dd",
                    "FWD_ret", "full_calmar", "dedrift_cagr").sort("band", "rank", nulls_last=True))
    print(pl.DataFrame(pairs))
