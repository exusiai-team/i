"""U 口径下重选 IWM / SPY 按星期几价差组合的权重、倍数与尾部上限（README 二.5"各档怎么来的"）。

问题：现行各档（A / A4 / B / C / B2 / B3 / B4 / B4X / B4L / A5 / C80 及 G 系）的流比例、档位倍数和尾部上限都是在旧口径
（不含 2024-04 前的周一→周二 / 周五→周二、漏 2023-06-14 FOMC、不扣到期成本）上选的，U 下只是重报了数。这里在 U 上重选。

选法（跑之前定）
  前沿（f15 的同一方法）：9 条流（strategy.STREAMS 里各档用过的 IWM / SPY 流，额度顺序 = ORDER），成对爬山：
    随机取两条流 a、b，a += 步长、b −= 步长（概率 0.7），步长 ∈ {0.02, 0.04, 0.08, 0.15}，单笔比例夹在 [0, 1]；
    目标 = IS（P0 + DEV，2023-06-01 → 2025-09-24）年化，$25k、slip 0.5；约束 IS 回撤 ≥ −D，P0、DEV 年化都不低于计划 C（U）；
    连续 400 次没有改进就停。REP（2025-09-25 →）只报告，是样本外。
    D ∈ DD_CAPS；尾部模式 ∈ TAIL_MODES（none = 不设预算；surv_c = B4X 的 16 个情景，周一 / 周四 / 周五开仓后在场亏损 ≤ c × 权益）；
    另跑"同尾部"（ref_<档>，`ref`）：角色的 D 配该角色现行档在 6 个条件里的周五组 / 周一组账本最坏值作上限（11 个情景）。
    起点：计划 C、A5、B4、C、C80G、B4G、B4XG（按 IS 回撤 ≤ D 可行的才用）；种子 0–2。每个 (D, 模式) 取 IS 年化最高的一组。
  晋级（替代同角色的现行默认档）：6 个条件（slip {0.5, 1.0} × $25k / $100k / $1M）年化更高且回撤不深 6/6；
    周末组、周一组账本在同跌 3% / 4.7% 的最坏值都不比现行档深；邻域（robust.draws 40 次）Calmar 中位更高。三条都过才替代。
  角色：稳健 D = 0.10（C80G）、进取 0.18（B4G）、放大 0.21（B4XG）。

输出 out/u_select_climb.csv（每次爬山的终点）、out/u_select_best.json（每个 (D, 模式) 的最优权重）。
用法：python -B u_select.py climb ；python -B u_select.py report（6 条件、账本尾部、邻域、对现行档的晋级判定）
"""
from __future__ import annotations

import json
import random
import sys
import zlib
from multiprocessing import Pool

import numpy as np
import polars as pl

import common as C
import transfer as TR
import unified as U

sys.path.insert(0, str(C.OPT / "r1_robust"))

ORDER = ("iwm_fri1", "iwm_fri1_w4", "spy_fri1_w", "spy_fri5", "iwm_mon1", "iwm_mon1_w4", "iwm_mon2", "spy_thu6", "iwm_fri2")
STEP = (0.02, 0.04, 0.08, 0.15)
DD_CAPS = (0.10, 0.14, 0.18, 0.21, 0.25)
TAIL_MODES = ("none", "surv_0.95", "surv_0.80")
ROLE = {0.10: "C80G", 0.18: "B4G", 0.21: "B4XG"}
SEEDS = (0, 1, 2)
BUDGET = 400
SAME = (0.03, 0.047)


def tail_of(mode: str):
    S = TR._lib().S
    if mode == "none":
        return (), None
    if mode.startswith("ref_"):           # 同尾部：上限 = 现行档在 6 个条件里周五组 / 周一组账本最坏值（11 个情景）
        c = json.loads((C.OUT / "u_select_refcaps.json").read_text(encoding="utf-8"))[mode[4:]]
        return S.TAIL_SCEN, {int(k): tuple(v) for k, v in c.items()}
    c = float(mode.split("_")[1])
    sc = S.TAIL_SCEN_BY_TIER["B4X"]
    return sc, {wd: (c,) * len(sc) for wd in (0, 3, 4)}


