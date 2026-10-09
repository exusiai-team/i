"""在第 3 轮重选（u_long_select.py r3）上逐项改一处，看哪处改动让样本外更好（README 二.5"在长 EOD 上继续改进"）。

变体（跑之前定，每个只改一处，其余与第 3 轮相同；定义见 u_long_select.py 的 U_VARIANT 注释）：
  base（核对，应与 r3 逐位相同）、wide（扩网格）、top2（每个开仓位 2 个结构）、stop1 / stop2（持有 ≥ 2 天的仓位收盘止损）、
  trend（指数低于 200 日均线不开）、ddbrake（回撤 > 10% 半仓）、vix（按 VIX / 20 定仓）；
  另加 blend：同一角色的第 3 轮新档与现行档各占一半本金、各自独立记账（稳健↔C80G、进取↔B4G、放大↔B4XG）。
判准（跑之前定）：向前滚动 3 折测试段拼接（样本外）的年化 / |最差一折回撤|，$25k 与 $1M 各算一次取平均，越高越好；
  同时要求同跌 12% 在场亏损不超过角色上限（35% / 50% / 65%）。保留段已被看过 3 次，只报不比。

第二批 eff（结构按资金效率打分）4 个、第三批 grade（尾部上限按跌幅分级）3 个，都是看过上一批后、跑之前定的（定义见 u_long_select.py）。
第四批 lev（放大稳健候选）：U_VARIANT=wide+eff+stop2+grade THETADATA_TIER=value python -B u_long_refine.py lev，再不带参数汇总。
用法（ab_xasset 下）：先跑 logs/run_refine.sh、run_refine2.sh（11 个变体；stop1.5 / stop3 / top2+stop2 是看过前 8 个之后加的邻域与组合核对）、run_refine3.sh、run_refine4.sh，再 THETADATA_TIER=value python -B u_long_refine.py
输出 long/u_long_refine_{blend,summary}.csv。
"""
from __future__ import annotations

import json
import multiprocessing as mp
import sys

import numpy as np
import polars as pl

_ARGS = sys.argv[1:]
sys.argv = sys.argv[:1] + ["r3"]          # u_long_select 按第 3 轮的设置导入（SEL_CAP、尾部上限）
import common as C  # noqa: E402
import u_long_select as M  # noqa: E402
import unified as U  # noqa: E402

VARIANTS = ("base", "wide", "top2", "stop1", "stop1.5", "stop2", "stop3", "top2+stop2", "trend", "ddbrake", "vix",
            "eff", "wide+eff", "eff+stop2", "wide+eff+stop2", "grade", "eff+grade", "wide+eff+stop2+grade", "lev")
PAIR = {"稳健": "C80G", "进取": "B4G", "放大": "B4XG"}
CAPS = {"稳健": 0.35, "进取": 0.50, "放大": 0.65}


def _eq(spec, win, slip, cap):
    cal = M.cal_of(*win)
    if isinstance(spec, str):
        w, scen, caps, gates = M.cur_spec(spec)
        eq, done, _ = U.run(w, scen, caps, slip, cap, gates=gates, cal=cal)
    else:
        eq, done, _ = M.ev(spec[0], spec[1], cal, slip, cap)
    return eq, len(done)


def blend_job(a):
    role, fold, win, slip, cap = a
    p = json.loads((C.LONG / "u_long_select_r3.json").read_text(encoding="utf-8"))["pick"][f"FINAL|{role}" if fold in ("FULL", "HOLD6") else f"{fold}|{role}"]
    ea, na = _eq((p["w"], p["mode"]), win, slip, cap)
    eb, nb = _eq(PAIR[role], win, slip, cap)
    eq = ea.select("date", equity=0.5 * pl.col("equity") + 0.5 * eb["equity"])
    v = eq["equity"].to_numpy()
    return dict(label=f"blend_{role}", fold=fold, start=str(win[0]), end=str(win[1]), slip=slip, capital=cap, n=na + nb,
                ret=float(v[-1] - 1), **M.stats_of(eq))


