"""#121 第4轮 H8：不带任何假设，从持仓结构里挖和策略盈亏有关的信息（用户 2026-11-01："不要局限于假设"）。

前面各轮都先认定"做市商卖 put、买 call""墙是支撑"再验证，sign.py 显示这个符号惯例本身没有数据支持。
这里持仓结构只当原始特征：不定符号、不定墙的作用，直接对每个周五的结果算秩相关，看哪些在挂牌前后两段都站得住。
特征（周五盘前已知：当天 06:30 的 OI，IV 用前一日 EOD；S = 13:30 价格；σ = 20 日日波动；到期 ≤ 45 天，除注明外）：
  pc_near   S ±5% 内 put OI / call OI            pc_e1     同上，只算周末后第一个到期（我们卖的那组）
  put_dn    S 下方 1–6% 的 put OI / S ±10% 总 OI   call_up   S 上方 1–6% 的 call OI / 总 OI
  dput_dn   上一项的周四 → 周五变化（当天 OI − 前一日 OI，/ 总 OI）   dcall_up  同理
  hhi       S ±10% 内按行权价的 OI 集中度          d_mput    S 到最大 put OI 行权价（下方）的距离（σ）   d_mcall  到最大 call OI 行权价（上方）
  ctr       OI 加权平均行权价相对 S（σ）            gabs_rel  S 处全部合约的 |gamma| 美元规模 / 过去 26 个周五中位数
  crowd     e1 在短腿行权价上的 put OI / e1 在 S ±5% 的 put OI 中位数（短腿 Ks 来自专题二面板）
  mid       e1 在两腿之间（Kl, Ks]的 put OI / e1 在 S ±5% 的 put OI
  g0share   13:30 当天到期 gamma 占（当天 + 周末后到期）的比例（friday.py，盘中 IV）
结果：ret（专题二面板 p2_1330 每笔收益率，市价、不设门槛，2021-10 起）、big（ret < −0.3）、hold（13:30 → 周二收盘，σ）、mon（周五收盘 → 周一收盘，σ）。
分段：挂牌前（→ 2024-04-18）/ 挂牌起；IS / OOS。报 Spearman 秩相关与 t（≈ ρ√(n−2)/√(1−ρ²)）。
ctrl()：秩相关只反映中位数，平均收益要控制权利金厚度再看；pch_flag()：给 engine.py 的 PDPCH 写标记。
在 IB2/ 下运行：uv run python -B sellput/explore/gex/raw.py"""
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl
from scipy.stats import spearmanr

sys.path.insert(0, str(Path(__file__).resolve().parent))
from levels import IB2, OUT, gam, ols_cluster  # noqa: E402

sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
from yfdata import daily  # noqa: E402
from scripts import spec  # noqa: E402

FEATS = ["pc_near", "pc_e1", "put_dn", "call_up", "dput_dn", "dcall_up", "hhi", "d_mput", "d_mcall", "ctr", "gabs_rel", "crowd", "mid", "g0share"]
LISTED = date(2024, 4, 19)