def ordered(w: dict) -> dict:
    return {n: w[n] for n in ORDER if w.get(n, 0) > 0}


def ev(w: dict, mode: str, slip=0.5, capital=25_000) -> dict:
    scen, caps = tail_of(mode)
    eq, done, _ = U.run(ordered(w), scen, caps, slip, capital)
    return TR._lib().metrics(eq)


_PC = None


def planc():
    global _PC
    if _PC is None:
        eq, _, _ = U.run({"iwm_fri1": 0.7, "iwm_mon1": 0.7}, (), None, gates={"ts_max": None})
        _PC = TR._lib().metrics(eq)
    return _PC


def ok(r, D):
    pc = planc()
    return r["IS_dd"] >= -D and r["P0"] >= pc["P0"] and r["DEV"] >= pc["DEV"]


def climb(args):
    start_lab, start, D, mode, seed = args
    rnd = random.Random(zlib.crc32(f"{start_lab}|{D}|{mode}|{seed}".encode()))
    w = {n: round(float(start.get(n, 0.0)), 3) for n in ORDER}
    best = ev(w, mode)
    if not ok(best, D):
        return None
    tried, stall, n_ev = set(), 0, 0
    while stall < BUDGET:
        a, b = rnd.sample(ORDER, 2)
        t = dict(w)
        t[a] = round(min(max(t[a] + rnd.choice(STEP), 0.0), 1.0), 3)
        if rnd.random() < 0.7:
            t[b] = round(min(max(t[b] - rnd.choice(STEP), 0.0), 1.0), 3)
        key = tuple(t.values())
        if key in tried:
            stall += 1
            continue
        tried.add(key)
        r = ev(t, mode)
        n_ev += 1
        if ok(r, D) and r["IS"] > best["IS"] + 1e-4:
            w, best, stall = t, r, 0
        else:
            stall += 1
    return dict(start=start_lab, D=D, mode=mode, seed=seed, n_ev=n_ev, w=json.dumps(ordered(w)),
                **{k: float(v) for k, v in best.items()})


def starts():
    S = TR._lib().S
    out = {"PlanC": {"iwm_fri1": 0.7, "iwm_mon1": 0.7}}
    for t in ("A5", "B4", "C", "C80G", "B4G", "B4XG"):
        out[t] = {n: rf for n, rf in S.TIERS[t].items() if n in ORDER}
    return out


def main_ref():
    """同尾部前沿：每个角色的回撤上限 D 配该角色现行档的账本上限，看在不加尾部的前提下还能不能更好。"""
    import u_chain as UC
    S = TR._lib().S
    with Pool(8) as p:
        refcaps = {t: UC.caps_from(p, dict(S.TIERS[t]), S.tail_scen(t), S.TAIL_CAP.get(t), S.TAIL_SCEN) for t in ROLE.values()}
    (C.OUT / "u_select_refcaps.json").write_text(json.dumps(refcaps, indent=1), encoding="utf-8")
    main_climb([(D, f"ref_{t}") for D, t in ROLE.items()], "_ref")


def main_climb(grid=None, tag=""):
    st = starts()
    grid = grid or [(D, m) for D in DD_CAPS for m in TAIL_MODES]
    jobs = [(lab, w, D, mode, s) for D, mode in grid for lab, w in st.items() for s in SEEDS]
    with Pool(8) as p:
        rows = [r for r in p.imap_unordered(climb, jobs, chunksize=1) if r is not None]
    df = pl.DataFrame(rows)
    df.write_csv(C.OUT / f"u_select_climb{tag}.csv")
    best = {}
    for (D, mode), g in df.group_by("D", "mode"):
        b = g.sort("IS", descending=True).row(0, named=True)
        best[f"{D}|{mode}"] = dict(D=D, mode=mode, w=json.loads(b["w"]), IS=b["IS"], IS_dd=b["IS_dd"], cagr=b["cagr"],
                                   dd=b["dd"], REP=b["REP"], start=b["start"], seed=b["seed"])
    (C.OUT / f"u_select_best{tag}.json").write_text(json.dumps(best, indent=1, ensure_ascii=False), encoding="utf-8")
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(250)
    print(df.group_by("D", "mode").agg(pl.len(), pl.col("IS").max().round(3), pl.col("IS").quantile(0.5).round(3).alias("IS_med"),
                                       pl.col("cagr").max().round(3), pl.col("REP").median().round(2)).sort("D", "mode"))
    for k, v in sorted(best.items()):
        print(k, f"IS {v['IS']:.3f}/{v['IS_dd']:.3f} full {v['cagr']:.3f}/{v['dd']:.3f} REP {v['REP']:.2f}", v["w"], v["start"])