def score(ev: pl.DataFrame, label: str) -> dict:
    out = {}
    for cap in (25_000, 1_000_000):
        f = ev.filter((pl.col("label") == label) & (pl.col("capital") == cap) & (pl.col("slip") == 0.5) & pl.col("fold").is_in(["F1", "F2", "F3"]))
        if f.height < 3:
            return {}
        g = float((f["ret"] + 1).product())
        dd = float(f["dd"].min())
        days = sum(len(M.cal_of(*M.FOLDS[k][1])) for k in ("F1", "F2", "F3"))
        ann = g ** (252 / days) - 1
        k = "25k" if cap == 25_000 else "1m"
        out |= {f"wf_ann_{k}": ann, f"wf_dd_{k}": dd, f"wf_score_{k}": ann / -dd}
    out["wf_score"] = (out["wf_score_25k"] + out["wf_score_1m"]) / 2
    return out


def main():
    assert C.data.TIER != "free", "要 THETADATA_TIER=value"
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(300); pl.Config.set_tbl_cols(-1)
    jobs = [(role, f, te, 0.5, c) for role in PAIR for f, (_, te) in M.FOLDS.items() if f != "FINAL" for c in (25_000, 1_000_000)]
    jobs += [(role, k, w, s, c) for role in PAIR for k, w in (("FULL", (M.S0, M.HOLD[1])), ("HOLD6", M.HOLD)) for s, c in U.CONDS]
    with mp.get_context("spawn").Pool(4) as pool:
        bl = pl.DataFrame(pool.map(blend_job, jobs, chunksize=2))
    bl.write_csv(C.LONG / "u_long_refine_blend.csv")

    rows = []
    srcs = [("r3", "")] + [(v, f"_{v}") for v in VARIANTS]
    for name, suf in srcs:
        f = C.LONG / f"u_long_select_r3{suf}_eval.csv"
        t = C.LONG / f"u_long_select_r3{suf}_tail.csv"
        if not f.exists():
            print("缺", f.name)
            continue
        ev, tl = pl.read_csv(f), pl.read_csv(t)
        for role in PAIR:
            rows.append(_row(name, f"new_{role}", ev, tl, role))
        if name == "r3":
            for role, cur in PAIR.items():
                rows.append(_row("current", cur, ev, tl, role))
    ev_r3 = pl.read_csv(C.LONG / "u_long_select_r3_eval.csv")
    tl_r3 = pl.read_csv(C.LONG / "u_long_select_r3_tail.csv")
    for role, cur in PAIR.items():
        r = _row("blend", f"blend_{role}", bl, None, role)
        ta = tl_r3.filter(pl.col("label") == f"new_{role}").group_by("wd", "drop").agg(pl.col("v").min())
        tb = tl_r3.filter(pl.col("label") == cur).group_by("wd", "drop").agg(pl.col("v").min())
        j = ta.join(tb, on=["wd", "drop"]).with_columns(v=0.5 * pl.col("v") + 0.5 * pl.col("v_right"))   # 两个账户各一半：各自最坏值的平均（偏保守）
        r |= {"tail12": float(j.filter(pl.col("drop") == 0.12)["v"].min()), "tail47": float(j.filter(pl.col("drop") == 0.047)["v"].min())}
        rows.append(r)
    sm = pl.DataFrame(rows)
    sm.write_csv(C.LONG / "u_long_refine_summary.csv")
    print(sm.with_columns(pl.col(pl.Float64).round(3)).sort("role", "variant"))


def _row(variant, label, ev, tl, role):
    def get(fold, cap=25_000, slip=0.5):
        f = ev.filter((pl.col("label") == label) & (pl.col("fold") == fold) & (pl.col("capital") == cap) & (pl.col("slip") == slip))
        return f.row(0, named=True) if f.height else {}
    full, hold, f1 = get("FULL"), get("HOLD6"), get("F1")
    med = ev.filter((pl.col("label") == label) & (pl.col("fold") == "FULL"))
    r = dict(variant=variant, role=role, label=label, **score(ev, label),
             full_cagr=full.get("cagr"), full_dd=full.get("dd"), full_sh=full.get("sharpe"),
             med_cagr=float(med["cagr"].median()) if med.height else None, med_dd=float(med["dd"].median()) if med.height else None,
             worst_dd=float(med["dd"].min()) if med.height else None,
             hold_cagr=hold.get("cagr"), hold_dd=hold.get("dd"), f1_cagr=f1.get("cagr"), f1_dd=f1.get("dd"))
    if tl is not None:
        x = tl.filter(pl.col("label") == label)
        r |= {"tail12": float(x.filter(pl.col("drop") == 0.12)["v"].min()), "tail47": float(x.filter(pl.col("drop") == 0.047)["v"].min())}
    return r


