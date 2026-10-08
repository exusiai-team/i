"""G05：宽度 × 单笔比例的"等张数"替换——rf 按最大亏损算，张数 ∝ rf / 宽度。
同样张数下，跌幅没超过长腿时盈亏几乎一样，但一次大跳空的亏损上限按宽度缩小。

对 A/B 的 IWM 1 天流（iwm_fri1、iwm_mon1），把宽 8% 换成 4% / 2%，rf 按每张最大亏损的中位比例缩放（保持张数），
看回测（真实 EOD，$25k 整数张）和到期损益公式下的跳空亏损（真实中位结构，不合成净值）。
"""
from __future__ import annotations

import numpy as np

from g_lib import STREAMS, TIERS, base_trades, fmt, panel, report, simulate, stream_trades


def med_struct(sym, wd, H, dl, w):
    """中位结构：短腿价外、宽度、权利金（均占远期），开仓 VIX ≤ 30。"""
    from g_lib import vix_ok
    xs = [(1 - p["Ks"] / p["F"][0], (p["Ks"] - p["Kl"]) / p["F"][0], -(p["m"][0] + 0.5 * p["h"][0]) / 100 / p["F"][0])
          for t, p in panel(sym)[(wd, H, dl, w)].items() if vix_ok(t)]
    return np.median(np.array(xs), axis=0)


def gap_loss(struct, g):
    """标的跌 g（正数）时，一笔按最大亏损归一的亏损（到期损益公式）。"""
    otm, wid, cr = struct
    intrinsic = min(max(g - otm, 0.0), wid)
    return (intrinsic - cr) / (wid - cr)


def variant(tier_name, repl):
    """repl[name] = 新宽度；rf 按每张最大亏损中位数的比例缩放。"""
    w = dict(TIERS[tier_name])
    streams, info = {}, []
    for n, rf in w.items():
        sym, wd, H, dl, wid, tp = STREAMS[n]
        if n in repl:
            nw = repl[n]
            ml_old = np.median([x.risk for x in base_trades(n)])
            ts = stream_trades(sym, wd, H, dl, nw)
            ml_new = np.median([x.risk for x in ts])
            rf_new = rf * ml_new / ml_old
            streams[n] = (ts, rf_new)
            info.append((n, nw, rf_new, med_struct(sym, wd, H, dl, nw)))
        else:
            streams[n] = (base_trades(n), rf)
            info.append((n, wid, rf, med_struct(sym, wd, H, dl, wid)))
    return streams, info


if __name__ == "__main__":
    for tier_name in ("A", "B"):
        print(f"\n===== 档位 {tier_name}")
        for label, repl in {"原档（宽 8%）": {}, "IWM 1 天流宽 4%": {"iwm_fri1": 0.04, "iwm_mon1": 0.04},
                            "IWM 1 天流宽 2%": {"iwm_fri1": 0.02, "iwm_mon1": 0.02}}.items():
            streams, info = variant(tier_name, repl)
            eq, done = simulate(streams)
            r = report(eq)
            tail = {g: sum(rf * gap_loss(s, g) for n, _, rf, s in info if n in ("iwm_fri1",)) for g in (0.03, 0.047, 0.08)}
            tail_m = {g: sum(rf * gap_loss(s, g) for n, _, rf, s in info if n in ("iwm_mon1", "iwm_mon2")) for g in (0.03, 0.047, 0.08)}
            print(f"{label:16s} {fmt(r)}")
            print(f"    rf：" + "，".join(f"{n} 宽{w:.0%} {rf:.1%}" for n, w, rf, _ in info if n.startswith("iwm")))
            print(f"    周末跳空（到期公式，只算 iwm_fri1）：−3% {-tail[0.03]:.1%}  −4.7% {-tail[0.047]:.1%}  −8% {-tail[0.08]:.1%}"
                  f" | 周一→周二/三：−3% {-tail_m[0.03]:.1%}  −4.7% {-tail_m[0.047]:.1%}  −8% {-tail_m[0.08]:.1%}")
