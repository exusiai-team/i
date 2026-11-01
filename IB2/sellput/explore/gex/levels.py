"""#121 第4轮 H2：IWM 的 gamma 墙在盘中是不是支撑 / 阻力？（研究层，标的 1 分钟 K 线 + 真实持仓量；不涉及期权合成）

旧探索（专题二）只看了一个 put wall、只做了"墙边就别开"，从没检验过墙本身是不是关键点位。这里直接做事件研究：
  每天的候选行权价 = 前收 ±3σd 内的全部整数行权价（IWM 行权价间距 $1）。
  触价事件：开盘在 K 上方、盘中第一次 low ≤ K（从上往下碰，"支撑"）；开盘在 K 下方、第一次 high ≥ K（"阻力"）。
  结果（u = σd·√(30/390)，30 分钟的正常波动）：
    bounce  从 K 出发先到 K ± 0.5u（支撑：先涨到 K+0.5u = 1；先跌到 K−0.5u = 0；收盘前都没到按收盘在 K 哪边）
    r30     30 分钟后相对 K 的对数收益 / u（支撑取原号、阻力取反号：正 = 被弹回）
  墙的强度（盘前已知：d 当天 06:30 的 OI × 前一日 IV，在前收处算美元 gamma；近 = 到期 ≤ 7 天、全 = ≤ 45 天）：
    gpct   该行权价的 put（支撑）/ call（阻力）gamma 在当天同侧候选里的百分位（1 = 当天最大的墙）
    top1   当天同侧最大的墙；r5 行权价是 5 的倍数（整数关口的混淆）；net 该行权价净 gamma（call − put）的符号
  零假设：墙和别的行权价一样（bounce 均值相同）。按日聚类的 OLS：bounce ~ gpct + r5 + 离开盘距离 + 时段。
输出 out/levels.parquet。在 IB2/ 下运行：uv run python -B sellput/explore/gex/levels.py"""
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))

import hive  # noqa: E402
from yfdata import daily  # noqa: E402
from scripts import spec  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
SQ = math.sqrt(2 * math.pi)


def gam(S, K, iv, T):
    s = iv * np.sqrt(T)
    d1 = (np.log(S / K) + 0.5 * s * s) / s
    return np.exp(-d1 * d1 / 2) / SQ / (S * s)


def load_bars(sym: str, a: date, b: date) -> pl.DataFrame:
    return (hive.scan("ohlc_1m", sym, a, b)
            .select(pl.col("time_key").str.to_datetime("%Y-%m-%d %H:%M:%S").alias("ts"), "open", "high", "low", "close")
            .with_columns(pl.col("ts").dt.date().alias("d"), (pl.col("ts").dt.hour().cast(pl.Int32) * 60 + pl.col("ts").dt.minute()).alias("m"))
            .filter((pl.col("d") >= a) & (pl.col("d") <= b) & (pl.col("m") > 570) & (pl.col("m") <= 960)).collect().sort("ts"))


def strike_map(ch: pl.DataFrame, d: date, S: float) -> pl.DataFrame:
    """每个行权价的 put / call 美元 gamma（每 1% 波动，× 100 乘数），近（≤ 7 天）与全（≤ 45 天）。"""
    T = (np.array([(e - d).days for e in ch["exp"].to_list()]) + 0.5) / 365
    g = gam(S, ch["K"].to_numpy(), ch["iv"].to_numpy(), T) * ch["oi"].to_numpy() * 100 * S * S * 0.01
    return (ch.with_columns(pl.Series("g", g), pl.Series("near", T * 365 <= 7.5))
            .group_by("K").agg(pl.col("g").filter(pl.col("put")).sum().alias("pg"),
                               pl.col("g").filter(~pl.col("put")).sum().alias("cg"),
                               pl.col("g").filter(pl.col("put") & pl.col("near")).sum().alias("pg7"),
                               pl.col("g").filter(~pl.col("put") & pl.col("near")).sum().alias("cg7"),
                               pl.col("oi").filter(pl.col("put")).sum().alias("poi"),
                               pl.col("oi").filter(~pl.col("put")).sum().alias("coi")))


