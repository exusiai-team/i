"""U 口径下按原选法逐级重放 README 二.5 的档位链：比例、倍数、尾部上限全部在 U 上重选（不沿用旧口径选出的任何数）。

每一级的选法照搬原脚本，只把引擎换成 unified.run（RUTW 补位、完整 FOMC、到期成本），12 个条件换成 U 的 6 个
（slip {0.5, 1.0} × $25k / $100k / $1M；原来的"两套日历"在 U 下只剩完整日历）。
  A / B   f15：候选流 = f14 里有面板的 IWM / SPY 流（iwm_fri1、iwm_mon1、iwm_mon2、spy_fri1_w、spy_fri5、spy_thu6）；
          计划 C 起步、成对爬山，目标 IS（P0 + DEV）年化，约束 IS 回撤 ≥ −D、P0 / DEV ≥ 计划 C（U），D = 12.4%（A）→ 21.7%（B）接力，
          种子 int(D·1000)。原来的 SCALE（加 FOMC 后按 IS 回撤放大）在 U 下为 1：爬山时 FOMC 规则已在。
  A4      A 的 IWM 1 天流换宽 4%、同张数（rf × 宽 4% / 宽 8% 的每张最大亏损中位比）。
  C       g26：A4 结构网格（周五 0.30–0.90、周一 0.10–0.50、iwm_mon2 ∈ {0, 0.07, 0.144, 0.20}、spy_thu6 = B 的值），
          约束：周末 / 周一中位结构在跳空 2%–12% 的亏损都不超过 B、IS 回撤不深于 B；目标 IS 年化（$25k）。
  B2      g27：C 的 IWM 流 + B 的 SPY 流（面板里没有 spy_thu8，去掉），4 个起点 × 3 个种子成对爬山，
          约束同 C、IS 回撤在 $25k 与 $1M 都不深于 B；目标 $1M IS 年化。倍数 = 让 $25k 全段年化超过 B 的最小 k（0.05 步长；原为 1.05）。
  B3      b3/select_k：上限 = B2 在 6 个条件里周五组 / 周一组账本最坏值（向上取到 1bp）；k ∈ 1.00–1.30，
          取 6/6 条件"比 B2 统一缩放前沿同年化回撤更浅"的 k 里最小优势最大者。
  B4      B3 + iwm_fri2 0.10 排最后（上限不变）。
  B4X     b6_calmar/survival：B4 × k，16 个情景在场亏损 ≤ 95%；k ∈ {1.1, 1.2, 1.25, 1.3, 1.4}，
          过线 = Calmar 高于 B4 的条件 ≥ 5/6 且中位比 ≥ 1.10，过线的取中位比最高者（无则不设 B4X）。
  B4L     B4 的 iwm_fri1_w4 / iwm_mon2 按 1:2:1 分到 0.15 / 0.20 / 0.25Δ，细网格 34 情景，上限 = B4 的最坏账本。
  A5      上限 = A 的细网格最坏账本；A × k + iwm_fri2 0.10，k ∈ 0.80–1.00（0.02）：6 个条件对 A 双优个数最多，
          并列取对"A 统一缩放前沿"的最小回撤优势最大者。
  C80     C × k，k ∈ 0.60–1.00（0.02），6 个条件回撤中位与 A5 最接近。
  G 系    父档（B4、B4X、C80）周一→周二 × m，m ∈ {0, 0.1, 0.2, 0.25, 0.3, 0.4, 0.5, 0.75, 1}：6 条件中位 Calmar 最高者，平台 = ≥ 95% 最高值。
两种重放：V1（默认）上面全链重选；V2（--cur）A / A4 / B / C / B2 用 strategy.TIERS 现行比例，只重选 B3 上限与 k、B4X 倍数、
B4L / A5 上限、A5 / C80 的 k、G 系的 m。
输出 out/u_chain[_cur].json（各级权重、上限、选参表）、out/u_chain_tiers[_cur].csv（重放档位 × 6 条件）。
"""
from __future__ import annotations

import json
import math
import random
import sys
from multiprocessing import Pool

import numpy as np
import polars as pl

import common as C
import transfer as TR
import u_readme as UR
import unified as U

sys.path.insert(0, str(C.OPT / "r1_robust"))

CONDS = U.CONDS
MON_TUE = ("iwm_mon1", "iwm_mon1_w4")
G = np.linspace(0.02, 0.12, 51)


def S():
    return TR._lib().S


# ---------------------------------------------------------------- 基础
def run(w, scen=(), caps=None, slip=0.5, cap=25_000, gates=None):
    return U.run({n: v for n, v in w.items() if v > 0}, scen, caps, slip, cap, gates=gates)


