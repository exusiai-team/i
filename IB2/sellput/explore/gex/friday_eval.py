"""#121 第4轮 H7：用周五当天的期权（friday.py）检验四件事（规则看结果前写定）。
  A 当天到期（e0）的墙是不是周五午后的支撑 / 阻力：12:00 的 e0 put wall / call wall，12:00 之后第一次碰到，先弹回 0.5u 还是先穿过（u = 30 分钟正常波动）；
    对照 = 同一天 12:00 价格 ±2σ 内、12:00 后也被碰到的其它整数行权价；按 12:00 时 e0 净 GEX 正负分组
  B 13:30 的 e0 状态 → 13:30 → 15:55 的走势（剩余时间 σ 单位）：方向对 e0 正 / 负 gamma、磁心 mag 偏离、离 e0 put wall；波动 |y| 对 e0 gamma 规模（相对过去 26 个周五中位数）
  C 周末释放：13:30 时当天到期 gamma 占（e0 + e1）的比例 share 越大，周五收盘后约束释放越多 → 周五收盘 → 周一收盘 / 周二收盘的 |涨跌| 与跌幅尾部、期权每笔收益（p2_1330）
    另看 e1（我们卖的那组）在 13:30 的正 / 负 gamma 与持有期尾部
  D 择时（专题二面板 p2_<HHMM>，市价、不设门槛，2021-10 起）：
    T1 钉价：13:30 磁心在价格下方超过 0.25 个剩余 σ → 15:30 开，否则 13:30
    T2 墙边负 gamma：13:30 e0 负 gamma 且价格在 e0 put wall 上方 0–0.5 个日 σ → 15:30 开，否则 13:30
  E B 的稳健性：午后已实现波动对 e0 正 gamma 回归，控制上午（09:31–13:30）已实现波动
  F B 的应用：13:30 限价单（k = 0…1，挂到 13:59；专题二 P11 面板 p2k<k>_1330，有行 = 成交）在 e0 正 / 负 gamma 下的成交率与"每个机会的价值"
  G 几点卖：按 12:00 的 e0 状态分组，12:00–15:55 各时刻卖出的每笔收益减 13:30
在 IB2/ 下运行：uv run python -B sellput/explore/gex/friday_eval.py"""
import math
import sys
from pathlib import Path

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
from levels import IB2, OUT, load_bars, ols_cluster  # noqa: E402
from futu import touch, tstat  # noqa: E402

sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
from yfdata import daily  # noqa: E402
from scripts import spec  # noqa: E402

X = pl.read_parquet(OUT / "friday.parquet")
px = daily("IWM").select("date", "close").sort("date")
dts, cl = px["date"].to_list(), px["close"].to_numpy()
bars = load_bars("IWM", X["d"].min(), X["d"].max())
by = {k[0]: g.sort("m") for k, g in bars.filter(pl.col("d").is_in(X["d"].unique().to_list())).group_by(["d"])}


def ols1(y, x):
    b, t = ols_cluster(np.asarray(y, float), np.asarray(x, float).reshape(len(y), -1), [np.array([k]) for k in range(len(y))])
    return b[1:], t[1:]


# ---------- A ----------
ev = []
for r in X.filter(pl.col("t") == 720).iter_rows(named=True):
    g = by.get(r["d"])
    if g is None or r.get("e0_pw") is None:
        continue
    g = g.filter(pl.col("m") > 720)
    h, l, c = (g[k].to_numpy() for k in ("high", "low", "close"))
    S, sd = r["S"], r["sd"]
    u = sd * math.sqrt(30 / 390)
    for K in np.arange(math.ceil(S * math.exp(-2 * sd)), math.floor(S * math.exp(2 * sd)) + 1):
        K = float(K)
        side = "sup" if K < S else "res" if K > S else None
        if side is None:
            continue
        tt = touch(side, K, h, l, c, 0.5 * u)
        if tt is None:
            continue
        wall = (side == "sup" and K == r["e0_pw"]) or (side == "res" and K == r.get("e0_cw"))
        ev.append(dict(d=r["d"], side=side, wall=wall, pos=bool(r["e0_pos"]), bounce=tt[1]))