# ---------------------------------------------------------------- 晋级判定
def cand_spec(key: str):
    """'cur:<档>' = 现行档；'<D>|<mode>' = 前沿最优。返回 (权重, 情景, 上限)。"""
    S = TR._lib().S
    if key.startswith("cg:"):              # C × k、周一→周二 × 0.25、不设预算（u_kcheck：Calmar 随 k 单调升）
        k = float(key[3:])
        return {n: v * k * (0.25 if n in ("iwm_mon1", "iwm_mon1_w4") else 1.0) for n, v in S.TIERS["C"].items()}, (), None
    if key.startswith("cur:"):
        t = key[4:]
        return dict(S.TIERS[t]), S.tail_scen(t), S.TAIL_CAP.get(t)
    b = {k: v for f in ("u_select_best.json", "u_select_best_ref.json") if (C.OUT / f).exists()
         for k, v in json.loads((C.OUT / f).read_text(encoding="utf-8")).items()}[key]
    scen, caps = tail_of(b["mode"])
    return ordered(b["w"]), scen, caps


def rep_cond(a):
    import u_readme as UR
    key, (slip, cap) = a
    w, scen, caps = cand_spec(key)
    eq, done, sym = U.run(w, scen, caps, slip, cap)
    lib = TR._lib()
    v = eq["equity"].to_numpy() * cap
    prev = dict(zip(lib.CAL, np.concatenate([[cap], v[:-1]])))
    tl = {wd: UR.book_worst(done, lib.CAL, U.spot(), sym, [(x, x) for x in SAME], prev, wd) for wd in (0, 4)}
    r = v[1:] / v[:-1] - 1
    return dict(key=key, slip=slip, capital=cap, worst_day=float(r.min()), worst_day_date=str(eq["date"][int(r.argmin()) + 1]),
                mon3=tl[0][0], mon47=tl[0][1], wkd3=tl[4][0], wkd47=tl[4][1], **{k: float(x) for k, x in lib.metrics(eq).items()})


def rep_nb(a):
    import robust
    key, i = a
    w, scen, caps = cand_spec(key)
    wi, k = robust.draws(w, robust.N)[i]
    eq, _, _ = U.run(wi, scen, robust.scale_caps(caps, k), 0.5, 25_000)
    return dict(key=key, draw=i, **{x: float(y) for x, y in TR._lib().metrics(eq).items()})


CG_K = (1.0, 1.2, 1.3, 1.4, 1.5, 1.6)


