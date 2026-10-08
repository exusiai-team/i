"""U 口径重测 试错表"到期与平仓"一行的"开更远到期、提前平仓"（closeday.py，原结论：9 条流全输）。

closeday.py 已用补上 2023-06-14 的 FOMC 日历（common.fomc_days），与 U 相同；它和 U 唯一的差别是持有到期（HOLD）不扣到期处理成本：
结算价落在两行权价之间或离短腿 < 0.25% 的单，U 要按到期日 EOD 盘口 mid + slip·hs 买回短腿 + $0.65（expiry_rule.min_cost 的 MIN_0.25%）。
这一项只让"持有到期"变差、提前平仓不变，所以是对现状最不利的修正：如果补上后仍没有候选，原结论在 U 下更稳。
方法：同一面板（out/closeday_panel_<SYM>.pkl）、同一网格与选法（closeday.cells / best），只把 HOLD 的 ror 减去 min_cost / risk。
输出 out/u2_closeday.csv、out/u2_closeday_best.csv。用法：python -B u2_closeday.py
"""
from __future__ import annotations

import polars as pl

import closeday as CD
import common as C
import expiry_rule as ER

_orig = CD.replay


def replay_u(p: dict, c: int, tp, slip: float):
    r = _orig(p, c, tp, slip)
    if r is None or not r[1]:
        return r
    cost, _ = ER.min_cost(p["sym"], p["E"], p["Ks"], p["Kl"], slip, 0.0025, "min")
    risk = (p["Ks"] - p["Kl"]) * 100 + p["m"][0] + slip * p["h"][0]
    return r[0] - cost / risk, True


def main():
    pl.Config.set_tbl_rows(300); pl.Config.set_tbl_width_chars(260); pl.Config.set_float_precision(4)
    CD.replay = replay_u
    df = CD.cells()
    df.write_csv(C.OUT / "u2_closeday.csv")
    b = CD.best(df)
    b.write_csv(C.OUT / "u2_closeday_best.csv")
    print(b.select("stream", "pick", "tp", "H", "c", "n", "mean", "t", "P0", "DEV", "REP", "d_mean", "d_t", "d_P0", "d_DEV", "d_REP",
                   "consistent", "mean_slip1", "d_mean_slip1"))
    old = pl.read_csv(C.OUT / "closeday_best.csv").filter(pl.col("pick") == "current").select("stream", pl.col("mean").alias("mean_old"))
    cur = b.filter(pl.col("pick") == "current").select("stream", "mean").join(old, on="stream")
    print("现状流（持有到期）扣 U 到期成本前后的每笔 ror 均值（slip 0.5）")
    print(cur.with_columns(d_pp=(pl.col("mean") - pl.col("mean_old")) * 100))
    n_cons = df.filter((pl.col("slip") == 0.5) & pl.col("consistent")).group_by("stream").len()
    print("三段一致好于现状的格数（slip 0.5，未过 n 门槛的也计）")
    print(n_cons)


if __name__ == "__main__":
    main()