E = pl.DataFrame(ev)
print("== A 周五午后触价：当天到期的墙 vs 其它行权价（bounce = 先弹回 0.5u 的比例）")
print(E.group_by("side", "wall", "pos").agg(pl.len().alias("n"), pl.col("bounce").mean().round(3)).sort("side", "wall", "pos").to_pandas().to_string(index=False))
for side in ("sup", "res"):
    q = E.filter(pl.col("side") == side)
    days = q["d"].to_numpy()
    Xm = np.column_stack([q["wall"].cast(pl.Float64), q["pos"].cast(pl.Float64), (q["wall"] & q["pos"]).cast(pl.Float64)])
    b, t = ols_cluster(q["bounce"].to_numpy(), Xm, [np.flatnonzero(days == x) for x in np.unique(days)])
    print(f"   {side}: 墙 {b[1]:+.3f}（t {t[1]:+.2f}）  e0 正 gamma {b[2]:+.3f}（t {t[2]:+.2f}）  墙×正 {b[3]:+.3f}（t {t[3]:+.2f}）")

# ---------- B ----------
B = X.filter(pl.col("t") == 810).sort("d")
B = B.with_columns((pl.col("e0_gabs") / pl.col("e0_gabs").rolling_median(26, min_samples=8).shift(1)).alias("g0rel"))
rows = []
for r in B.iter_rows(named=True):
    g = by.get(r["d"])
    if g is None or r.get("e0_mag") is None:
        continue
    m, c = g["m"].to_numpy(), g["close"].to_numpy()
    if 955 not in m:
        continue
    S, sd = r["S"], r["sd"]
    u = sd * math.sqrt((955 - 810) / 390)
    i = dts.index(r["d"])
    rows.append(dict(d=r["d"], y=math.log(c[m == 955][0] / S) / u, pos=float(r["e0_pos"]), xm=math.log(r["e0_mag"] / S) / u,
                     dpw=math.log(S / r["e0_pw"]) / sd if r.get("e0_pw") else None, g0rel=r["g0rel"],
                     share=r["e0_gabs"] / (r["e0_gabs"] + r["e1_gabs"]) if r.get("e1_gabs") else None,
                     e1pos=r.get("e1_pos"), mag=r["e0_mag"], S=S, sd=sd, pw=r.get("e0_pw"),
                     wk=math.log(cl[i + 1] / cl[i]) / sd if i + 2 < len(dts) else None,
                     tue=math.log(cl[i + 2] / cl[i]) / sd if i + 2 < len(dts) else None,
                     hold=math.log(cl[i + 2] / S) / sd if i + 2 < len(dts) else None))
Bd = pl.DataFrame(rows)
print(f"\n== B 13:30 的 e0 状态 → 13:30 → 15:55（{Bd.height} 个周五）")
for nm, s in (("全部", Bd), ("挂牌起", Bd.filter(pl.col("d") >= pl.date(2024, 4, 19)))):
    b, t = ols1(s["y"], s["pos"])
    b2, t2 = ols1(s["y"], s["xm"].clip(-3, 3))
    q = s.drop_nulls("g0rel")
    b3, t3 = ols1(q["y"].abs(), q["g0rel"].clip(0, 4))
    print(f"  [{nm}] 方向 ~ e0 正 gamma {b[0]:+.3f}（t {t[0]:+.2f}）；方向 ~ 磁心偏离 {b2[0]:+.3f}（t {t2[0]:+.2f}）；|y| ~ e0 gamma 规模 {b3[0]:+.3f}（t {t3[0]:+.2f}）")
    print("   ", s.group_by("pos").agg(pl.len().alias("n"), pl.col("y").mean().round(3), pl.col("y").abs().mean().round(3).alias("|y|")).sort("pos").rows())

