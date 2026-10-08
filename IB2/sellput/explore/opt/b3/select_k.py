"""B3 = B2 × k + 持仓尾部预算：定上限、选 k、出 README 口径结果。

1. 上限 TAIL_CAP：B2（README 口径 = 仓库现行 events.parquet 日历、$100k、slip 0.5、上一日权益定仓）
   按开仓星期几分组、在 TAIL_SCEN 每个情景下的账本历史最坏值（tail.book_worst）。即"每个时段的尾部都不比 B2 实际出现过的更差"。
   （第一版用全局一个上限，周一尾部比 B2 深 5–7pp，违反逐时段尾部不劣的要求，已弃用。）
2. 选 k（事先定的规则）：在 12 个条件（$25k/$100k/$1M × slip 0.5/1.0 × 日历 README / 补 2023-06-14）下，
   B3 在同一 CAGR 时的回撤都要比"B2 统一缩放 × k'"前沿浅（frontier_gain > 0，= 相同回撤下年化更高）；
   满足 12/12 的 k 中取最小 frontier_gain 最大者。
3. 输出 README 口径的全部指标与尾部表（B2 vs B3 的账本历史最坏）。
写 b3/out/。只读缓存、禁网（沿用 b2_gate_research.gate_lib.Offline）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
sys.path.insert(0, str(HERE.parent / "b2_gate_research"))
sys.path.insert(0, str(HERE.parent))
import gate_lib as gl  # noqa: E402
import tail  # noqa: E402

TAIL_SCEN = ((0.02, 0.02), (0.03, 0.03), (0.047, 0.047), (0.06, 0.06), (0.08, 0.08), (0.10, 0.10), (0.12, 0.12),
             (0.02, 0.01), (0.04, 0.02), (0.06, 0.03), (0.01, 0.03))
KGRID = tuple(round(1.0 + 0.02 * i, 2) for i in range(16))           # 1.00 … 1.30
UNI = tuple(round(0.6 + 0.02 * i, 2) for i in range(46))             # 统一缩放前沿 0.60 … 1.50
BASES = ("readme", "patched")


class Env:
    def __init__(self):
        self.off = gl.Offline()                       # 进程内已补 2023-06-14
        self.patched = self.off.strategy._FOMC
        self.unpatched = frozenset(self.patched - {gl.FOMC_PATCH})
        self.sym = {n: self.off.streams[n].sym for n in self.off.tier}
        self.spot = {s: {r["date"]: float(r["close"]) for r in self.off.yf_daily(s).iter_rows(named=True)}
                     for s in ("IWM", "SPY")}
        self.cal = self.off.calendar()
        self._tr = {}
        from g17_verify import sharpe_full
        self.sharpe_full = sharpe_full

    def trades(self, basis, slip, k=1.0):
        key = (basis, slip)
        if key not in self._tr:
            self.off.strategy._FOMC = self.patched if basis == "patched" else self.unpatched
            self.off._streams_cache.pop(slip, None)
            self._tr[key] = self.off.flatten(self.off.load_streams(slip))
            self.off._streams_cache.pop(slip, None)
            self.off.strategy._FOMC = self.patched
        return [x if k == 1.0 else _scaled(x, k) for x in self._tr[key]]

    def run(self, basis, slip, capital, k=1.0, caps=None):
        eq, done, cut = tail.portfolio_tail(self.trades(basis, slip, k), self.cal, gl.RISK_FRAC, capital,
                                            self.spot, self.sym, TAIL_SCEN, caps)
        return eq.with_columns(pl.col("equity") / capital), done, cut

    def metrics(self, eq):
        r = self.off.report(eq)
        return dict(cagr=r["cagr"], dd=r["dd"], worst_m=r["worst_m"], P0=r["P0"], DEV=r["DEV"], REP=r["REP"],
                    REP_dd=r["REP_dd"], IS=r["IS"], sharpe_full=self.sharpe_full(eq))


def _scaled(x, k):
    from dataclasses import replace
    return replace(x, info={**x.info, "w": x.info["w"] * k})


def frontier_dd(front, cagr):
    c, d = np.array([f[0] for f in front]), np.array([f[1] for f in front])
    o = np.argsort(c)
    return None if not c[o][0] <= cagr <= c[o][-1] else float(np.interp(cagr, c[o], d[o]))


def main():
    OUT.mkdir(exist_ok=True)
    env = Env()
    # 1. 上限
    # 按时段取 B2 的历史最坏：周五（= 周末组，账本已含周四开的仓）与周一分开；全局一个上限会让周一（B2 有余量）被填到
    # 周末的水平。取 12 个条件里最坏的一次，保证 B2 自己在任何条件下都不被削。周四不设（B2 周四账本只有 spy_thu6，
    # 它的风险在周五的检查里已计入；单独设上限只有 6–8%，会因取整把 B2 自己削掉）。
    worst = {0: [0.0] * len(TAIL_SCEN), 4: [0.0] * len(TAIL_SCEN)}
    for basis in BASES:
        for slip in gl.SLIPS:
            for cap in gl.CAPITALS:
                eq, done, _ = env.run(basis, slip, cap)
                prev = dict(zip(env.cal, np.concatenate([[1.0], eq["equity"].to_numpy()[:-1]]) * cap))
                for wd in worst:
                    w = tail.book_worst(done, env.cal, env.spot, env.sym, TAIL_SCEN, prev, weekdays={wd})
                    worst[wd] = [min(a, b) for a, b in zip(worst[wd], w)]
    caps = {wd: tuple(float(np.floor(-x * 1e4) / 1e4 + 1e-4) for x in w) for wd, w in worst.items()}   # 向上取到 1bp
    print("TAIL_CAP", caps)
    # 2. 网格
    rows = []
    for basis in BASES:
        for slip in gl.SLIPS:
            for cap in gl.CAPITALS:
                front = []
                for k in UNI:
                    m = env.metrics(env.run(basis, slip, cap, k)[0])
                    front.append((m["cagr"], m["dd"]))
                base = env.metrics(env.run(basis, slip, cap)[0])
                for k in KGRID:
                    eq, done, cut = env.run(basis, slip, cap, k, caps)
                    m = env.metrics(eq)
                    fd = frontier_dd(front, m["cagr"])
                    rows.append(dict(k=k, basis=basis, slip=slip, capital=cap, cagr=m["cagr"], dd=m["dd"],
                                     base_cagr=base["cagr"], base_dd=base["dd"], cuts=cut,
                                     gain_pp=None if fd is None else (m["dd"] - fd) * 100))
    g = pl.DataFrame(rows)
    g.write_csv(OUT / "k_grid.csv")
    s = (g.group_by("k").agg((pl.col("gain_pp") > 0).sum().alias("n_pos"), pl.col("gain_pp").min().alias("min_gain"),
                             pl.col("gain_pp").median().alias("med_gain"),
                             ((pl.col("cagr") - pl.col("base_cagr")) * 100).min().alias("min_dcagr"),
                             ((pl.col("dd") - pl.col("base_dd")) * 100).min().alias("min_ddd"),
                             ((pl.col("cagr") > pl.col("base_cagr")) & (pl.col("dd") > pl.col("base_dd"))).sum().alias("n_dual"))
         .sort("k"))
    pl.Config.set_tbl_rows(40)
    print(s)
    ok = s.filter(pl.col("n_pos") == 12)
    k_star = float(ok.sort("min_gain", descending=True)["k"][0]) if ok.height else None
    print("k*", k_star)
    res = dict(TAIL_SCEN=TAIL_SCEN, TAIL_CAP=caps, k_grid_summary=s.to_dicts(), k_star=k_star)
    # 3. README 口径
    if k_star is not None:
        rep = []
        for name, k, c in (("B2", 1.0, None), ("B3", k_star, caps)):
            for basis in BASES:
                for slip in gl.SLIPS:
                    for cap in gl.CAPITALS:
                        eq, done, cut = env.run(basis, slip, cap, k, c)
                        m = env.metrics(eq)
                        prev = dict(zip(env.cal, np.concatenate([[1.0], eq["equity"].to_numpy()[:-1]]) * cap))
                        w = tail.book_worst(done, env.cal, env.spot, env.sym, TAIL_SCEN, prev)
                        rep.append(dict(tier=name, basis=basis, slip=slip, capital=cap, cuts=cut,
                                        peak_util=float(eq["util"].max()), **m,
                                        **{f"tail_i{a:.3g}_s{b:.3g}": v for (a, b), v in zip(TAIL_SCEN, w)}))
        r = pl.DataFrame(rep)
        r.write_csv(OUT / "b3_vs_b2.csv")
        res["b3_vs_b2"] = rep
        pl.Config.set_tbl_width_chars(250)
        pl.Config.set_tbl_cols(16)
        print(r.select("tier", "basis", "slip", "capital", (pl.col("cagr") * 100).round(1), (pl.col("dd") * 100).round(2),
                       pl.col("sharpe_full").round(2), (pl.col("P0") * 100).round(0), (pl.col("DEV") * 100).round(0),
                       (pl.col("REP") * 100).round(0), (pl.col("worst_m") * 100).round(1), "cuts"))
    (OUT / "select.json").write_text(json.dumps(res, indent=1, default=str, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