def main():
    ch = pl.read_parquet(OUT / "chain_IWM.parquet")
    chd = {k[0]: g for k, g in ch.group_by(["d"])}
    F = pl.read_parquet(OUT / "futu_fri.parquet").select("d", "S810", "sd").drop_nulls()
    P = pl.read_parquet(IB2 / "sellput/explore/timing/out/p2_1330.parquet").select("d", "Ks", "Kl", "ret", pl.col("expiration").alias("eP"))
    FR = pl.read_parquet(OUT / "friday.parquet").filter(pl.col("t") == 810).select("d", (pl.col("e0_gabs") / (pl.col("e0_gabs") + pl.col("e1_gabs"))).alias("g0share"))
    px = daily("IWM").select("date", "close").sort("date")
    dts, cl = px["date"].to_list(), px["close"].to_numpy()
    pm = {r["d"]: r for r in P.iter_rows(named=True)}
    rows = []
    for d, S, sd in F.iter_rows():
        i = dts.index(d)
        if d not in chd or i + 2 >= len(dts) or dts[i - 1] not in chd:
            continue
        g, g1 = chd[d], chd[dts[i - 1]]
        near = g.filter((pl.col("K") / S - 1).abs() <= 0.10)
        tot = float(near["oi"].sum())
        if tot <= 0:
            continue
        band = lambda x, put, lo, hi: float(x.filter((pl.col("put") == put) & (pl.col("K") / S - 1).is_between(lo, hi))["oi"].sum())  # noqa: E731
        w5 = g.filter((pl.col("K") / S - 1).abs() <= 0.05)
        e1 = g.filter(pl.col("exp") > d)["exp"].min()
        ge1 = g.filter((pl.col("exp") == e1) & pl.col("put"))
        ge1n = ge1.filter((pl.col("K") / S - 1).abs() <= 0.05)
        byk = near.group_by("K").agg(pl.col("oi").sum())
        sh = (byk["oi"] / tot).to_numpy()
        pdn = near.filter(pl.col("put") & (pl.col("K") < S)).group_by("K").agg(pl.col("oi").sum()).sort("oi", descending=True)
        cup = near.filter(~pl.col("put") & (pl.col("K") > S)).group_by("K").agg(pl.col("oi").sum()).sort("oi", descending=True)
        T = (np.array([(e - d).days for e in g["exp"].to_list()]) + 0.5) / 365
        gabs = float((gam(S, g["K"].to_numpy(), g["iv"].to_numpy(), T) * g["oi"].to_numpy() * 100 * S * S * 0.01).sum())
        r = dict(d=d, S=S, sd=sd,
                 pc_near=float(w5.filter(pl.col("put"))["oi"].sum()) / max(float(w5.filter(~pl.col("put"))["oi"].sum()), 1),
                 pc_e1=float(ge1n["oi"].sum()) / max(float(g.filter((pl.col("exp") == e1) & ~pl.col("put") & ((pl.col("K") / S - 1).abs() <= 0.05))["oi"].sum()), 1),
                 put_dn=band(g, True, -0.06, -0.01) / tot, call_up=band(g, False, 0.01, 0.06) / tot,
                 dput_dn=(band(g, True, -0.06, -0.01) - band(g1, True, -0.06, -0.01)) / tot,
                 dcall_up=(band(g, False, 0.01, 0.06) - band(g1, False, 0.01, 0.06)) / tot,
                 hhi=float((sh ** 2).sum()),
                 d_mput=math.log(S / pdn["K"][0]) / sd if pdn.height else None,
                 d_mcall=math.log(cup["K"][0] / S) / sd if cup.height else None,
                 ctr=math.log(float((near["K"] * near["oi"]).sum() / tot) / S) / sd, gabs=gabs,
                 hold=math.log(cl[i + 2] / S) / sd, mon=math.log(cl[i + 1] / cl[i]) / sd)
        p = pm.get(d)
        if p is not None and ge1n.height:
            med = float(ge1n["oi"].median()) or 1.0
            ks = ge1.filter(pl.col("K") == p["Ks"])
            r |= dict(ret=p["ret"], crowd=float(ks["oi"].sum()) / med,
                      mid=float(ge1.filter((pl.col("K") > p["Kl"]) & (pl.col("K") <= p["Ks"]))["oi"].sum()) / max(float(ge1n["oi"].sum()), 1))
        rows.append(r)
    X = pl.DataFrame(rows).sort("d")
    X = X.with_columns((pl.col("gabs") / pl.col("gabs").rolling_median(26, min_samples=8).shift(1)).alias("gabs_rel")).join(FR, on="d", how="left")
    X = X.with_columns((pl.col("ret") < -0.3).cast(pl.Float64).alias("big"))
    X.write_parquet(OUT / "raw.parquet")
    print(f"{X.height} 个周五（期权收益 {X['ret'].drop_nulls().len()} 个）")

    def ic(s, f, y):
        q = s.drop_nulls([f, y])
        if q.height < 25:
            return None
        rho = spearmanr(q[f], q[y]).statistic
        return rho, rho * math.sqrt(q.height - 2) / math.sqrt(max(1 - rho * rho, 1e-9)), q.height
    segs = {"挂牌前": X.filter(pl.col("d") < LISTED), "挂牌起": X.filter(pl.col("d") >= LISTED),
            "IS": X.filter(pl.col("d") <= spec.IS_END), "全部": X}
    for y in ("ret", "big", "hold", "mon"):
        print(f"\n== 结果 {y}：Spearman ρ（t），两段同号且都 |t| ≥ 2 标 ★")
        for f in FEATS:
            out, ts = [], {}
            for nm, s in segs.items():
                v = ic(s, f, y)
                if v is None:
                    out.append(f"{nm} —")
                    continue
                ts[nm] = v[1]
                out.append(f"{nm} {v[0]:+.2f}（{v[1]:+.1f}, n{v[2]}）")
            star = "★" if ("挂牌前" in ts and "挂牌起" in ts and ts["挂牌前"] * ts["挂牌起"] > 0 and min(abs(ts["挂牌前"]), abs(ts["挂牌起"])) >= 2) else " "
            print(f"  {star} {f:9s} " + "  ".join(out))