# ---------------------------------------------------------------- 第四批（2026-10-09，盘中验证后）：放大稳健候选
# 盘中报价那条线验证过稳健候选（wide+eff+stop2+grade），进取 / 放大的 stop2 候选在盘中成交下不比第 3 轮好。
# 这里不再给进取 / 放大另选结构，而是把同一折稳健候选的比例整体乘 k（单笔仍 ≤ 1），尾部上限换成该角色的分级上限：
# k 在 1 / 1.25 / 1.5 / 2 / 2.5 / 3 里按训练段（$1M）年化最大、回撤 ≥ −D 挑；稳健 k = 1（即候选本身）。
# 要用 U_VARIANT=wide+eff+stop2+grade 跑（停损、分级上限、扩网格的流定义随之生效）。
LEV_K = (1.0, 1.25, 1.5, 2.0, 2.5, 3.0)
LEV_SRC = "u_long_select_r3_wide+eff+stop2+grade.json"


def lev_w(fold, k):
    p = json.loads((C.LONG / LEV_SRC).read_text(encoding="utf-8"))["pick"][f"{fold}|稳健"]
    return {n: round(min(1.0, v * k), 4) for n, v in p["w"].items()}


def lev_train(a):
    fold, role, k = a
    (ta, tz), _ = M.FOLDS[fold]
    eq, _, _ = M.ev(lev_w(fold, k), f"surv_{CAPS[role]}", M.cal_of(ta, tz), cap=M.SEL_CAP)
    return dict(fold=fold, role=role, k=k, **M.stats_of(eq))


def main_lev():
    import os
    assert os.environ.get("U_VARIANT") == "wide+eff+stop2+grade", "要 U_VARIANT=wide+eff+stop2+grade"
    roles = {"稳健": (1.0,), "进取": LEV_K, "放大": LEV_K}
    D = dict(M.ROLES)
    with mp.get_context("spawn").Pool(4) as pool:
        tr = pl.DataFrame(pool.map(lev_train, [(f, r, k) for f in M.FOLDS for r, ks in roles.items() for k in ks]))
        tr.write_csv(C.LONG / "u_long_select_r3_lev_climb.csv")
        pick = {}
        for f in M.FOLDS:
            for r in roles:
                g = tr.filter((pl.col("fold") == f) & (pl.col("role") == r) & (pl.col("dd") >= -D[r])).sort("cagr", descending=True)
                k = g["k"][0] if g.height else 1.0
                pick[f"{f}|{r}"] = dict(fold=f, role=r, k=k, mode=f"surv_{CAPS[r]}", w=lev_w(f, k))
        (C.LONG / "u_long_select_r3_lev.json").write_text(json.dumps(dict(pick=pick), indent=1, ensure_ascii=False), encoding="utf-8")
        jobs = []
        for f, (_, te) in M.FOLDS.items():
            for r in roles:
                p = pick[f"{f}|{r}"]
                jobs += [(f"new_{r}", f, (p["w"], p["mode"]), te, 0.5, c) for c in (25_000, 1_000_000)]
        full = (M.S0, M.HOLD[1])
        for r in roles:
            p = pick[f"FINAL|{r}"]
            for slip, cap in U.CONDS:
                jobs += [(f"new_{r}", "FULL", (p["w"], p["mode"]), full, slip, cap),
                         (f"new_{r}", "SEL", (p["w"], p["mode"]), (M.S0, M.SEL_END), slip, cap),
                         (f"new_{r}", "HOLD6", (p["w"], p["mode"]), M.HOLD, slip, cap)]
        ev = pl.DataFrame(pool.map(M.eval_job, jobs, chunksize=2))
        ev.write_csv(C.LONG / "u_long_select_r3_lev_eval.csv")
        tl = pl.DataFrame([x for y in pool.map(M.tail_job, [(f"new_{r}", (pick[f"FINAL|{r}"]["w"], pick[f"FINAL|{r}"]["mode"]), s, c)
                                                           for r in roles for s, c in U.CONDS]) for x in y])
        tl.write_csv(C.LONG / "u_long_select_r3_lev_tail.csv")
    for k, v in pick.items():
        print(k, v["k"], v["w"])
    print(tr.with_columns(pl.col(pl.Float64).round(3)).sort("fold", "role", "k"))


if __name__ == "__main__":
    main_lev() if _ARGS[:1] == ["lev"] else main()