# ---------- C ----------
p = pl.read_parquet(IB2 / "sellput/explore/timing/out/p2_1330.parquet").select("d", "ret")
C = Bd.join(p, on="d", how="left").drop_nulls(["share", "wk"])
C = C.with_columns(pl.col("share").qcut(3, labels=["低", "中", "高"]).alias("档"))
print(f"\n== C 周末释放：13:30 当天到期 gamma 占比 share（中位 {C['share'].median():.2f}）")
print(C.group_by("档").agg(pl.len().alias("n"), pl.col("share").mean().round(2), pl.col("wk").abs().mean().round(3).alias("|周五→周一|"),
                           pl.col("tue").abs().mean().round(3).alias("|周五→周二|"), (pl.col("hold") < -1.5).mean().round(3).alias("hold<-1.5σ"),
                           pl.col("ret").mean().round(4), pl.col("ret").quantile(0.05).round(3).alias("ret_p5")).sort("档").to_pandas().to_string(index=False))
for nm, s in (("全部", C), ("挂牌起", C.filter(pl.col("d") >= pl.date(2024, 4, 19))), ("IS", C.filter(pl.col("d") <= spec.IS_END))):
    b, t = ols1(s["wk"].abs(), s["share"])
    q = s.drop_nulls("ret")
    b2, t2 = ols1(q["ret"], q["share"])
    print(f"  [{nm}] |周五→周一| ~ share {b[0]:+.3f}（t {t[0]:+.2f}）；期权 ret ~ share {b2[0]:+.3f}（t {t2[0]:+.2f}，n {q.height}）")
print("  e1（卖的那组）13:30 正 / 负 gamma：")
print("  ", C.drop_nulls("e1pos").group_by("e1pos").agg(pl.len().alias("n"), (pl.col("hold") < -1.5).mean().round(3).alias("hold<-1.5σ"),
                                                      pl.col("ret").mean().round(4), pl.col("ret").quantile(0.05).round(3).alias("ret_p5")).sort("e1pos").rows())

# ---------- D ----------
panel = pl.concat([pl.read_parquet(IB2 / f"sellput/explore/timing/out/p2_{t}.parquet").select("d", "ret").with_columns(pl.lit(t).alias("t"))
                   for t in ("1330", "1530")])
R = panel.pivot(on="t", index="d", values="ret")
D = Bd.join(R, on="d", how="inner").drop_nulls(["1330", "1530"])
tau = math.sqrt((955 - 810) / 390)
D = D.with_columns((pl.col("xm") < -0.25).alias("T1"),
                   ((pl.col("pos") == 0) & pl.col("dpw").is_not_null() & (pl.col("dpw") > 0) & (pl.col("dpw") < 0.5)).alias("T2"))
print(f"\n== D 择时（{D.height} 个周五，期权每笔收益，市价）")
for nm, s in (("全部", D), ("IS", D.filter(pl.col("d") <= spec.IS_END)), ("挂牌起", D.filter(pl.col("d") >= pl.date(2024, 4, 19)))):
    out = [f"  [{nm}] n {s.height}  13:30 {s['1330'].mean():.4f}"]
    for k in ("T1", "T2"):
        v = np.where(s[k].to_numpy(), s["1530"].to_numpy(), s["1330"].to_numpy())
        mu, t = tstat(v - s["1330"].to_numpy())
        sub = s.filter(pl.col(k))
        out.append(f"{k} 触发 {sub.height}：{v.mean():.4f}（对 13:30 {mu:+.4f}，t {t:+.2f}；触发日 15:30 − 13:30 = {(sub['1530'] - sub['1330']).mean():+.4f}）")
    print("\n   ".join(out))

