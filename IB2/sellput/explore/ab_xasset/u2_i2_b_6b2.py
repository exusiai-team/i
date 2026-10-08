"""6b 补充：CPI 规则在 6 个条件里对 B4 / B4L 过线的"原因"是什么？（没有新候选，只拆解 6ab 里已出的结果）
  1) 被剔除的单：按流统计 CPI 单与非 CPI 单的每单位风险收益 ror（slip 0.5、U 的 build，含 RUTW 补位与到期成本，未定仓）；单独列 2024-02-12 开的周一→周二单；
  2) B4+CPI / B4L+CPI 的最差一天（日期、跌幅），B4 / B4G 对照；
  3) 账本尾部：周一组在 TAIL_SCEN 各情景的 6 条件历史最坏，B4 + CPI 与 B4G 对照（CPI 规则只剔掉日历上的事件，非事件的周一跳空仍在 B4 的深周一账本里）；
  4) 安慰剂：把 CPI 日期整体平移 +7 / +14 / +21 个日历天（星期几不变、数量不变）后同样剔单，$25k slip 0.5 对 B4 的 ΔCAGR / ΔDD。
输出 out/u2_i2_b6b2.log。
"""
from __future__ import annotations

from datetime import timedelta

import numpy as np

import common as C
import u2_i2_bcommon as B
import u2_i2_lib as X


def main():
    S = X.S()
    fh = open(C.OUT / "u2_i2_b6b2.log", "w", encoding="utf-8")

    def P(s):
        print(s, flush=True)
        fh.write(s + "\n")
        fh.flush()

    cpi = B.cpi_days()
    has = lambda tr, days: any(tr.t0 < d <= tr.legs[0].exp for d in days)  # noqa: E731

    # 1) ror：B4 的全部流（含补位）逐单位风险收益
    w4, sc4, cp4 = X.tier("B4")
    trs, sym = X.build(w4, 0.5)
    grp = {}
    for tr in trs:
        n = tr.info["stream"].replace("~rutw", "")
        key = n
        ror = float(tr.pnl.sum()) / tr.risk
        grp.setdefault((key, has(tr, cpi)), []).append((tr.t0, ror))
    P("1) 每单位风险收益（ror，%，按开仓日聚合不做，单笔均值）：流 | 非CPI n 均值 | CPI n 均值")
    for n in w4:
        a, b = grp.get((n, False), []), grp.get((n, True), [])
        f = lambda x: f"{len(x):3d} {np.mean([r for _, r in x]) * 100:+6.2f}%" if x else "  0     -  "  # noqa: E731
        P(f"  {n:14s} {f(a)} | {f(b)}")
    # 2024-02-12 周一→周二单
    for tr in trs:
        if str(tr.t0) == "2024-02-12":
            P(f"  2024-02-12 {tr.info['stream']:20s} ror {tr.pnl.sum() / tr.risk * 100:+.1f}%")

    # 2) 最差一天
    def worst(label, w, sc, cp, **kw):
        eq = X.run(w, sc, cp, 0.5, 25_000, **kw)[0]
        v = eq["equity"].to_numpy()
        r = v[1:] / v[:-1] - 1
        i = int(r.argmin())
        P(f"2) {label:12s} 最差一天 {eq['date'][i + 1]} {r[i]:.1%}")

    tf = lambda tr: not has(tr, cpi)  # noqa: E731
    worst("B4", w4, sc4, cp4)
    worst("B4+CPI", w4, sc4, cp4, trade_filter=tf)
    wl, scl, cpl = X.tier("B4L")
    worst("B4L+CPI", wl, scl, cpl, trade_filter=tf)
    wg, scg, cpg = X.tier("B4G")
    worst("B4G", wg, scg, cpg)
    worst("B4G+CPI", wg, scg, cpg, trade_filter=tf)

    # 3) 周一 / 周五账本尾部
    scen = S.TAIL_SCEN
    P("3) 尾部情景(IWM,SPY): " + " ".join(f"{a:.3g}/{b:.3g}" for a, b in scen))
    for lab, (w, sc, cp, kw) in {"B4": (w4, sc4, cp4, {}), "B4+CPI": (w4, sc4, cp4, {"trade_filter": tf}),
                                  "B4G": (wg, scg, cpg, {}), "B4G+CPI": (wg, scg, cpg, {"trade_filter": tf})}.items():
        lw = B.ledger_worst(w, sc, cp, scen, **kw)
        for wd in (0, 4):
            P(f"  账本最坏 {lab:8s} wd{wd}: " + " ".join(f"{x:.3f}" for x in lw[wd]))

    # 4) 安慰剂
    P("4) 安慰剂：CPI 日期平移后同样剔单，$25k slip 0.5（对 B4 / B4G 原样）")
    m0 = X.metrics(X.run(w4, sc4, cp4, 0.5, 25_000)[0])
    m0g = X.metrics(X.run(wg, scg, cpg, 0.5, 25_000)[0])
    for sh in (0, 7, 14, 21, -7, -14):
        days = frozenset(d + timedelta(days=sh) for d in cpi)
        f = lambda tr, days=days: not has(tr, days)  # noqa: E731
        m = X.metrics(X.run(w4, sc4, cp4, 0.5, 25_000, trade_filter=f)[0])
        mg = X.metrics(X.run(wg, scg, cpg, 0.5, 25_000, trade_filter=f)[0])
        P(f"  平移 {sh:+3d} 天: B4 {m['cagr']:.1%}/{m['dd']:.1%}（ΔCAGR {(m['cagr'] - m0['cagr']) * 100:+.1f}pp ΔDD {(m['dd'] - m0['dd']) * 100:+.1f}pp）"
          f" | B4G {mg['cagr']:.1%}/{mg['dd']:.1%}（ΔCAGR {(mg['cagr'] - m0g['cagr']) * 100:+.1f}pp ΔDD {(mg['dd'] - m0g['dd']) * 100:+.1f}pp）")
    n_all = len(trs)
    n_skip = sum(has(tr, cpi) for tr in trs)
    P(f"B4 全部成交候选 {n_all} 单，持有期含 CPI {n_skip} 单（{n_skip / n_all:.0%}）")
    nb = X.nb_cal(w4, sc4, cp4, trade_filter=tf)
    nb0 = X.nb_cal(w4, sc4, cp4)
    nbg = X.nb_cal(wg, scg, cpg)
    P(f"邻域 Calmar 中位：B4+CPI {nb['nb_cal']:.2f}（p10 {nb['nb_cal_p10']:.2f} 回撤 {nb['nb_dd']:.1%}）；B4 {nb0['nb_cal']:.2f}（p10 {nb0['nb_cal_p10']:.2f}）；B4G {nbg['nb_cal']:.2f}（p10 {nbg['nb_cal_p10']:.2f} 回撤 {nbg['nb_dd']:.1%}）")


if __name__ == "__main__":
    main()
