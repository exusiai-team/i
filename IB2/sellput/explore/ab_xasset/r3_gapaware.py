"""R3：按补缺口口径的教训重配周一 / 周末——周一→周二流降权，再在原尾部预算内整体放大。

问题：补缺口口径下各档的回撤全部来自 2024-02-13 一天（gapfill.csv 的 worst_day），也就是周一账本在 IWM 跌 4% 时的亏损。
A/B 的周一→周二权重（iwm_mon1 / iwm_mon1_w4）是在没有这一天的样本上选的；而长历史里周一→周二跌 ≥ 3% 每年 0.89 次，
多于过了期限结构门槛的周末（0.47 次），跨标的里这条流的边际也最弱。预算档（A5 / B4）的周五上限 = 前身出现过的最坏值，
平时不顶格，所以把周一→周二降权后整体放大 k，多出的风险只能落在周末上限以内的那部分，周末每个跌幅都不超过原档。

候选（事先定，不看 2024-02-13 调参）
  <T>-M(m, k)：T ∈ {A5, B4}，iwm_mon1 / iwm_mon1_w4 的单笔比例 × m，再全部 × k；尾部情景与上限沿用 T（不放宽）。
  <T>-Mc(c, k)：T 的周一尾部上限 × c（周五上限不变），全部 × k；周一账本按预算削，不挑具体哪条流。
选法（事先定）：每个 m / c 取 README 12 个条件回撤中位与 T 最接近的 k（0.05 步长，同 C80 的对齐法）；
  晋级 = README 12 个条件里"年化更高且回撤不深"≥ 10/12，且补缺口 8 个条件双优 8/8。
  只过补缺口的记为补缺口口径下的可选档（C80 先例），不替代 T。

口径
  readme   README 的 12 个条件（2 日历 × 2 slip × $25k / $100k / $1M）。
  gapfill  gapfill.py 的 8 个条件（$100k / $1M，RUTW 整数张）。
  gap25    $25k 的补缺口口径：RUTW 一张约等于 10 张 IWM，补位单按 0.1 张取整（只在 2024-04 前的补位段），4 个条件。
输出 out/r3_gapaware.csv。
"""
from __future__ import annotations

import math
import sys
from dataclasses import replace
from multiprocessing import Pool

import numpy as np
import polars as pl

import common as C
import gapfill as GF
import transfer as TR

sys.path.insert(0, str(C.OPT / "r1_robust"))

MON_TUE = ("iwm_mon1", "iwm_mon1_w4")
KS = tuple(round(0.90 + 0.05 * i, 2) for i in range(15))          # 0.90 … 1.60
README12 = [(b, s, c) for b in ("readme", "patched") for s in (0.5, 1.0) for c in (25_000, 100_000, 1_000_000)]
GAP25 = [(b, s, 25_000) for b in ("readme", "patched") for s in (0.5, 1.0)]


def variants():
    """(标签, 父档, 族, 参数, k, 权重, 情景, 上限)。"""
    S = TR._lib().S
    out = []
    for T in ("A5", "B4"):
        base, scen, caps = dict(S.TIERS[T]), S.tail_scen(T), S.TAIL_CAP[T]
        out.append((T, T, "base", 1.0, 1.0, base, scen, caps))
        for m in (0.75, 0.5, 0.25, 0.0):
            for k in KS:
                w = {n: rf * (m if n in MON_TUE else 1.0) * k for n, rf in base.items()}
                out.append((f"{T}-M{m:.2f}×{k:.2f}", T, "M", m, k, w, scen, caps))
        for c in (0.8, 0.6):
            cc = {**caps, 0: tuple(x * c for x in caps[0])}
            for k in KS:
                w = {n: rf * k for n, rf in base.items()}
                out.append((f"{T}-Mc{c:.1f}×{k:.2f}", T, "Mc", c, k, w, scen, cc))
    for T in ("C80", "C", "B4X"):
        out.append((T, T, "base", 1.0, 1.0, dict(S.TIERS[T]), S.tail_scen(T), S.TAIL_CAP.get(T)))
    return out


def variants_r():
    """R 族（第二轮，事先定）：周一→周二 × m，周一→周三（iwm_mon2）× r，并把 iwm_mon2 挪到周一流的最前面抢额度/预算。
    依据：同一罗素指数 RUTW 全段（含 2024-02-13）每 1 美元风险 周一→周二 0.20Δ/4% +0.49%、周一→周三 +4.18%、周末 +2.36%。
    尾部情景与上限沿用父档（预算档）；C 系不设预算，r 只是加仓。"""
    S = TR._lib().S
    out = []
    grid = {"A5": ((0.0, 0.25, 0.5), (1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 6.0)),
            "B4": ((0.0, 0.25, 0.5), (1.0, 1.25, 1.5, 2.0, 2.5, 3.0)),
            "C80": ((0.0, 0.25, 0.5), (1.0, 1.25, 1.5, 2.0, 2.5, 3.0))}
    for T, (ms, rs) in grid.items():
        base, scen, caps = dict(S.TIERS[T]), S.tail_scen(T), S.TAIL_CAP.get(T)
        first_mon = next(n for n in base if S.STREAMS[n].weekday == 0)
        for m in ms:
            for r in rs:
                w = {}
                for n, rf in base.items():
                    if n == first_mon:
                        w["iwm_mon2"] = base["iwm_mon2"] * r
                    if n != "iwm_mon2":
                        w[n] = rf * (m if n in MON_TUE else 1.0)
                out.append((f"{T}-R{m:.2f}/{r:.2f}", T, "R", m, r, w, scen, caps))
    return out