# ---------- E ----------
rows = []
for r in X.filter(pl.col("t") == 810).drop_nulls(["e0_pos"]).iter_rows(named=True):
    g = by.get(r["d"])
    if g is None:
        continue
    m, c = g["m"].to_numpy(), g["close"].to_numpy()
    if 955 not in m or 810 not in m:
        continue
    k0, k1 = int(np.flatnonzero(m == 810)[0]), int(np.flatnonzero(m == 955)[0])
    rows.append(dict(d=r["d"], pos=float(r["e0_pos"]), am=np.diff(np.log(c[: k0 + 1])).std() * math.sqrt(390) / r["sd"],
                     pm=np.diff(np.log(c[k0: k1 + 1])).std() * math.sqrt(390) / r["sd"]))
Y = pl.DataFrame(rows)
print("\n== E 午后已实现波动（日 σ 单位）~ e0 正 gamma + 上午已实现波动")
print("  ", Y.group_by("pos").agg(pl.len(), pl.col("am").mean().round(3).alias("上午RV"), pl.col("pm").mean().round(3).alias("午后RV")).sort("pos").rows())
for nm, s in (("全部", Y), ("挂牌前", Y.filter(pl.col("d") < pl.date(2024, 4, 19))), ("挂牌起", Y.filter(pl.col("d") >= pl.date(2024, 4, 19)))):
    b, t = ols1(s["pm"], np.column_stack([s["pos"].to_numpy(), s["am"].to_numpy()]))
    print(f"  [{nm}] e0 正 gamma {b[0]:+.3f}（t {t[0]:+.2f}）  上午RV {b[1]:+.3f}（t {t[1]:+.2f}）  n {s.height}")

# ---------- F ----------
TM = IB2 / "sellput/explore/timing/out"
G0 = X.filter(pl.col("t") == 810).select("d", "e0_pos").drop_nulls()
M = pl.read_parquet(TM / "p2_1330.parquet").select("d", pl.col("ret").alias("mkt")).join(G0, on="d")
print(f"\n== F 13:30 限价成交（{M.height} 个周五）：成交率 / 每个机会的价值（没成交记 0）/ 市价")
for k in ("0", "0.25", "0.5"):
    L = pl.read_parquet(TM / f"p2k{k}_1330.parquet").select("d", pl.col("ret").alias("lim"))
    x = M.join(L, on="d", how="left").with_columns(pl.col("lim").is_not_null().alias("fill"), pl.col("lim").fill_null(0).alias("val"))
    line = [f"  k = {k:4s}"]
    for p in (False, True):
        q = x.filter(pl.col("e0_pos") == p)
        mu, t = tstat((q["val"] - q["mkt"]).to_numpy())
        line.append(f"{'正' if p else '负'} gamma 成交率 {q['fill'].mean():.3f}，限价 − 市价 {mu:+.4f}（t {t:+.2f}）")
    print("  ".join(line))

# ---------- G ----------
SL = ["1200", "1230", "1300", "1330", "1400", "1430", "1500", "1530", "1555"]
Rg = pl.concat([pl.read_parquet(TM / f"p2_{t}.parquet").select("d", "ret").with_columns(pl.lit(t).alias("t")) for t in SL]).pivot(on="t", index="d", values="ret")
Xg = Rg.join(X.filter(pl.col("t") == 720).select("d", pl.col("e0_pos").alias("pos12")), on="d").drop_nulls()
print("\n== G 几点卖：各时刻 − 13:30 的每笔收益（t），按 12:00 的 e0 状态")
for nm, s in (("挂牌前", Xg.filter(pl.col("d") < pl.date(2024, 4, 19))), ("挂牌起", Xg.filter(pl.col("d") >= pl.date(2024, 4, 19)))):
    for p in (True, False):
        q = s.filter(pl.col("pos12") == p)
        line = [f"  [{nm} {'正' if p else '负'} n {q.height}] 13:30 {q['1330'].mean():.4f}"]
        for t in SL:
            if t != "1330":
                mu, tt = tstat((q[t] - q["1330"]).to_numpy())
                line.append(f"{t[:2]}:{t[2:]} {mu:+.4f}({tt:+.1f})")
        print("  ".join(line))
