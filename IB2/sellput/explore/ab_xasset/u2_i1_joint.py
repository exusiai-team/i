"""U 口径下"在尾部约束下联合重配 28 条流"（364 行；原 g16_frontier：IS +25 / +54pp 几乎全靠一条 IWM 周四→周五 0.15Δ 流，REP 掉、尾部有漏洞）。

问题：把候选流从 u_select 的 9 条扩到"现档流 + g14 里 IS 稳健（P0、DEV > 0，IS t > 2，P0 ≥ 10 笔）的 IWM / SPY put 格子每个
(标的, 星期, H) 取 t 最高 2 个"（只取 U 面板里有的格子），在 U 上、同账本尾部下联合重配，能否 6/6 双优于现行默认档？
方法（与 u_select 的同尾部前沿同一套）
  目标 = IS（P0 + DEV）年化，$25k、slip 0.5；约束 IS 回撤 ≥ −D（C80G 0.10 / B4G 0.18 / B4XG 0.21），P0 / DEV 不低于计划 C；
  尾部 = u_select_refcaps.json 里该角色现行档的账本上限（11 个情景，周五组 / 周一组）；为堵"周四夜跳空不在约束里"的漏洞，
  周二 / 周三 / 周四开仓日也套周一的上限（保守；现行档的基线在同一套上限下重算，与 unified 默认档有微小差异，另列）。
  成对爬山（一条加、一条减，概率 0.7），步长 {0.02, 0.04, 0.08, 0.15}，连续 300 次无改进停；起点 = 现行档、计划 C；种子 0–2。
  验收同 u_select：6 个条件双优 6/6 + 账本尾部不深 + 邻域 Calmar 中位更高。
输出 out/u2_i1_joint_climb.csv、out/u2_i1_joint_best.json、out/u2_i1_joint_cond.csv、out/u2_i1_joint_nb.csv、out/u2_i1_joint_sum.csv。
用法：python -B u2_i1_joint.py climb | report
"""
from __future__ import annotations

import json
import random
from functools import lru_cache
import sys
import zlib
from multiprocessing import Pool

import numpy as np
import polars as pl

import common as C
import u2_i1_lib as L

sys.path.insert(0, str(C.OPT / "r1_robust"))

ROLE = {0.10: "C80G", 0.18: "B4G", 0.21: "B4XG"}
STEP = (0.02, 0.04, 0.08, 0.15)
BUDGET = 300
SEEDS = (0, 1, 2)
ORDER9 = ("iwm_fri1", "iwm_fri1_w4", "spy_fri1_w", "spy_fri5", "iwm_mon1", "iwm_mon1_w4", "iwm_mon2", "spy_thu6", "iwm_fri2")


def candidates() -> dict:
    """{名: (sym, wd, H, delta, width, tp)}；顺序 = 抢额度顺序（现档 9 条在前）。"""
    out = {n: (L.sdef(n)["sym"], L.sdef(n)["wd"], L.sdef(n)["H"], L.sdef(n)["delta"], L.sdef(n)["width"], L.sdef(n)["tp"]) for n in ORDER9}
    c = pl.read_parquet(C.OPT / "out" / "g14_cells.parquet").filter(pl.col("right") == "P")
    rb = c.filter((pl.col("P0") > 0) & (pl.col("DEV") > 0) & (pl.col("t_is") > 2) & (pl.col("P0_n") >= 10))
    top = rb.sort("t_is", descending=True).group_by("sym", "wd", "H", maintain_order=True).head(2)
    for r in top.iter_rows(named=True):
        key = (r["sym"], r["wd"], r["H"], r["delta"], r["width"])
        pan = L.TR.panel(r["sym"]) if r["sym"] in ("IWM", "SPY") else {}
        if (r["wd"], r["H"], r["delta"], r["width"]) not in pan:
            continue
        if any(v[:5] == key for v in out.values()):
            continue
        out[f"{r['sym'].lower()}_wd{r['wd']}_h{r['H']}_d{int(r['delta'] * 100)}_w{int(r['width'] * 100)}"] = (*key, None)
    return out


CAND = None


def init():
    global CAND
    CAND = candidates()
    for n, (sym, wd, H, dl, w, tp) in CAND.items():
        if n not in L.S.STREAMS:
            L.reg(n, sym, wd, H, dl, w, tp)


