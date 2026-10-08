"""B4 vs B4L 细网格尾部支配：book_worst 在细情景网格上逐组（周末 wd4 / 周一 wd0）比较。
账户本身仍用官方 TAIL_SCEN 与 TAIL_CAP 回测（路径与 verify 一致）；细网格只用于事后评估账本最坏值。
注意：两档都用 B4 的 11 个情景上限，所以这里的 B4L 是"不加细网格上限"的那一版（已否，正式 B4L 见 strategy.TAIL_CAP["B4L"]）。
输出 out/tail_grid.csv（每行 一个 tier|capital|group|scenario）、out/tail_grid_summary.txt。"""
from __future__ import annotations
import csv
import numpy as np
from lib import run, tier_defs, CAL, SPOT, S, Gates, tail, OUT

XS = [round(0.005 * i, 4) for i in range(1, 25)]
SC = [(f"a_same_{x:.3f}", x, x) for x in XS] + [(f"b_half_{x:.3f}", x, x / 2) for x in XS] + \
     [(f"c_iwm1_spy{s:.2f}", 0.01, s) for s in (0.02, 0.03, 0.04)]
SCEN = tuple((a, b) for _, a, b in SC)
THR = 0.005


def worst(tier, cap):
    defs, w = tier_defs(tier)
    eq, done, cut = run(defs, w, 0.5, cap, Gates(), S.tail_scen("B4"), S.TAIL_CAP["B4"])
    sym = {n: S.STREAMS[n].sym for n in S.STREAMS}
    prev = dict(zip(CAL, np.concatenate([[1.0], eq["equity"].to_numpy()[:-1]]) * cap))
    return {g: tail.book_worst(done, CAL, SPOT, sym, SCEN, prev, weekdays=wd) for g, wd in (("weekend", {4}), ("monday", {0}))}


def main():
    rows, lines = [], []
    for cap in (25_000, 100_000, 1_000_000):
        W = {t: worst(t, cap) for t in ("B4", "B4L")}
        for g in ("weekend", "monday"):
            deeper, shallower = [], []
            for k, (name, a, b) in enumerate(SC):
                v4, vl = W["B4"][g][k], W["B4L"][g][k]
                rows.append(dict(capital=cap, group=g, scen=name, iwm=a, spy=b, B4=v4, B4L=vl, excess_pp=(v4 - vl) * 100))
                ex = (v4 - vl) * 100                       # >0: B4L 更深
                if ex > THR * 100:
                    deeper.append((name, round(ex, 2)))
                elif ex < -1e-9:
                    shallower.append((name, round(ex, 2)))
            allex = [(r["excess_pp"], r["scen"]) for r in rows if r["capital"] == cap and r["group"] == g]
            mx = max(allex)
            l = (f"{cap:>8} {g:8s} deeper>0.5pp: {len(deeper)} {deeper} | max excess {mx[0]:.2f}pp @ {mx[1]} | "
                 f"B4L shallower: {len(shallower)} (max {min([e for _, e in shallower], default=0):.2f}pp)")
            print(l)
            lines.append(l)
    with (OUT / "tail_grid.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    (OUT / "tail_grid_summary.txt").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
