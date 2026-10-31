"""专题二·深入 PLAN 补漏：头脑风暴 #3（偏斜触发）、#8（成交概率模型取代固定 k）、#10（事件日）。都在扩样本真实期权面板上（panel2.py）。
  #3  SKUP = 12:00 起，偏斜（Δ0.10 put IV − 平价 IV）比 12:00 高 ≥ 1 个点就卖；SKHI = 13:00 起偏斜创当天窗口新高就卖；到 15:30 不触发就 15:30
  #8  13:30 下限价单，k ∈ {0, 0.25, 0.5, 0.75, 1}（P2_K 面板，挂到 13:59，没成交不补）：
        每个机会的价值 = 成交时的 ret，没成交记 0（现行不补单）或记 14:00 市价单的 ret（补单）；
        逆向选择 = 市价单 ret 在"限价成交的天"与"没成交的天"之差；
        模型：按 13:30 的状态（两腿半价差 / 权利金 三分位 × 13:30 前 30 分钟涨跌正负）分格，训练年里每格挑价值最高的 k，按年向前滚动用到测试年，对固定 k = 0.5 配对比
  #10 非农日（周五 8:30 公布；用"每月第一个周五"近似，少数月份公布日不同）：上午 / 午后 / 尾盘的 ret 形状，与其余周五做差中差
在 IB2/ 下运行：python -B sellput/explore/timing/plan_gaps.py"""
import math
import sys
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from plan_eval import WIN, load, tstat, wide  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
KS = ("0", "0.25", "0.5", "0.75", "1")


def p3(x):
    print("#3 偏斜触发（相对窗口随机时刻的配对差）")
    keep = wide(x, "ret").drop_nulls()["d"]
    y = x.filter(pl.col("d").is_in(keep.implode())).with_columns((pl.col("iv_10") - pl.col("iv_atm")).alias("skew"))
    R, S = wide(y, "ret"), wide(y, "skew")
    rr, ss = R.select(WIN).to_numpy(), S.select(WIN).to_numpy()
    base = rr.mean(1)
    last, i13 = len(WIN) - 1, WIN.index("1300")

    def run(rule):
        return np.array([r[rule(s)] for r, s in zip(rr, ss)])

    def skup(s):
        for j in range(1, last):
            if np.isfinite(s[j]) and np.isfinite(s[0]) and s[j] - s[0] >= 0.01:
                return j
        return last

    def skhi(s):
        for j in range(i13, last):
            if np.isfinite(s[j]) and s[j] >= np.nanmax(s[: j + 1]):
                return j
        return last
    for name, f in (("SKUP", skup), ("SKHI", skhi)):
        print(f"  {name}: {tstat(run(f) - base)}")


def p8(x):
    print("\n#8 成交概率模型（13:30 限价，挂到 13:59）")
    mk = x.filter(pl.col("t") == "1330").select("d", pl.col("ret").alias("r_mkt"), "hs_s", "hs_l", "open_net", "z_30", "yr")
    ch = x.filter(pl.col("t") == "1400").select("d", pl.col("ret").alias("r_chase"))
    base = mk.join(ch, on="d", how="left").with_columns(((pl.col("hs_s") + pl.col("hs_l")) / -pl.col("open_net")).alias("cost"))
    for k in KS:
        lim = pl.read_parquet(OUT / f"p2k{k}_1330.parquet").select("d", pl.col("ret").alias(f"r_{k}"))
        base = base.join(lim, on="d", how="left")
    rows = []
    for k in KS:
        c = pl.col(f"r_{k}")
        f = base[f"r_{k}"].is_not_null()
        rows.append(dict(k=k, fill=round(float(f.mean()), 3),
                         ret_if_fill=round(float(base.filter(f)[f"r_{k}"].mean()), 4),
                         v_nochase=round(float(base.select(c.fill_null(0.0)).to_series().mean()), 4),
                         v_chase=round(float(base.select(pl.coalesce(c, pl.col("r_chase"), pl.lit(0.0))).to_series().mean()), 4),
                         improve=round(float(base.filter(f).select(c - pl.col("r_mkt")).to_series().mean()), 4),
                         adverse=round(float(base.filter(f)["r_mkt"].mean() - base.filter(~f)["r_mkt"].mean()), 4) if (~f).any() else None))
    print("  fill 成交率；ret_if_fill 成交时每笔；v_nochase / v_chase 每个机会的价值（没成交记 0 / 14:00 市价补）；")
    print("  improve 同一天限价比市价多收（成交的天）；adverse 成交的天 − 没成交的天的市价 ret（负 = 逆向选择：好日子成交不了）")
    print(pl.DataFrame(rows))
    # 状态分格的 k 选择，按年向前滚动
    q = base["cost"].quantile(1 / 3), base["cost"].quantile(2 / 3)
    b = base.with_columns((pl.when(pl.col("cost") <= q[0]).then(0).when(pl.col("cost") <= q[1]).then(1).otherwise(2) * 2
                           + (pl.col("z_30").fill_null(0) >= 0).cast(pl.Int32)).alias("cell"))
    for mode in ("nochase", "chase"):
        val = {k: (b.select(pl.col(f"r_{k}").fill_null(0.0)) if mode == "nochase"
                   else b.select(pl.coalesce(pl.col(f"r_{k}"), pl.col("r_chase"), pl.lit(0.0)))).to_series().to_numpy() for k in KS}
        cell, yr = b["cell"].to_numpy(), b["yr"].to_numpy()
        diff = []
        for Y in (2023, 2024, 2025, 2026):
            tr, te = yr < Y, yr == Y
            pick = {c: max(KS, key=lambda k: val[k][tr & (cell == c)].mean() if (tr & (cell == c)).any() else -9) for c in range(6)}
            v = np.array([val[pick[c]][i] for i, c in zip(np.flatnonzero(te), cell[te])])
            diff.append(v - val["0.5"][te])
        print(f"  按状态挑 k（{mode}），测试 2023–2026 对固定 k = 0.5：{tstat(np.concatenate(diff))}")


def p10(x):
    print("\n#10 非农日（每月第一个周五）")
    w = (x.pivot(on="t", index="d", values="ret").drop_nulls()
         .with_columns((pl.col("d").dt.day() <= 7).alias("nfp"),
                       pl.mean_horizontal([f"{h}{m}" for h in ("10", "11") for m in ("00", "10", "20", "30", "40", "50")]).alias("am"),
                       pl.mean_horizontal(WIN).alias("pm"),
                       pl.mean_horizontal("1500", "1510", "1520", "1530").alias("late")))
    for lab, f in (("非农", pl.col("nfp")), ("其余", ~pl.col("nfp"))):
        s = w.filter(f)
        print(f"  {lab}: n {s.height}  午后 − 上午 {tstat((s['pm'] - s['am']).to_numpy())}  尾盘 − 13:30 {tstat((s['late'] - s['1330']).to_numpy())}")
    a, b = w.filter(pl.col("nfp")), w.filter(~pl.col("nfp"))
    for name, col in (("午后 − 上午", ("pm", "am")), ("尾盘 − 13:30", ("late", "1330"))):
        da, db = (a[col[0]] - a[col[1]]).to_numpy(), (b[col[0]] - b[col[1]]).to_numpy()
        se = math.sqrt(da.var(ddof=1) / len(da) + db.var(ddof=1) / len(db))
        print(f"  差中差 {name}：{da.mean() - db.mean():+.4f}  t {(da.mean() - db.mean()) / se:+.2f}")


def main():
    x = load()
    p3(x)
    p8(x)
    p10(x)


if __name__ == "__main__":
    main()