def met(w, scen=(), caps=None, slip=0.5, cap=25_000, gates=None):
    return {k: float(v) for k, v in TR._lib().metrics(run(w, scen, caps, slip, cap, gates)[0]).items()}


def _cond(a):
    w, scen, caps, (slip, cap) = a
    return dict(slip=slip, capital=cap, **met(w, scen, caps, slip, cap))


def conds(pool, w, scen=(), caps=None):
    return pool.map(_cond, [(w, scen, caps, c) for c in CONDS])


def _worst(a):
    w, scen, caps, bscen, (slip, cap) = a
    eq, done, sym = run(w, scen, caps, slip, cap)
    lib = TR._lib()
    v = eq["equity"].to_numpy() * cap
    prev = dict(zip(lib.CAL, np.concatenate([[cap], v[:-1]])))
    return {wd: UR.book_worst(done, lib.CAL, U.spot(), sym, bscen, prev, wd) for wd in (0, 4)}


def caps_from(pool, w, scen, caps, bscen):
    ws = pool.map(_worst, [(w, scen, caps, bscen, c) for c in CONDS])
    return {wd: tuple(float(np.floor(-min(x[wd][j] for x in ws) * 1e4) / 1e4 + 1e-4) for j in range(len(bscen))) for wd in (0, 4)}


# ---------------------------------------------------------------- 中位结构的跳空亏损（g05 / g26 / g27）
_MED = {}


def med(n):
    if n not in _MED:
        TR._lib()                      # 先把 g_lib.panel 换成本目录面板，再导入 g05
        import g05_width as G5
        s = S().STREAMS[n]
        _MED[n] = tuple(float(x) for x in G5.med_struct(s.sym, s.weekday, s.h, s.delta, s.width))
    return _MED[n]


def curve(w, days):
    import g05_width as G5
    out = np.zeros_like(G)
    for n, rf in w.items():
        if rf > 0 and S().STREAMS[n].weekday in days:
            out += rf * np.array([G5.gap_loss(med(n), g) for g in G])
    return out


def tails_ok(w, ref):
    return np.all(curve(w, (3, 4)) <= curve(ref, (3, 4)) + 1e-9) and np.all(curve(w, (0,)) <= curve(ref, (0,)) + 1e-9)


# ---------------------------------------------------------------- A / B（f15）
F15 = ("iwm_fri1", "iwm_mon1", "iwm_mon2", "spy_fri1_w", "spy_fri5", "spy_thu6")
STEP = (0.02, 0.04, 0.08, 0.15)


def f15_climb(w, D, seed, pc, budget=400):
    rnd = random.Random(seed)
    ok = lambda r: r["IS_dd"] >= -D and r["P0"] >= pc["P0"] and r["DEV"] >= pc["DEV"]  # noqa: E731
    best = met(w)
    w0 = dict(w)                  # U 下计划 C 的 IS 回撤 −22.1% 深于 12.4%：起点整体缩到回撤可行（原口径计划 C 恰好 −12.4%）
    for k in np.arange(1.0, 0.09, -0.05):
        if best["IS_dd"] >= -D:
            break
        w = {n: round(v * k, 3) for n, v in w0.items()}
        best = met(w)
    tried, stall = set(), 0
    while stall < budget:
        a, b = rnd.sample(F15, 2)
        t = dict(w)
        t[a] = round(min(max(t[a] + rnd.choice(STEP), 0), 0.8), 3)
        if rnd.random() < 0.7:
            t[b] = round(min(max(t[b] - rnd.choice(STEP), 0), 0.8), 3)
        key = tuple(t[n] for n in F15)
        if key in tried:
            stall += 1
            continue
        tried.add(key)
        r = met(t)
        if ok(r) and r["IS"] > best["IS"] + 1e-4:
            w, best, stall = t, r, 0
        else:
            stall += 1
    return w, best


def order(w, names):
    return {n: w[n] for n in names if w.get(n, 0) > 0}


# ---------------------------------------------------------------- B2（g27）
G27 = ("iwm_fri1", "iwm_fri1_w4", "spy_fri1_w", "spy_fri5", "iwm_mon1", "iwm_mon1_w4", "iwm_mon2", "spy_thu6")


