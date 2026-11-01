"""#121 第4轮 H4：put 墙是不是持有期（周五 13:30 → 周二收盘）的支撑？——短腿该不该放在墙下（研究层）

每个周五（2020 起），候选行权价 = 13:30 价格 S 下方、离 S 0.3–2.5 个持有期 σ（σd·√2.4）的整数行权价。
  破位 brk = 周二收盘（两个交易日后）< K；触及 tch = 周一 / 周二任一天日内最低 ≤ K（日线）
  墙的强度（盘前已知，同 levels.py）：gpct 该行权价 put gamma 在当天候选里的百分位（≤ 45 天）、gpct7（≤ 7 天）、
  gexp 只算周五之后最近一个到期（周一 / 周二，即我们卖的那个到期）的 put OI 百分位；opct 纯 put OI（≤ 45 天）百分位
  零假设：墙下与非墙的破位率相同。线性概率模型 + 日固定效应 + 0.2σ 距离分档 + r5（5 的倍数），按日聚类。
在 IB2/ 下运行：uv run python -B sellput/explore/gex/hold.py"""
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
from levels import IB2, OUT, load_bars, ols_cluster, strike_map  # noqa: E402

sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
from yfdata import daily  # noqa: E402
from scripts import spec  # noqa: E402


def main():
    a, b = date(2020, 2, 3), spec.DATA_END
    px = daily("IWM").select("date", "low", "close").sort("date")
    dts, lo, cl = px["date"].to_list(), px["low"].to_numpy(), px["close"].to_numpy()
    bars = load_bars("IWM", a, b).filter(pl.col("m") == 810)
    s1330 = dict(zip(bars["d"].to_list(), bars["close"].to_list()))
    ch = pl.read_parquet(Path(OUT) / "chain_IWM.parquet")
    chd = {k[0]: g for k, g in ch.group_by(["d"])}
    rows = []
    for i, d in enumerate(dts):
        if d < a or d > b or d.weekday() != 4 or d not in s1330 or d not in chd or i + 2 >= len(dts):
            continue
        S = s1330[d]
        sd = float(np.std(np.diff(np.log(cl[i - 21:i])), ddof=1))
        sh = sd * math.sqrt(2.4)
        sm = strike_map(chd[d], d, S)
        nx = chd[d].filter(pl.col("exp") > d)
        e1 = nx["exp"].min() if nx.height else None
        eo = (nx.filter((pl.col("exp") == e1) & pl.col("put")) if e1 else nx.head(0)).group_by("K").agg(pl.col("oi").sum().alias("eoi"))
        c = (sm.join(eo, on="K", how="left").with_columns(pl.col("eoi").fill_null(0))
             .filter((pl.col("K") % 1 == 0) & (pl.col("K") < S * math.exp(-0.3 * sh)) & (pl.col("K") > S * math.exp(-2.5 * sh))))
        if c.height < 4:
            continue
        c = c.with_columns([((pl.col(k).rank("average") - 1) / (pl.len() - 1)).alias(n)
                            for k, n in (("pg", "gpct"), ("pg7", "gpct7"), ("eoi", "gexp"), ("poi", "opct"))])
        mn = min(lo[i + 1], lo[i + 2])
        for r in c.iter_rows(named=True):
            K = r["K"]
            rows.append(dict(d=d, K=K, dist=math.log(S / K) / sh, gpct=r["gpct"], gpct7=r["gpct7"], gexp=r["gexp"], opct=r["opct"],
                             r5=float(K % 5 == 0), brk=float(cl[i + 2] < K), tch=float(mn <= K),
                             top=float(r["gpct"] == 1.0)))
    x = pl.DataFrame(rows)
    x.write_parquet(Path(OUT) / "hold.parquet")
    # gamma 随距离非线性变化，线性控制距离不够：用日固定效应（日内去均值）+ 0.2σ 距离分档，并另报纯 OI 排名 opct
    x = x.with_columns((pl.col("dist") * 5).floor().clip(0, 12).alias("bin"))
    for name, s in (("2020 起全部周五", x), ("2024-04-19 起", x.filter(pl.col("d") >= date(2024, 4, 19))),
                    ("IS", x.filter(pl.col("d") <= spec.IS_END))):
        days = s["d"].to_numpy()
        idx = [np.flatnonzero(days == dd) for dd in np.unique(days)]
        B = s["bin"].to_numpy()
        D = np.column_stack([(B == k).astype(float) for k in np.unique(B)[1:]])

        def dm(v):
            return v - pl.DataFrame({"d": days, "v": v}).with_columns(pl.col("v").mean().over("d").alias("m"))["m"].to_numpy()
        print(f"\n== {name}：{s['d'].n_unique()} 个周五，{s.height} 个候选行权价；破位率 {s['brk'].mean():.3f}、触及率 {s['tch'].mean():.3f}")
        for yv in ("brk", "tch"):
            out = []
            for gv in ("gpct", "gpct7", "opct", "gexp"):
                Xr = np.column_stack([s[gv].to_numpy(), s["r5"].to_numpy(), D])
                bt, tt = ols_cluster(dm(s[yv].to_numpy()), np.column_stack([dm(Xr[:, j]) for j in range(Xr.shape[1])]), idx)
                out.append(f"{gv} {bt[1]:+.4f}（t {tt[1]:+.2f}）")
            print(f"  {yv}（日固定效应 + 距离分档）: " + "  ".join(out))


if __name__ == "__main__":
    main()