init()


@lru_cache(maxsize=None)
def _caps(role_tier: str):
    c = json.loads((C.OUT / "u_select_refcaps.json").read_text(encoding="utf-8"))[role_tier]
    d = {int(k): tuple(v) for k, v in c.items()}
    for wd in (1, 2, 3):
        d[wd] = d[0]
    return d


def caps_of(role_tier: str):
    return dict(_caps(role_tier))


def ordered(w):
    return {n: w[n] for n in CAND if w.get(n, 0) > 0}


def ev(w, role_tier, slip=0.5, capital=25_000):
    eq, _, _ = L.run(ordered(w), L.S.TAIL_SCEN, caps_of(role_tier), slip, capital)
    return L.metrics(eq)


_PC = None


def planc():
    global _PC
    if _PC is None:
        eq, _, _ = L.run({"iwm_fri1": 0.7, "iwm_mon1": 0.7}, (), None, gates={"ts_max": None})
        _PC = L.metrics(eq)
    return _PC


def ok(r, D):
    pc = planc()
    return r["IS_dd"] >= -D and r["P0"] >= pc["P0"] and r["DEV"] >= pc["DEV"]


def climb(a):
    start_lab, start, D, seed = a
    role = ROLE[D]
    rnd = random.Random(zlib.crc32(f"{start_lab}|{D}|{seed}".encode()))
    names = list(CAND)
    w = {n: round(float(start.get(n, 0.0)), 3) for n in names}
    best = ev(w, role)
    if not ok(best, D):
        return None
    tried, stall, n_ev = set(), 0, 0
    while stall < BUDGET:
        x, y = rnd.sample(names, 2)
        t = dict(w)
        t[x] = round(min(max(t[x] + rnd.choice(STEP), 0.0), 1.0), 3)
        if rnd.random() < 0.7:
            t[y] = round(min(max(t[y] - rnd.choice(STEP), 0.0), 1.0), 3)
        key = tuple(t.values())
        if key in tried:
            stall += 1
            continue
        tried.add(key)
        r = ev(t, role)
        n_ev += 1
        if ok(r, D) and r["IS"] > best["IS"] + 1e-4:
            w, best, stall = t, r, 0
        else:
            stall += 1
    return dict(start=start_lab, D=D, seed=seed, n_ev=n_ev, w=json.dumps(ordered(w)), **{k: float(v) for k, v in best.items()})


def main_climb():
    S = L.S
    jobs = []
    for D, role in ROLE.items():
        starts = {role: {n: v for n, v in S.TIERS[role].items()}, "PlanC": {"iwm_fri1": 0.7, "iwm_mon1": 0.7}}
        for lab, w in starts.items():
            for s in SEEDS:
                jobs.append((lab, w, D, s))
    with Pool(3) as p:
        rows = [r for r in p.imap_unordered(climb, jobs, chunksize=1) if r is not None]
    df = pl.DataFrame(rows)
    df.write_csv(C.OUT / "u2_i1_joint_climb.csv")
    best = {}
    for D, g in df.group_by("D"):
        b = g.sort("IS", descending=True).row(0, named=True)
        best[str(D[0])] = dict(D=b["D"], w=json.loads(b["w"]), IS=b["IS"], IS_dd=b["IS_dd"], cagr=b["cagr"], dd=b["dd"], REP=b["REP"], start=b["start"])
    (C.OUT / "u2_i1_joint_best.json").write_text(json.dumps(best, indent=1, ensure_ascii=False), encoding="utf-8")
    print(df.group_by("D").agg(pl.len(), pl.col("IS").max().round(3), pl.col("cagr").max().round(3), pl.col("REP").median().round(2)))


def spec(key):
    S = L.S
    if key.startswith("cur:"):
        t = key[4:]
        return dict(S.TIERS[t]), S.TAIL_SCEN, caps_of(t), t
    b = json.loads((C.OUT / "u2_i1_joint_best.json").read_text(encoding="utf-8"))[key]
    return ordered(b["w"]), S.TAIL_SCEN, caps_of(ROLE[b["D"]]), ROLE[b["D"]]


