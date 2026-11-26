"""#121 第4轮 H6 / H8：engine.py 各变体的口径 L 指标与判定（全部读 out/eq_*.parquet，先按 README 的顺序跑完 engine.py）。
  1 变体 vs 基档：全段 / IS / OOS 年化 / 回撤 / Calmar，硬规矩与换回 10 天（AGENTS 五.1：逐日收益领先最多 / 落后最多各 10 天换成对照当天的收益）
  2 GXP 是信息还是杠杆：UNI（统一加仓）与 RND1–20（随机挑同比例周五 × 1.4）
  3 GXP vs 不用期权数据的代理 PX*，以及 flip 改用 ≤ 45 天链（f45）后的 GXP
  4 FB 上各变体的最大回撤段（GXP 与代理的差别落在哪几周）
  5 PDPCH（put / call 持仓比高三分位 × 0.7）与随机挑 1/3 周五 × 0.7（RD1–20）
在 IB2/ 下运行：uv run python -B sellput/explore/gex/engine_report.py"""
import sys
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "sellput" / "explore" / "legs"))
from scripts import spec  # noqa: E402
from full import seg  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
W = {"全段": (spec.S0, spec.DATA_END), "IS": (spec.S0, spec.IS_END), "OOS": spec.OOS}


def eq(tag):
    return pl.read_parquet(OUT / f"eq_{tag}.parquet")


def stats_r(r, days):
    v = np.concatenate([[1.0], np.cumprod(1 + r)])
    yrs = ((days[-1] - days[0]).days + 1) / spec.YEAR_DAYS
    return v[-1] ** (1 / yrs) - 1, float(np.min(v / np.maximum.accumulate(v) - 1))


def better(c1, d1, c0, d0):
    return c1 > c0 and (d1 >= d0 or c1 / -d1 > c0 / -d0)


def verdict(e, e0) -> str:
    j = e.join(e0, on="date", suffix="_0").sort("date")
    ds = j["date"].to_list()
    r1, r0 = (j[c].pct_change().fill_null(0).to_numpy() for c in ("equity", "equity_0"))
    o = np.argsort(r1 - r0)
    rs = r1.copy()
    rs[o[:10]], rs[o[-10:]] = r0[o[:10]], r0[o[-10:]]
    (c1, d1), (c0, d0), (cs, dss) = stats_r(r1, ds), stats_r(r0, ds), stats_r(rs, ds)
    return f"硬规矩 {'过' if better(c1, d1, c0, d0) else '不过'}；换回 10 天 {cs:.1%} / {dss:.1%} → {'过' if better(cs, dss, c0, d0) else '不过'}"


def row(tag) -> str:
    e = eq(tag)
    return "  ".join(f"{k} {s['cagr']:6.1%} / {s['mdd']:6.1%} / {s['calmar']:5.2f}" for k, s in ((k, seg(e, *w)) for k, w in W.items()))


def main():
    print("== 1 变体 vs 基档（限价 = 正式口径；市价 = 去掉成交运气）")
    for base in ("g60", "fb"):
        for mk in ("", "_mkt"):
            print(f" [{'IWMWG60' if base == 'g60' else 'IWMWG60FB'} {'市价' if mk else '限价'}]")
            e0 = eq(f"{base}{mk}_BASE0")
            for v in ("BASE0", "GXN", "GXP", "PWB", "PWBP", "PDPCH"):
                print(f"  {v:6s} {row(f'{base}{mk}_{v}')}" + ("" if v == "BASE0" else f"   {verdict(eq(f'{base}{mk}_{v}'), e0)}"))

    print("\n== 2 GXP：信息还是杠杆（限价）")
    for base in ("g60", "fb"):
        g = {k: seg(eq(f"{base}_GXP"), *w) for k, w in W.items()}
        u = seg(eq(f"{base}_UNI"), *W["全段"])
        print(f" [{base}] GXP {g['全段']['cagr']:.1%} / {g['全段']['mdd']:.1%} / {g['全段']['calmar']:.2f}   UNI {u['cagr']:.1%} / {u['mdd']:.1%} / {u['calmar']:.2f}")
        for k in W:
            rn = np.array([seg(eq(f"{base}_RND{i}"), *W[k])["calmar"] for i in range(1, 21)])
            print(f"   {k}: RND×20 Calmar 中位 {np.median(rn):.2f}（{rn.min():.2f}–{rn.max():.2f}），≥ GXP 的比例 {(rn >= g[k]['calmar']).mean():.2f}")

    print("\n== 3 GXP vs 朴素代理、flip 定义扰动（限价）")
    for base in ("g60", "fb"):
        print(f" [{base}]")
        for v in ("UNI", "GXP", "PXMOM", "PXHI", "PXLV", "PXABV"):
            print(f"  {v:6s} {row(f'{base}_{v}')}")
        print(f"  GXP45  {row(f'f45{base}_GXP')}   {verdict(eq(f'f45{base}_GXP'), eq(f'{base}_BASE0'))}")

    print("\n== 4 FB 的最大回撤段")
    for v in ("BASE0", "UNI", "GXP", "PXMOM", "PXHI", "PXLV", "PXABV"):
        e = eq(f"fb_{v}")
        x = e["equity"].to_numpy()
        dd = x / np.maximum.accumulate(x) - 1
        k = int(dd.argmin())
        print(f"  {v:6s} {dd[k]:6.1%}：{e['date'][int(x[:k + 1].argmax())]} → {e['date'][k]}")
    F = pl.read_parquet(OUT / "futu_fri.parquet").select("d", "S810", "flip", "P810")
    F45 = pl.read_parquet(OUT / "futu_fri45.parquet").select("d", pl.col("flip45"))
    print(F.join(F45, on="d").filter(pl.col("d").is_between(pl.date(2023, 1, 20), pl.date(2023, 3, 10)))
          .with_columns(((pl.col("S810") / pl.col("flip") - 1) * 100).round(2).alias("离flip%")))

    print("\n== 5 PDPCH vs 随机挑 1/3 周五 × 0.7（限价全段 Calmar）")
    for base in ("g60", "fb"):
        k = np.array([seg(eq(f"{base}_RD{i}"), *W["全段"])["calmar"] for i in range(1, 21)])
        kp = seg(eq(f"{base}_PDPCH"), *W["全段"])["calmar"]
        print(f"  [{base}] PDPCH {kp:.2f}；RD×20 中位 {np.median(k):.2f}（{k.min():.2f}–{k.max():.2f}），≥ PDPCH 的比例 {(k >= kp).mean():.2f}")


if __name__ == "__main__":
    main()
