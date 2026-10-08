"""u2_i4_b 的过线候选复核（U 的晋级规则后两关 + 样本外）：账本尾部不深、邻域 Calmar 更高、REP 段不更差。

对 out/u2_i4_b.csv 里按 R2 规则过线（双优 ≥ 5/6 且前沿 6/6）的每个 (档位, 候选)：
  1. 账本尾部：6 个条件里周五 / 周一开仓日新单下完后账本在该档 11 个情景（strategy.TAIL_SCEN）下的历史最坏值（取最差条件），
     与同档基线比；任一情景深 > 0.1pp 记为"更深"。
  2. 邻域：robust.draws 40 次（权重 ±10%、上限 ±5%，$25k slip 0.5），Calmar 中位与 10% 分位对同档基线。
  3. 样本外：REP 段（开仓日 > 2025-09-24）年化 / 回撤，6 个条件中位对基线；因素倾斜的切点与方向只用 IS 选，REP 是唯一没参与选择的一段。
  4. 单一事件：去掉 2024-02-13（U 下 B4 的最差一天）所在周的新单后再比一次双优（只对 B4 父档的过线候选）。
输出 out/u2_i4_b2.csv、logs/u2_i4_b2.log。用法：python -B u2_i4_b2.py
"""
from __future__ import annotations

import sys
from datetime import date

import numpy as np
import polars as pl

import common as C
import u2_i2_bcommon as B
import u2_i2_lib as X
import u2_i4_b as M

LOG = None
WEEK_0213 = (date(2024, 2, 9), date(2024, 2, 16))


def P(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    if LOG:
        LOG.write(s + "\n")
        LOG.flush()


def find(tier, name):
    for c in M.candidates(tier):
        if c[0] == name:
            return c
    raise KeyError(name)


def rep(rows):
    return float(np.median([r["REP"] for r in rows])), float(np.median([r["REP_dd"] for r in rows]))


def main():
    S = X.S()
    df = pl.read_csv(C.OUT / "u2_i4_b.csv")
    df = df.filter((pl.col("dual") >= 5) & (pl.col("n_gain") == 6) & (pl.col("n_off") == 0))
    out = []
    for r in df.iter_rows(named=True):
        tier, name = r["cand"].split(" ", 1)
        name = name.strip()
        w0, sc0, cp0 = X.tier(tier)
        _, w, scen, caps, kw = find(tier, name)
        if kw.get("_legsel") is not None:
            P(f"{tier} {name}: legsel 跳过复核")
            continue
        base_rows, _ = B.base(tier)
        rows = X.run6(lambda s, c: X.run(w, scen, caps, s, c, **kw)[0])
        lw_b = B.ledger_worst(w0, sc0, cp0, S.TAIL_SCEN)
        lw_c = B.ledger_worst(w, scen, caps, S.TAIL_SCEN, **kw)
        deeper = {wd: max((c - b) * 100 for c, b in zip(lw_c[wd], lw_b[wd])) for wd in (4, 0)}
        nb_b, nb_c = X.nb_cal(w0, sc0, cp0), X.nb_cal(w, scen, caps, **kw)
        rb, rc = rep(base_rows), rep(rows)
        o = dict(tier=tier, cand=name, dual=r["dual"], min_gain=r["min_gain"],
                 tail_fri_deeper_pp=deeper[4], tail_mon_deeper_pp=deeper[0],
                 nb_cal=nb_c["nb_cal"], nb_cal_base=nb_b["nb_cal"], nb_p10=nb_c["nb_cal_p10"], nb_p10_base=nb_b["nb_cal_p10"],
                 rep_cagr=rc[0], rep_cagr_base=rb[0], rep_dd=rc[1], rep_dd_base=rb[1])
        if tier == "B4":
            flt = lambda tr: not (WEEK_0213[0] <= tr.t0 <= WEEK_0213[1])  # noqa: E731
            rb2 = X.run6(lambda s, c: X.run(w0, sc0, cp0, s, c, trade_filter=flt)[0])
            rc2 = X.run6(lambda s, c: X.run(w, scen, caps, s, c, trade_filter=flt, **kw)[0])
            o["dual_ex0213"] = X.dual(rc2, rb2)
        passed = (max(deeper.values()) <= 0.1 and nb_c["nb_cal"] > nb_b["nb_cal"])
        o["u_promote"] = passed
        out.append(o)
        P(f"{tier} {name}: 尾部最深多 周五 {deeper[4]:+.2f}pp 周一 {deeper[0]:+.2f}pp | 邻域 Calmar {nb_c['nb_cal']:.2f} 对 {nb_b['nb_cal']:.2f}"
          f"（p10 {nb_c['nb_cal_p10']:.2f} 对 {nb_b['nb_cal_p10']:.2f}）| REP 年化 {rc[0]:.1%} 对 {rb[0]:.1%}、回撤 {rc[1]:.1%} 对 {rb[1]:.1%}"
          + (f" | 去掉 2024-02-13 那周后双优 {o['dual_ex0213']}/6" if "dual_ex0213" in o else "")
          + f" | U 晋级后两关 {'过' if passed else '不过'}")
    B.write_csv(out, C.OUT / "u2_i4_b2.csv")


if __name__ == "__main__":
    LOG = open(C.HERE / "logs" / "u2_i4_b2.log", "w", encoding="utf-8")
    main()