def build(weights: dict, slip: float, gates, fill: bool):
    lib = TR._lib()
    out, sym = [], {}
    for n, rf in weights.items():
        if rf <= 0:
            continue
        d = lib.stream_def(n)
        sym[n] = d["sym"]
        for x in lib._trades(d["sym"], d["wd"], d["H"], d["delta"], d["width"], d["tp"], slip, gates):
            out.append(replace(x, info={"w": rf / 0.1, "stream": n}))
        if fill and d["sym"] == "IWM" and (d["wd"], d["H"]) in GF.FILL_SLOTS:
            t1 = GF.first_iwm(d["wd"], d["H"], d["delta"], d["width"])
            m = n + "~rutw"
            sym[m] = "RUTW"
            for x in lib._trades("RUTW", d["wd"], d["H"], d["delta"], d["width"], d["tp"], slip, gates):
                if x.t0 < t1:
                    out.append(replace(x, info={"w": rf / 0.1, "stream": m}))
    return out, sym


def portfolio(trades, cal, notional, spot, sym_of, scen, caps, lot):
    """GF.portfolio_tail，只把 RUTW 补位单的取整单位换成 lot[sym]（$25k 用 0.1 张 ≈ 1 张 IWM）。"""
    import tail
    by_t0 = {}
    for tr in trades:
        by_t0.setdefault(tr.t0, []).append(tr)
    eq = float(notional)
    open_pos, rows, done = [], [], []
    for t in cal:
        day_pnl, keep = 0.0, []
        for tr, u, k in open_pos:
            while k < len(tr.dates) and tr.dates[k] <= t:
                day_pnl += u * tr.pnl[k]
                k += 1
            if k < len(tr.dates):
                keep.append((tr, u, k))
        open_pos = keep
        used = sum(u * tr.risk for tr, u, _ in open_pos)
        todays = by_t0.get(t, [])
        sh = book = None
        day_caps = caps.get(t.weekday()) if isinstance(caps, dict) else caps
        if day_caps is not None and todays:
            sh = [{"IWM": spot["IWM"][t] * (1 - di), "SPY": spot["SPY"][t] * (1 - ds), "RUTW": spot["RUTW"][t] * (1 - di)}
                  for di, ds in scen]
            book = [sum(u * tail.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym_of[tr.info["stream"]]])
                        for tr, u, _ in open_pos) for x in sh]
        for tr in todays:
            s = sym_of[tr.info["stream"]]
            q = lot.get(s, 1.0)
            u = math.floor(0.1 * tr.info["w"] * eq / tr.risk / q + 1e-9) * q
            room = eq - used
            if u * tr.risk > room:
                u = math.floor(room / tr.risk / q + 1e-9) * q
            if sh is not None:
                pay = [tail.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[s]) for x in sh]
                for p, b, c in zip(pay, book, day_caps):
                    if p < 0:
                        u = min(u, math.floor((c * eq + b) / -p / q + 1e-9) * q)
                u = max(u, 0.0)
            if u <= 0:
                continue
            if sh is not None:
                book = [b + u * p for b, p in zip(book, pay)]
            day_pnl += u * tr.pnl[0]
            used += u * tr.risk
            done.append((tr, u))
            if len(tr.dates) > 1:
                open_pos.append((tr, u, 1))
        eq += day_pnl
        rows.append((t, eq))
    return pl.DataFrame(rows, orient="row", schema=[("date", pl.Date), ("equity", pl.Float64)]), done


_SPOT = None


def one(args):
    global _SPOT
    label, parent, fam, p, k, w, scen, caps, kind, (basis, slip, cap) = args
    lib = TR._lib()
    if _SPOT is None:
        _SPOT = {**lib.SPOT, "RUTW": {r["date"]: float(r["close"]) for r in C.yf_daily("^RUT").iter_rows(named=True)}}
    tr, sym = build(w, slip, lib.Gates(basis=basis), kind != "readme")
    lot = {"RUTW": 0.1} if kind == "gap25" else {}
    eq, done = portfolio(tr, lib.CAL, cap, _SPOT, sym, scen, caps, lot)
    eq = eq.with_columns(pl.col("equity") / cap)
    v = eq["equity"].to_numpy()
    r = v[1:] / v[:-1] - 1
    return dict(label=label, parent=parent, fam=fam, p=p, k=k, kind=kind, basis=basis, slip=slip, capital=cap,
                n=len(done), worst_day=float(r.min()), worst_day_date=str(eq["date"][int(r.argmin()) + 1]), **lib.metrics(eq))


def main():
    second = "--r" in sys.argv
    V = variants_r() if second else variants()
    jobs = ([(*v, "readme", c) for v in V for c in README12] + [(*v, "gapfill", c) for v in V for c in GF.CONDS]
            + [(*v, "gap25", c) for v in V for c in GAP25])
    with Pool(14) as pool:
        rows = pool.map(one, jobs, chunksize=8)
    df = pl.DataFrame(rows)
    df.write_csv(C.OUT / ("r3_realloc.csv" if second else "r3_gapaware.csv"))
    print(len(df), "rows")


if __name__ == "__main__":
    main()