def g27_climb(a):
    start, seed, B, b25, b1m, budget = a
    rnd = random.Random(seed)
    w = {n: start.get(n, 0.0) for n in G27}
    cur = met(order(w, G27), cap=1_000_000)
    stall = 0
    while stall < budget:
        x, y = rnd.sample(G27, 2)
        step = rnd.choice([0.01, 0.02, 0.04, 0.08])
        t = dict(w)
        t[x] = round(t[x] + step, 3)
        t[y] = round(max(t[y] - step * rnd.choice([0.0, 0.5, 1.0]), 0.0), 3)
        if not tails_ok(t, B):
            stall += 1
            continue
        r = met(order(t, G27), cap=1_000_000)
        if r["IS_dd"] >= b1m["IS_dd"] - 1e-9 and r["IS"] > cur["IS"] + 1e-4:
            if met(order(t, G27))["IS_dd"] >= b25["IS_dd"] - 1e-9:
                w, cur, stall = t, r, 0
                continue
        stall += 1
    return order(w, G27), cur


def _c_grid(a):
    w, B_is_dd = a
    r = met(w)
    return (r["IS"], w, r) if r["IS_dd"] >= B_is_dd - 1e-9 else None


# ---------------------------------------------------------------- 前沿工具
def front_dd(front, cagr):
    c, d = np.array([f[0] for f in front]), np.array([f[1] for f in front])
    o = np.argsort(c)
    return None if not c[o][0] <= cagr <= c[o][-1] else float(np.interp(cagr, c[o], d[o]))


def scaled(w, k):
    return {n: v * k for n, v in w.items()}