def cond_job(a):
    key, c = a
    w, sc, cp, _ = spec(key)
    return cond_row(key, w, sc, cp, c)


def cond_row(key, w, sc, cp, c):
    r = L.cond_row(key, ordered(w), sc, cp, c, ledger=True)
    return r


def nb_job(a):
    import robust
    key, i = a
    w, sc, cp, _ = spec(key)
    wi, k = robust.draws(ordered(w), robust.N)[i]
    eq, _, _ = L.run(wi, sc, robust.scale_caps(cp, k), 0.5, 25_000)
    return dict(label=key, draw=i, **L.metrics(eq))


def main_report():
    best = json.loads((C.OUT / "u2_i1_joint_best.json").read_text(encoding="utf-8"))
    keys = [f"cur:{t}" for t in ROLE.values()] + list(best)
    with Pool(3) as p:
        cond = pl.DataFrame(p.map(cond_job, [(k, c) for k in keys for c in L.CONDS]))
        nb = pl.DataFrame(p.map(nb_job, [(k, i) for k in keys for i in range(1, 40)], chunksize=4))
    cond.write_csv(C.OUT / "u2_i1_joint_cond.csv")
    nb.write_csv(C.OUT / "u2_i1_joint_nb.csv")
    summarize(cond, nb, best)


def main_sum():
    """只用已存的 u2_i1_joint_cond.csv / _nb.csv 重出汇总（report 的最后一步）。"""
    best = json.loads((C.OUT / "u2_i1_joint_best.json").read_text(encoding="utf-8"))
    summarize(pl.read_csv(C.OUT / "u2_i1_joint_cond.csv"), pl.read_csv(C.OUT / "u2_i1_joint_nb.csv"), best)


def summarize(cond, nb, best):
    nbs = nb.group_by("label").agg(nb_cal=pl.col("calmar").median())
    rows = []
    for D, role in ROLE.items():
        if str(D) not in best:                         # 该回撤上限下起点就不满足约束，爬山没有结果
            print(f"D = {D}（{role}）：起点不满足约束，无爬山结果")
            continue
        ref = f"cur:{role}"
        a = cond.filter(pl.col("label") == str(D))
        b = cond.filter(pl.col("label") == ref)
        j = a.join(b, on=["slip", "capital"], suffix="_b")
        dual = int(((j["cagr"] > j["cagr_b"]) & (j["dd"] >= j["dd_b"])).sum())
        tails = {c: (float(a[c].min()), float(b[c].min())) for c in ("mon3", "mon47", "wkd3", "wkd47")}
        tail_ok = all(x >= y - 1e-9 for x, y in tails.values())
        m = a.filter((pl.col("slip") == 0.5) & (pl.col("capital") == 25_000)).row(0, named=True)
        mb = b.filter((pl.col("slip") == 0.5) & (pl.col("capital") == 25_000)).row(0, named=True)
        rows.append(dict(role=role, D=D, cagr=m["cagr"], dd=m["dd"], REP=m["REP"], cagr_b=mb["cagr"], dd_b=mb["dd"], REP_b=mb["REP"], dual=dual, tail_ok=tail_ok,
                         **{c: x for c, (x, _) in tails.items()}, **{c + "_b": y for c, (_, y) in tails.items()},
                         nb_cal=float(nbs.filter(pl.col("label") == str(D))["nb_cal"][0]), nb_cal_b=float(nbs.filter(pl.col("label") == ref)["nb_cal"][0])))
    out = pl.DataFrame(rows).with_columns((pl.col("dual") == 6).alias("six") & pl.col("tail_ok") & (pl.col("nb_cal") > pl.col("nb_cal_b")))
    out.write_csv(C.OUT / "u2_i1_joint_sum.csv")
    pl.Config.set_tbl_rows(50); pl.Config.set_tbl_width_chars(300); pl.Config.set_tbl_cols(-1)
    print(out.with_columns(pl.col(pl.Float64).round(4)))
    for D, v in best.items():
        print(D, {k: round(x, 3) for k, x in v["w"].items()})


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.set_start_method("spawn")  # Linux 默认 fork 会继承 polars 线程池，子进程第一次并行调用就卡死；spawn 与原 Windows 环境一致
    {"climb": main_climb, "report": main_report, "sum": main_sum}[sys.argv[1]]()
