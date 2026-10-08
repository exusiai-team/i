"""口径 U 重跑 spread_SOXL.ipynb 第 8 节：29 组单项敏感度 + 90 组参数邻域（排名 / 秩相关 / 研发段前 10% 的样本外 / 只按研发段挑的最优组）。

问题：笔记说"FINAL 在 90 组里按较差段 Sharpe 排第 14，两段秩相关 -0.12，研发段前 10% 到报告段只有 0.86"，这些在 U 下还成立吗？
方法：notebook 的取数（nb：2024-01-02 起，DEV / REP 两段，较差段 = min(DEV, REP) Sharpe，原样复现 notebook）；另给 local（含 P0，较差段 = min(P0, DEV, REP)）。
  每组各跑 old / U，old 应复现 notebook 的 90 组排名。
输出：u2_neigh_grid.csv（90 组 × basis × bundle）、u2_neigh_sens.csv（29 组敏感度）、u2_neigh_stats.csv（排名 / 秩相关 / 前 10% 样本外 / 最优组）。
用法（在 IB2/sellput/explore/spread 下）：
  PYTHONUTF8=1 ../../../../.venv/Scripts/python.exe -B u2_neighborhood.py > u2_neighborhood.log 2>&1
"""
import itertools
from u2_common import *

DTE = {14: (11, 14, 18), 21: (18, 21, 25), 30: (25, 30, 35)}
G = [(f"VRP>={v:g} {d}d D{s:g}/{l:g}", {"vrp": v, "dte": DTE[d], "delta": s, "long_delta": l})
     for v, d, s, l in itertools.product((0.10, 0.125, 0.15, 0.175, 0.20), DTE, (0.275, 0.30, 0.325), (0.05, 0.10))]
FINAL_LABEL = "VRP>=0.15 21d D0.3/0.1"

V = [("最终参数", {})]
V += [(f"成交 slip={s}", {"slip": s}) for s in (0.0, 0.25, 0.75, 1.0)]
V += [("不做 VRP 过滤", {"vrp": None})] + [(f"VRP >= {v}", {"vrp": v}) for v in (0.10, 0.20)]
V += [(f"短腿 D{d}", {"delta": d}) for d in (0.25, 0.35)] + [(f"长腿 D{d}", {"long_delta": d}) for d in (0.05, 0.15)]
V += [(f"短腿至少价外 {x:.0%}", {"min_otm": x}) for x in (0.08, 0.10, 0.12)]
V += [("10 天到期", {"dte": (8, 10, 14)}), ("14 天到期", {"dte": (11, 14, 18)}), ("30 天到期", {"dte": (25, 30, 35)})]
V += [(f"止盈 {x:.0%}", {"tp": x}) for x in (0.5, 0.9)] + [("不止盈、持有到期", {"tp": None})]
V += [("旧 FINAL：14 天 长腿 0.10D 止盈 50%", {"dte": (11, 14, 18), "long_delta": 0.10, "tp": 0.5})]
V += [("止损：亏 1x 权利金", {"sl": 1.0}), ("止损：亏 2x 权利金", {"sl": 2.0}), ("止损：收盘跌破短腿", {"stop_buf": 0.0})]
V += [("短腿流动性放宽：量>=50、价差<=30%", {"min_vol": 50, "max_rel_spread": 0.30})]
V += [("长腿成交量不设下限", {"min_vol_long": 0}), ("长腿成交量>=200", {"min_vol_long": 200})]
V += [("单笔 5% / 合计 30%", {"risk": 0.05, "max_risk": 0.30}), ("单笔 12% / 合计 60%", {"risk": 0.12, "max_risk": 0.60})]


def run(label, kw, bundle, u, group):
    kw = dict(kw)
    vrp = kw.pop("vrp", SP.FINAL_VRP)
    r = seg_row(label, replace(F, **kw), vrp, False, u, bundle, full=False, extra=dict(group=group, bundle=bundle, basis="U" if u else "old"))
    return r


rows = []
for bundle in ("nb", "local"):
    for u in (False, True):
        for label, kw in G:
            rows.append(run(label, kw, bundle, u, "grid90"))
        for label, kw in V:
            rows.append(run(label, kw, bundle, u, "sens29"))
df = pl.DataFrame(rows, infer_schema_length=None)
df = df.with_columns(pl.when(pl.col("bundle") == "nb").then(pl.min_horizontal("sh_DEV", "sh_REP"))
                     .otherwise(pl.min_horizontal("sh_P0", "sh_DEV", "sh_REP")).alias("sh_worse"))
df.filter(pl.col("group") == "grid90").write_csv(HERE / "u2_neigh_grid.csv")
df.filter(pl.col("group") == "sens29").write_csv(HERE / "u2_neigh_sens.csv")

stats = []
for bundle in ("nb", "local"):
    for basis in ("old", "U"):
        g = (df.filter((pl.col("group") == "grid90") & (pl.col("bundle") == bundle) & (pl.col("basis") == basis))
             .sort("sh_worse", descending=True).with_row_index("rank", offset=1))
        top = g.filter(pl.col("sh_DEV") >= pl.col("sh_DEV").quantile(0.9))
        oos = g.sort("sh_DEV", descending=True).head(1).row(0, named=True)
        fin = g.filter(pl.col("name") == FINAL_LABEL).row(0, named=True)
        best = g.row(0, named=True)
        stats.append(dict(bundle=bundle, basis=basis, n=g.height,
                          both_pos=float(((g["ret_DEV"] > 0) & (g["ret_REP"] > 0)).mean()),
                          both_sh_gt05=float(((g["sh_DEV"] > 0.5) & (g["sh_REP"] > 0.5)).mean()),
                          worse_median=float(g["sh_worse"].median()), spearman_dev_rep=float(g.select(pl.corr("sh_DEV", "sh_REP", method="spearman")).item()),
                          final_rank=int(fin["rank"]), final_worse=fin["sh_worse"], top_n=top.height, top_rep_median=float(top["sh_REP"].median()),
                          all_rep_median=float(g["sh_REP"].median()),
                          best_name=best["name"], best_worse=best["sh_worse"], best_cagr_dev=best["cagr_DEV"], best_cagr_rep=best["cagr_REP"],
                          oos_name=oos["name"], oos_sh_dev=oos["sh_DEV"], oos_cagr_rep=oos["cagr_REP"], oos_dd_rep=oos["dd_REP"], oos_sh_rep=oos["sh_REP"]))
st = pl.DataFrame(stats, infer_schema_length=None)
st.write_csv(HERE / "u2_neigh_stats.csv")

if __name__ == "__main__":
    pl.Config.set_tbl_rows(300); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(300); pl.Config.set_float_precision(3)
    print(st)
    for bundle in ("nb", "local"):
        for basis in ("old", "U"):
            g = (df.filter((pl.col("group") == "grid90") & (pl.col("bundle") == bundle) & (pl.col("basis") == basis))
                 .sort("sh_worse", descending=True).with_row_index("rank", offset=1))
            print(f"== top 15 grid90 {bundle} {basis}")
            print(g.select("rank", "name", "sh_worse", "sh_DEV", "sh_REP", "cagr_DEV", "cagr_REP", "dd_DEV", "dd_REP").head(15))
    print(df.filter((pl.col("group") == "sens29") & (pl.col("bundle") == "nb")).select(
        "name", "basis", "cagr_DEV", "dd_DEV", "sh_DEV", "cagr_REP", "dd_REP", "sh_REP", "sh_worse", "n_DEV", "n_REP").sort("name", "basis"))
