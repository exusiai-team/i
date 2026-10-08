"""U3 开仓时点拆分：把周末流的一部分从"周五收盘开、周一到期"挪到"周四收盘开、周一到期"，按 README 的晋级规则验收。

为什么：现行档周末风险全在周五收盘一次开出（iwm_fri1_w4 占 C80G / B4G / B4XG 单笔比例的大头），开仓价、隐含波动、
期限结构门槛都只取周五收盘一个点。试错表里周四相关的只有"再加一条吃余量的周四流"（加风险）和联合重配 28 条流
（加了周四→周五），没有在总风险不变的前提下把同一份周末风险分两个时点开。周四→周一多收周五一天的权利金、
也多承担周五白天的风险；分两个时点开，开仓价与门槛不再押在一个收盘上。

预先登记（看结果前写死）
  iwm_fri1_w4（周五→周一，0.20Δ / 宽 4%）单笔比例的 f 挪给 iwm_thu2_w4（周四收盘开、周一到期，同 0.20Δ / 宽 4%，
  opt/b5_fillers 缓存的真实成交，门槛 VIX ≤ 30、持有期含 FOMC 不开；周四不挂期限结构门槛），f ∈ {25%, 50%}；
  iwm_thu2_w4 在额度顺序里紧挨 iwm_fri1_w4 之前；其余流、上限、情景不变。
  周四开的仓会进周五账本（strategy 的周五组本来就含周四开的仓），所以周五尾部预算照样约束它。
验收（README 晋级规则，三条都过）：6 条件对同档 U 基线全部双优；周五 / 周一账本任一情景不深 0.1pp 以上；邻域 Calmar 中位更高。
  另报安慰剂噪声带（u3_cash.py：本金 × 1.01 时回撤约 ±0.4pp、账本约 +0.3pp）作为判读参照，不改规则。
输出 out/u3_entry.csv、logs/u3_entry.log。用法（在 ab_xasset 下）：python -B u3_entry.py
"""
from __future__ import annotations

import numpy as np
import polars as pl

import common as C
import u2_i2_lib as X
import u3_cash as K

TIERS = ("C80G", "B4G", "B4XG")
FS = (0.25, 0.5)
LOG = C.HERE / "logs" / "u3_entry.log"


def P(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(s + "\n")


def split(w: dict, f: float) -> dict:
    out = {}
    for n, v in w.items():
        if n == "iwm_fri1_w4":
            out["iwm_thu2_w4"] = v * f
            out[n] = v * (1 - f)
        else:
            out[n] = v
    return out


def main():
    LOG.write_text("", encoding="utf-8")
    ext = X.ext_trades("iwm_thu2_w4", 0.5)
    r = []
    for x in ext:
        r.append(float(x.pnl.sum()) / x.risk)
    r = np.array(r)
    P(f"[逐笔 iwm_thu2_w4，slip 0.5，未扣到期买回] n {len(r)} 均值 {r.mean():+.2%} t {r.mean() / r.std(ddof=1) * np.sqrt(len(r)):+.1f} "
      f"最差 {r.min():+.1%}")
    out = []
    for T in TIERS:
        w, sc, cp = X.tier(T)
        base = K.rows6(w, sc, cp)
        nb0 = K.nb(w, sc, cp)
        lw0 = K.ledger(w, sc, cp)
        mb = X.at(base)
        P(f"\n[{T} U 基线] {mb['cagr']:.1%} / {mb['dd']:.1%} Cal {mb['calmar']:.2f} | REP {mb['REP']:.0%} | 邻域 Cal 中位 {nb0['nb_cal']:.2f}")
        for f in FS:
            w1 = split(w, f)
            rows = K.rows6(w1, sc, cp)
            o = X.summ(rows, base)
            m = X.at(rows)
            n1 = K.nb(w1, sc, cp)
            lw = K.ledger(w1, sc, cp)
            deeper = max(max(np.array(lw[wd]) - np.array(lw0[wd])) for wd in (0, 4))
            ok = o["dual"] == 6 and deeper <= 0.001 and n1["nb_cal"] > nb0["nb_cal"]
            P(f"  f={f:.0%} {m['cagr']:.1%} / {m['dd']:.1%} Cal {m['calmar']:.2f} | P0 {m['P0']:.0%} DEV {m['DEV']:.0%} REP {m['REP']:.0%} | "
              f"双优 {o['dual']}/6 ΔCAGR 中位 {o['d_cagr'] * 100:+.1f}pp ΔDD 中位 {o['d_dd'] * 100:+.2f}pp")
            P("     账本周五（同跌 2/3/4.7/6/8/12%）：" + " ".join(f"{lw[4][j]:.1%}(基线 {lw0[4][j]:.1%})" for j in (0, 1, 2, 3, 4, 6)))
            P(f"     账本最多深 {deeper * 100:+.2f}pp；邻域 Cal 中位 {n1['nb_cal']:.2f}（基线 {nb0['nb_cal']:.2f}）→ {'过三关' if ok else '不过'}")
            out.append(dict(tier=T, f=f, cagr=m["cagr"], dd=m["dd"], calmar=m["calmar"], REP=m["REP"], dual=o["dual"],
                            d_cagr=o["d_cagr"], d_dd=o["d_dd"], ledger_deeper=deeper, nb_cal=n1["nb_cal"],
                            nb_cal_base=nb0["nb_cal"], promote=ok))
    pl.DataFrame(out).write_csv(C.OUT / "u3_entry.csv")


if __name__ == "__main__":
    main()