def ctrl():
    """平均收益层面：三个过了秩相关检验的特征，控制权利金厚度（iv_atm、偏斜、cr、iv / RV20、20 日涨跌）后还剩多少；按 pc_near 三档拆。"""
    X = pl.read_parquet(OUT / "raw.parquet").drop_nulls("ret")
    P = pl.read_parquet(IB2 / "sellput/explore/timing/out/p2_1330.parquet").select("d", "iv_atm", "iv_10", "iv_s", "cr", "Ks", "F")
    px = daily("IWM").select("date", "close").sort("date"); dts, cl = px["date"].to_list(), px["close"].to_numpy()
    X = X.join(P, on="d").with_columns((pl.col("iv_10") - pl.col("iv_atm")).alias("skew"),
                                       (pl.col("iv_atm") / (pl.col("sd") * math.sqrt(252))).alias("vrp"),
                                       pl.Series("r20", [math.log(cl[dts.index(d) - 1] / cl[dts.index(d) - 21]) for d in X["d"]]),
                                       ((pl.col("S") / pl.col("Ks")).log() / pl.col("sd")).alias("otm"))
    print("与权利金特征的秩相关：")
    for f in ("pc_near", "call_up", "ctr"):
        print(f"  {f:8s}", {c: round(spearmanr(X[f], X[c]).statistic, 2) for c in ("iv_atm", "skew", "cr", "vrp", "r20", "otm")})
    CT = ["iv_atm", "skew", "cr", "vrp", "r20"]
    for nm, s in (("全部", X), ("挂牌前", X.filter(pl.col("d") < pl.date(2024, 4, 19))), ("挂牌起", X.filter(pl.col("d") >= pl.date(2024, 4, 19))), ("IS", X.filter(pl.col("d") <= spec.IS_END))):
        for f in ("pc_near", "call_up", "ctr"):
            q = s.drop_nulls([f] + CT)
            z = lambda v: (v - v.mean()) / v.std()  # noqa: E731
            Xm = np.column_stack([z(q[f].rank().to_numpy())] + [z(q[c].to_numpy()) for c in CT])
            b, t = ols_cluster(q["ret"].to_numpy(), Xm, [np.array([k]) for k in range(q.height)])
            b0, t0 = ols_cluster(q["ret"].to_numpy(), Xm[:, :1], [np.array([k]) for k in range(q.height)])
            print(f"  [{nm:4s}] ret ~ {f:8s}（秩，标准化）：单独 {b0[1]:+.4f}（t {t0[1]:+.2f}）→ 控制后 {b[1]:+.4f}（t {t[1]:+.2f}）  n {q.height}")
    print("\n按 pc_near 三档：权利金 cr、到期前周二收盘离短腿（σ）、每笔收益")
    X = X.with_columns(((pl.col("hold") * pl.col("sd") + (pl.col("S") / pl.col("Ks")).log()) / pl.col("sd")).alias("tue_vs_Ks"))
    print(X.with_columns(pl.col("pc_near").qcut(3, labels=["低", "中", "高"]).alias("档")).group_by("档")
          .agg(pl.len(), pl.col("pc_near").mean().round(2), pl.col("cr").mean().round(3), pl.col("otm").mean().round(2).alias("短腿价外σ"),
               pl.col("hold").mean().round(2), (pl.col("tue_vs_Ks") < 0).mean().round(3).alias("周二破短腿率"), pl.col("ret").mean().round(4),
               pl.col("ret").quantile(0.05).round(3).alias("ret_p5")).sort("档"))


def pch_flag():
    """PCH 标记（进引擎用）：pc_near 在过去 52 个周五的滚动分位 ≥ 2/3（因果，前 20 周不标），写 out/pch_fri.parquet。"""
    R = pl.read_parquet(OUT / "raw.parquet").select("d", "pc_near").sort("d")
    v = R["pc_near"].to_numpy(); f = np.zeros(len(v), bool)
    for j in range(20, len(v)):
        f[j] = (v[max(0, j - 52):j] < v[j]).mean() >= 2 / 3
    R.with_columns(pl.Series("PCH", f)).select("d", "PCH").write_parquet(OUT / "pch_fri.parquet")
    print("PCH 标记比例", round(float(f.mean()), 3))


if __name__ == "__main__":
    main()
    ctrl()
    pch_flag()