def stage1(pool, out, pc):
    """V1：A / A4 / B / C / B2 的比例也在 U 上重选。"""
    # A / B
    w = {n: 0.0 for n in F15}
    w.update(iwm_fri1=0.7, iwm_mon1=0.7)
    for lab, D in (("A", 0.124), ("B", 0.217)):
        w, best = f15_climb(w, D, int(D * 1000), pc)
        out[lab] = dict(w=order(w, F15), IS=best["IS"], IS_dd=best["IS_dd"], cagr=best["cagr"], dd=best["dd"], REP=best["REP"])
        print(lab, out[lab], flush=True)
    A, B = out["A"]["w"], out["B"]["w"]
    # A4
    r8 = lambda n: med(n)[1] - med(n)[2]  # noqa: E731
    A4 = {}
    for n, rf in A.items():
        if n in ("iwm_fri1", "iwm_mon1"):
            A4[n + "_w4"] = round(rf * r8(n + "_w4") / r8(n), 4)
        else:
            A4[n] = rf
    A4 = {n: A4[n] for n in ("iwm_fri1_w4", "iwm_mon1_w4", "iwm_mon2", "spy_fri1_w", "spy_fri5", "spy_thu6") if n in A4}
    out["A4"] = dict(w=A4)
    # C（g26）
    bm = met(B)
    thu = B.get("spy_thu6", 0.0)
    grid = []
    for f in np.arange(0.30, 0.95, 0.05):
        for m in np.arange(0.10, 0.55, 0.05):
            for m2 in (0.0, 0.07, 0.144, 0.20):
                c = {"iwm_fri1_w4": round(f, 3), "iwm_mon1_w4": round(m, 3), "iwm_mon2": m2, "spy_thu6": thu}
                c = {n: v for n, v in c.items() if v > 0}
                if tails_ok(c, B):
                    grid.append((c, bm["IS_dd"]))
    res = [x for x in pool.map(_c_grid, grid) if x is not None]
    res.sort(key=lambda x: -x[0])
    out["C"] = dict(w=res[0][1] if res else None, n_feasible=len(res), IS=res[0][2]["IS"] if res else None,
                    top5=[dict(w=x[1], IS=x[0], cagr=x[2]["cagr"], dd=x[2]["dd"]) for x in res[:5]])
    print("C", out["C"]["w"], len(res), flush=True)
    Cw = out["C"]["w"]
    # B2（g27）
    b25, b1m = met(B), met(B, cap=1_000_000)
    starts = {"B": B, "C": Cw, "C+B的SPY流": {**Cw, **{n: v for n, v in B.items() if n.startswith("spy_") and n != "spy_thu6"}},
              "B的IWM换宽4%": {**{n: v for n, v in B.items() if not n.startswith("iwm_") or n == "iwm_mon2"},
                              "iwm_fri1_w4": B.get("iwm_fri1", 0) / 2, "iwm_mon1_w4": B.get("iwm_mon1", 0) / 2}}
    jobs = [(s, seed, B, b25, b1m, 200) for lab, s in starts.items() if tails_ok({n: s.get(n, 0) for n in G27}, B)
            for seed in range(3)]
    cl = pool.map(g27_climb, jobs)
    w2, r2 = max(cl, key=lambda x: x[1]["IS"])
    bfull = b25["cagr"]
    k2 = next((k for k in np.arange(1.0, 1.51, 0.05) if met(scaled(w2, k))["cagr"] > bfull), 1.0)
    B2 = {n: round(v * k2, 4) for n, v in w2.items()}
    out["B2"] = dict(w=B2, raw=w2, k=float(k2), n_starts=len(jobs) // 3, IS_1m=r2["IS"])
    print("B2", B2, k2, flush=True)
    return A, A4, B, Cw, B2


def main(cur: bool):
    """cur=True（V2）：A / A4 / B / C / B2 用 strategy.TIERS 现行比例，只在 U 上重选倍数、上限与 m；False（V1）：全链重选。"""
    out = {}
    pc = met({"iwm_fri1": 0.7, "iwm_mon1": 0.7}, gates={"ts_max": None})
    with Pool(8) as pool:
        if cur:
            A, A4, B, Cw, B2 = (dict(S().TIERS[t]) for t in ("A", "A4", "B", "C", "B2"))
        else:
            A, A4, B, Cw, B2 = stage1(pool, out, pc)
        # B3
        scen = S().TAIL_SCEN
        cap3 = caps_from(pool, B2, (), None, scen)
        uni = tuple(round(0.6 + 0.02 * i, 2) for i in range(46))
        fronts = {c: [] for c in CONDS}
        for k in uni:
            for c, r in zip(CONDS, conds(pool, scaled(B2, k))):
                fronts[c].append((r["cagr"], r["dd"]))
        krows = []
        for k in tuple(round(1.0 + 0.02 * i, 2) for i in range(16)):
            gains = []
            for c, r in zip(CONDS, conds(pool, scaled(B2, k), scen, cap3)):
                fd = front_dd(fronts[c], r["cagr"])
                gains.append(None if fd is None else (r["dd"] - fd) * 100)
            krows.append(dict(k=k, n_pos=sum(g is not None and g > 0 for g in gains),
                              min_gain=min((g for g in gains if g is not None), default=None)))
        okk = [r for r in krows if r["n_pos"] == 6]
        k3 = max(okk, key=lambda r: r["min_gain"])["k"] if okk else None
        out["B3"] = dict(caps=cap3, k=k3, k_grid=krows)
        print("B3 k", k3, flush=True)
        B3 = scaled(B2, k3 if k3 else 1.0)
        B4 = {**B3, "iwm_fri2": 0.10}
        out["B4"] = dict(w=B4, caps=cap3)
        # B4X
        sx = S().TAIL_SCEN_BY_TIER["B4X"]
        capx = {wd: (0.95,) * len(sx) for wd in (0, 3, 4)}
        b4c = conds(pool, B4, scen, cap3)
        xrows = []
        for k in (1.1, 1.2, 1.25, 1.3, 1.4):
            rx = conds(pool, scaled(B4, k), sx, capx)
            ratio = [a["calmar"] / b["calmar"] for a, b in zip(rx, b4c)]
            xrows.append(dict(k=k, n_hi=sum(x > 1 for x in ratio), med_ratio=float(np.median(ratio))))
        okx = [r for r in xrows if r["n_hi"] >= 5 and r["med_ratio"] >= 1.10]
        kx = max(okx, key=lambda r: r["med_ratio"])["k"] if okx else None
        out["B4X"] = dict(k=kx, grid=xrows)
        print("B4X", xrows, flush=True)
        # B4L
        fine = S().TAIL_SCEN_BY_TIER["B4L"]
        capL = caps_from(pool, B4, scen, cap3, fine)
        lad = {"iwm_fri1_w4": ("iwm_fri1_w4_d15", "iwm_fri1_w4", "iwm_fri1_w4_d25"), "iwm_mon2": ("iwm_mon2_d15", "iwm_mon2", "iwm_mon2_d25")}
        B4L = {m: rf * sh for n, rf in B4.items() for m, sh in (zip(lad[n], (0.25, 0.5, 0.25)) if n in lad else ((n, 1.0),))}
        out["B4L"] = dict(w=B4L, caps=capL)
        # A5
        capA = caps_from(pool, A, (), None, fine)
        a_base = conds(pool, A)
        afront = {c: [] for c in CONDS}
        for k in uni:
            for c, r in zip(CONDS, conds(pool, scaled(A, k))):
                afront[c].append((r["cagr"], r["dd"]))
        arows = []
        for k in tuple(round(0.80 + 0.02 * i, 2) for i in range(11)):
            rr = conds(pool, {**scaled(A, k), "iwm_fri2": 0.10}, fine, capA)
            dual = sum(r["cagr"] > b["cagr"] and r["dd"] >= b["dd"] for r, b in zip(rr, a_base))
            adv = [None if (fd := front_dd(afront[c], r["cagr"])) is None else (r["dd"] - fd) * 100 for c, r in zip(CONDS, rr)]
            arows.append(dict(k=k, dual=dual, min_adv=min((a for a in adv if a is not None), default=-99)))
        ka = max(arows, key=lambda r: (r["dual"], r["min_adv"]))["k"]
        A5 = {**scaled(A, ka), "iwm_fri2": 0.10}
        out["A5"] = dict(k=ka, caps=capA, grid=arows)
        print("A5 k", ka, flush=True)
        # C80
        a5dd = float(np.median([r["dd"] for r in conds(pool, A5, fine, capA)]))
        crows = []
        for k in tuple(round(0.60 + 0.02 * i, 2) for i in range(21)):
            crows.append(dict(k=k, med_dd=float(np.median([r["dd"] for r in conds(pool, scaled(Cw, k))]))))
        kc = min(crows, key=lambda r: abs(r["med_dd"] - a5dd))["k"]
        out["C80"] = dict(k=kc, a5_med_dd=a5dd, grid=crows)
        print("C80 k", kc, flush=True)
        # G 系
        parents = {"B4": (B4, scen, cap3), "C80": (scaled(Cw, kc), (), None)}
        if kx:
            parents["B4X"] = (scaled(B4, kx), sx, capx)
        elif cur:                                    # U 下 B4X 的倍数不过线，仍按现行 × 1.1 报 B4XG 的 m，供对照
            parents["B4X1.1"] = (scaled(B4, 1.1), sx, capx)
        grows = {}
        for P, (w0, sc, cp) in parents.items():
            rows = []
            for m in (0.0, 0.1, 0.2, 0.25, 0.3, 0.4, 0.5, 0.75, 1.0):
                wm = {n: v * (m if n in MON_TUE else 1.0) for n, v in w0.items()}
                rr = conds(pool, wm, sc, cp)
                rows.append(dict(m=m, med_calmar=float(np.median([r["calmar"] for r in rr])),
                                 med_cagr=float(np.median([r["cagr"] for r in rr])), med_dd=float(np.median([r["dd"] for r in rr]))))
            top = max(r["med_calmar"] for r in rows)
            grows[P] = dict(m=max(rows, key=lambda r: r["med_calmar"])["m"], plateau=[r["m"] for r in rows if r["med_calmar"] >= 0.95 * top],
                            grid=rows)
        out["G"] = grows
        print("G", {P: (g["m"], g["plateau"]) for P, g in grows.items()}, flush=True)
        # 重放档位 × 6 条件
        tiers = {"A": (A, (), None), "A4": (A4, (), None), "B": (B, (), None), "C": (Cw, (), None), "B2": (B2, (), None),
                 "B3": (B3, scen, cap3), "B4": (B4, scen, cap3), "B4L": (B4L, fine, capL), "A5": (A5, fine, capA),
                 "C80": (scaled(Cw, kc), (), None)}
        if kx:
            tiers["B4X"] = (scaled(B4, kx), sx, capx)
        elif cur:
            tiers["B4X1.1"] = (scaled(B4, 1.1), sx, capx)
        for P, g in grows.items():
            w0, sc, cp = tiers[P]
            tiers[P + "G"] = ({n: v * (g["m"] if n in MON_TUE else 1.0) for n, v in w0.items()}, sc, cp)
        rows = []
        for t, (w, sc, cp) in tiers.items():
            for r in conds(pool, w, sc, cp):
                rows.append(dict(tier=t, **r))
        out["tiers"] = {t: dict(w=w, scen_n=len(sc), caps=cp) for t, (w, sc, cp) in tiers.items()}
    tag = "_cur" if cur else ""
    pl.DataFrame(rows).write_csv(C.OUT / f"u_chain_tiers{tag}.csv")
    (C.OUT / f"u_chain{tag}.json").write_text(json.dumps(out, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    df = pl.DataFrame(rows)
    pl.Config.set_tbl_rows(100); pl.Config.set_tbl_width_chars(250)
    print(df.filter((pl.col("slip") == 0.5) & (pl.col("capital") == 25_000)).select(
        "tier", *[pl.col(c).round(3) for c in ("cagr", "dd", "calmar", "sharpe", "P0", "DEV", "REP", "IS", "IS_dd")]))


if __name__ == "__main__":
    main(cur="--cur" in sys.argv)