def main_report():
    modes = {D: TAIL_MODES + (f"ref_{t}",) for D, t in ROLE.items()}
    keys = (["cur:C80G", "cur:B4G", "cur:B4XG"] + [f"{D}|{m}" for D in ROLE for m in modes[D]]
            + [f"cg:{k}" for k in CG_K])
    with Pool(8) as p:
        cond = pl.DataFrame(p.map(rep_cond, [(k, c) for k in keys for c in U.CONDS]))
        nb = pl.DataFrame(p.map(rep_nb, [(k, i) for k in keys for i in range(1, 40)], chunksize=4))
    cond.write_csv(C.OUT / "u_select_cond.csv")
    nb.write_csv(C.OUT / "u_select_nb.csv")
    nbs = nb.group_by("key").agg(nb_cagr=pl.col("cagr").median(), nb_dd=pl.col("dd").median(), nb_cal=pl.col("calmar").median(),
                                 nb_cal_p10=pl.col("calmar").quantile(0.1))
    rows = []
    for D, ref in ROLE.items():
        b = cond.filter(pl.col("key") == f"cur:{ref}")
        for m in modes[D]:
            key = f"{D}|{m}"
            a = cond.filter(pl.col("key") == key)
            j = a.join(b, on=["slip", "capital"], suffix="_b")
            tail_ok = all(a[c].min() >= b[c].min() - 1e-9 for c in ("mon3", "mon47", "wkd3", "wkd47"))
            na, nbb = nbs.filter(pl.col("key") == key).row(0, named=True), nbs.filter(pl.col("key") == f"cur:{ref}").row(0, named=True)
            dual = int(((j["cagr"] > j["cagr_b"]) & (j["dd"] >= j["dd_b"])).sum())
            rows.append(dict(key=key, vs=ref, dual=dual, tail_ok=tail_ok, nb_cal=na["nb_cal"], nb_cal_ref=nbb["nb_cal"],
                             promote=dual == 6 and tail_ok and na["nb_cal"] > nbb["nb_cal"],
                             d_cagr=float((j["cagr"] - j["cagr_b"]).median()), d_dd=float((j["dd"] - j["dd_b"]).median()),
                             **{f"{c}": float(a[c].min()) for c in ("mon3", "mon47", "wkd3", "wkd47")},
                             **{f"{c}_ref": float(b[c].min()) for c in ("mon3", "mon47", "wkd3", "wkd47")}))
    for k in CG_K:                          # C × k × G 对每个角色都比一遍
        a = cond.filter(pl.col("key") == f"cg:{k}")
        na = nbs.filter(pl.col("key") == f"cg:{k}").row(0, named=True)
        for ref in ROLE.values():
            b = cond.filter(pl.col("key") == f"cur:{ref}")
            j = a.join(b, on=["slip", "capital"], suffix="_b")
            nbb = nbs.filter(pl.col("key") == f"cur:{ref}").row(0, named=True)
            tail_ok = all(a[c].min() >= b[c].min() - 1e-9 for c in ("mon3", "mon47", "wkd3", "wkd47"))
            dual = int(((j["cagr"] > j["cagr_b"]) & (j["dd"] >= j["dd_b"])).sum())
            rows.append(dict(key=f"cg:{k}", vs=ref, dual=dual, tail_ok=tail_ok, nb_cal=na["nb_cal"], nb_cal_ref=nbb["nb_cal"],
                             promote=dual == 6 and tail_ok and na["nb_cal"] > nbb["nb_cal"],
                             d_cagr=float((j["cagr"] - j["cagr_b"]).median()), d_dd=float((j["dd"] - j["dd_b"]).median()),
                             **{f"{c}": float(a[c].min()) for c in ("mon3", "mon47", "wkd3", "wkd47")},
                             **{f"{c}_ref": float(b[c].min()) for c in ("mon3", "mon47", "wkd3", "wkd47")}))
    pr = pl.DataFrame(rows)
    pr.write_csv(C.OUT / "u_select_promote.csv")
    pl.Config.set_tbl_rows(100); pl.Config.set_tbl_width_chars(300); pl.Config.set_tbl_cols(-1)
    print(cond.filter((pl.col("slip") == 0.5) & (pl.col("capital") == 25_000)).select(
        "key", *[pl.col(c).round(3) for c in ("cagr", "dd", "calmar", "sharpe", "P0", "DEV", "REP", "REP_dd", "worst_m", "mon3", "mon47", "wkd3", "wkd47")],
        "worst_day_date"))
    print(nbs.with_columns(pl.col(pl.Float64).round(3)).sort("key"))
    print(pr.with_columns(pl.col(pl.Float64).round(3)))


if __name__ == "__main__":
    if sys.argv[1:] == ["climb"]:
        main_climb()
    elif sys.argv[1:] == ["ref"]:
        main_ref()
    elif sys.argv[1:] == ["report"]:
        main_report()