def events(d, m, o, h, l, c, sd, sm: pl.DataFrame, prevc: float) -> list[dict]:
    u = sd * math.sqrt(30 / 390)
    b = 0.5 * u
    O = float(o[0])
    lo_k, hi_k = prevc * math.exp(-3 * sd), prevc * math.exp(3 * sd)
    cand = sm.filter((pl.col("K") >= lo_k) & (pl.col("K") <= hi_k) & ((pl.col("K") % 1) == 0))
    out = []
    for side, sub in (("sup", cand.filter(pl.col("K") < O)), ("res", cand.filter(pl.col("K") > O))):
        if sub.height < 3:
            continue
        col = "pg" if side == "sup" else "cg"
        for gc in (col, col + "7"):
            sub = sub.with_columns(((pl.col(gc).rank("average") - 1) / (pl.len() - 1)).alias(gc + "_pct"))
        top = float(sub.sort(col, descending=True)["K"][0])
        top7 = float(sub.sort(col + "7", descending=True)["K"][0])
        for r in sub.iter_rows(named=True):
            K = r["K"]
            hit = np.flatnonzero(l <= K) if side == "sup" else np.flatnonzero(h >= K)
            if not len(hit):
                continue
            i = int(hit[0])
            sgn = 1 if side == "sup" else -1
            up, dn = (K * math.exp(b), K * math.exp(-b))
            j_up = np.flatnonzero(h[i:] >= up)
            j_dn = np.flatnonzero(l[i:] <= dn)
            a_, z_ = (j_up[0] if len(j_up) else 10 ** 6), (j_dn[0] if len(j_dn) else 10 ** 6)
            if a_ == z_ == 10 ** 6:
                bo = float(c[-1] > K) if side == "sup" else float(c[-1] < K)
            elif side == "sup":
                bo = float(a_ < z_) if a_ != z_ else 0.5
            else:
                bo = float(z_ < a_) if a_ != z_ else 0.5
            k30 = min(i + 30, len(c) - 1)
            out.append(dict(d=d, side=side, K=K, m=int(m[i]), dist=math.log(K / O) / sd, bounce=bo,
                            r30=sgn * math.log(c[k30] / K) / u, rEOD=sgn * math.log(c[-1] / K) / sd,
                            gpct=r[col + "_pct"], gpct7=r[col + "7_pct"], top1=K == top, top7=K == top7,
                            r5=(K % 5) == 0, net=r["cg"] - r["pg"], g=r[col], g7=r[col + "7"],
                            oi=r["poi"] if side == "sup" else r["coi"], fri=d.weekday() == 4))
    return out


def ols_cluster(y, X, groups):
    X = np.column_stack([np.ones(len(y)), X])
    XtX = np.linalg.inv(X.T @ X)
    beta = XtX @ X.T @ y
    e = y - X @ beta
    meat = np.zeros((X.shape[1], X.shape[1]))
    for gidx in groups:
        s = X[gidx].T @ e[gidx]
        meat += np.outer(s, s)
    se = np.sqrt(np.diag(XtX @ meat @ XtX))
    return beta, beta / se


def report(x: pl.DataFrame, title: str):
    print(f"\n== {title}：{x.height} 次触价，{x['d'].n_unique()} 天")
    for side in ("sup", "res"):
        s = x.filter(pl.col("side") == side)
        if s.height < 50:
            continue
        print(f"  [{ '支撑（从上碰 put 侧）' if side == 'sup' else '阻力（从下碰 call 侧）'}] n {s.height}")
        print("   ", s.group_by(pl.col("top1").alias("当天最大墙"), pl.col("r5").alias("5的倍数"))
              .agg(pl.len().alias("n"), pl.col("bounce").mean().round(3), pl.col("r30").mean().round(3),
                   pl.col("rEOD").mean().round(3)).sort("当天最大墙", "5的倍数").to_pandas().to_string(index=False).replace("\n", "\n    "))
        s = s.with_columns((pl.col("m") // 60).alias("hr"))
        g = s.group_by("d", maintain_order=True).agg(pl.int_range(pl.len()).alias("_")).height
        days = s["d"].to_numpy()
        idx = [np.flatnonzero(days == dd) for dd in np.unique(days)]
        for yname in ("bounce", "r30"):
            for gname in ("gpct", "gpct7"):
                X = np.column_stack([s[gname].to_numpy(), s["r5"].cast(pl.Float64).to_numpy(),
                                     np.abs(s["dist"].to_numpy()), (s["m"].to_numpy() - 570) / 390])
                bt, tt = ols_cluster(s[yname].to_numpy(), X, idx)
                print(f"    {yname:6s} ~ {gname:5s}: 斜率 {bt[1]:+.3f}（t {tt[1]:+.2f}）  r5 {bt[2]:+.3f}（t {tt[2]:+.2f}）")
        del g


def main():
    a, b = date(2020, 2, 3), spec.DATA_END
    px = daily("IWM").select("date", "close").sort("date")
    dts, cl = px["date"].to_list(), px["close"].to_numpy()
    bars = load_bars("IWM", a, b)
    by = {k[0]: g for k, g in bars.group_by(["d"])}
    ch = pl.read_parquet(OUT / "chain_IWM.parquet")
    chd = {k[0]: g for k, g in ch.group_by(["d"])}
    rows = []
    for d in dts:
        if d < a or d > b or d not in by or d not in chd:
            continue
        i = dts.index(d)
        g = by[d].sort("m")
        if g.height < 300:
            continue
        sd = float(np.std(np.diff(np.log(cl[i - 21:i])), ddof=1))
        prevc = float(cl[i - 1])
        sm = strike_map(chd[d], d, prevc)
        m, o, h, l, c = (g[k].to_numpy() for k in ("m", "open", "high", "low", "close"))
        rows += events(d, m, o, h, l, c, sd, sm, prevc)
    x = pl.DataFrame(rows)
    x.write_parquet(OUT / "levels.parquet")
    report(x, "全部交易日")
    report(x.filter(pl.col("fri")), "只看周五")
    report(x.filter(pl.col("d") >= date(2024, 4, 19)), "挂牌起（2024-04-19 →）")


if __name__ == "__main__":
    main()
