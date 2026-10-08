"""G26：找一个"处处不差于 B"的进取档——只用 A4 的结构（IWM 周五 / 周一 1 天流宽 4%、iwm_mon2、spy_thu6），
网格搜 周五、周一、周一→周三 三个单笔比例（spy_thu6 固定 7.2%，与 B 相同），约束（都用 B 现行值做上限）：
  IS 回撤 ≥ B 的 IS 回撤；周末组、周一组在跳空 2%–12% 每一档的到期损益亏损 ≤ B（u03 口径）。
目标：IS 年化最高（$25k 整数张）。REP、$1M 只报告。"""
from __future__ import annotations

import itertools

import numpy as np

from g21_robust import bootstrap
from g25_frontier import loss_frac, run
from g_lib import report
from strategy import STREAMS, _B0

B = {n: rf * 0.9 for n, rf in _B0.items()}
G = np.linspace(0.02, 0.12, 51)


def curve(w, days):
    return np.array([-sum(rf * loss_frac(n, g) for n, rf in w.items() if STREAMS[n].weekday in days) for g in G])


BW, BM = curve(B, (3, 4)), curve(B, (0,))
rb = report(run(B, 25_000))
print(f"B（现行）：{rb['cagr']:.1%} / {rb['dd']:.1%}，IS {rb['IS']:.1%} / {rb['IS_dd']:.1%}，REP {rb['REP']:.0%}")
res = []
for f, m, m2 in itertools.product(np.arange(0.30, 0.95, 0.05), np.arange(0.10, 0.55, 0.05), (0.0, 0.07, 0.144, 0.20)):
    w = {"iwm_fri1_w4": round(f, 3), "iwm_mon1_w4": round(m, 3), "iwm_mon2": m2, "spy_thu6": 0.072}
    w = {n: v for n, v in w.items() if v > 0}
    if np.any(curve(w, (3, 4)) < BW - 1e-9) or np.any(curve(w, (0,)) < BM - 1e-9):
        continue
    r = report(run(w, 25_000))
    if r["IS_dd"] >= rb["IS_dd"] - 1e-9:
        res.append((r["IS"], w, r))
res.sort(key=lambda x: -x[0])
print(f"满足尾部约束且 IS 回撤不超过 B 的组合：{len(res)} 个；IS 最好的 5 个：")
for IS, w, r in res[:5]:
    r1m = report(run(w, 1_000_000)); _, mdd = bootstrap(run(w, 25_000))
    print(f"  {w}  $25k {r['cagr']:.1%}/{r['dd']:.1%} IS {r['IS']:.0%} REP {r['REP']:.0%}（{r['REP_dd']:.1%}） | $1M {r1m['cagr']:.1%}/{r1m['dd']:.1%}"
          f" | bootstrap 回撤中位 {np.median(mdd):.0%} 95% {np.quantile(mdd, .05):.0%}")
if res:
    w = res[0][1]
    for g in (0.03, 0.047, 0.08):
        i = int(np.argmin(np.abs(G - g)))
        print(f"  跳 −{g:.1%}：周末 {curve(w, (3, 4))[i]:.0%}（B {BW[i]:.0%}） 周一 {curve(w, (0,))[i]:.0%}（B {BM[i]:.0%}）")
