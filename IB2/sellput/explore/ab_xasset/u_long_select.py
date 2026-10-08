"""在 2020-12 起的长 EOD 上按唯一口径 U 重选 IWM / SPY 按星期几价差组合（README 二.5"在长 EOD 上重选"）。

问题：现行三档（C80G / B4G / B4XG）在 2020-12 → 2023-05 严格样本外亏 17%–31%、回撤 −54% 到 −72%（u_long.py）。
它们的结构（Δ、宽度）、比例、倍数、尾部上限都只在 2023-06 → 2026-09 上选过。这里用长样本重选，目标是收益更高、回撤更小。

切分（跑之前定，之后不改）
  保留段  HOLD = 2025-09-25 → 2026-09-23（最后 12 个月）。选参、向前滚动都不看它；最终三档定下后只跑一次。
  选参段  2020-12-01 → 2025-09-24。
  向前滚动 3 折（训练段都从 2020-12-01 起、逐年加长；测试段是紧接着的 12 个月，从 $25k 重新起步）：
    F1 训练 → 2022-09-30，测试 2022-10-01 → 2023-09-30
    F2 训练 → 2023-09-30，测试 2023-10-01 → 2024-09-30
    F3 训练 → 2024-09-30，测试 2024-10-01 → 2025-09-24
  终选：训练 = 整个选参段，测试 = 保留段。
  每一折、终选都把下面两步从头跑一遍，只用该折的训练段。

选法（每个训练段）
  第 1 步 结构：7 个开仓位（流的标的 × 开仓星期几 × 到期 × 出场，与现行各档相同）：
    IWM 周五→周一、周一→周二、周一→周三、周五→周二（持有到期，挂牌前 RUTW 补位，同 U）；
    SPY 周五→周一（持有到期）、周五→下周五、周四→第 6 个交易日（止盈 30%）。
    每个开仓位在 Δ × 宽度网格（IWM Δ 0.10 / 0.15 / 0.20 / 0.25 × 宽 2% / 4% / 8% / 12%；SPY Δ 0.10 / 0.15 / 0.20 / 0.30 / 0.40 × 宽 2% / 4% / 8%）上
    算每笔按 1 美元风险的逐日损益（strat.daily_pnl，到期按 U 扣买回短腿成本），打分 = 年化 / |最大回撤|（与杠杆无关），
    取 3×3 邻域平均分最高的格子（参数平台），要求训练段 ≥ 25 笔且年化 > 0；没有合格格子的开仓位不用。
  第 2 步 比例：选出的流成对爬山（u_select 同一方法：随机取两条流 a += 步长、b −= 步长（概率 0.7），步长 {0.02, 0.04, 0.08, 0.15}，
    单笔比例夹在 [0, 1]，连续 300 次没有改进就停）。目标 = 训练段年化（$25k、slip 0.5）；约束 训练段回撤 ≥ −D。
    角色：稳健 D = 0.15、进取 D = 0.25、放大 D = 0.35。尾部模式 none（不设预算）或 surv_0.8（B4X 的 16 个情景，周一 / 周四 / 周五开仓后
    在场亏损 ≤ 80% 权益）。起点：全部 0.05、全部 0.10、只开周五→周一 0.30；种子 0 / 1。每个 (D, 模式) 取训练段年化最高的一组，
    两种模式里再取训练段年化高的那个作为该角色。额度顺序：IWM 周五→周一、SPY 周五→周一、SPY 周五→下周五、IWM 周一→周二、
    IWM 周一→周三、SPY 周四、IWM 周五→周二（同现行档）。
  报告：每折测试段与保留段的年化 / 回撤，对照现行三档与计划 C 同一段；终选另报 6 个条件、全段、账本尾部。
  现行三档的选参用过 2023-06 → 2026-09，包括保留段，所以它们在保留段上的数字对它们有利。

输出 long/u_long_select[_r2|_r3]_{grid,climb,eval,tail}.csv、long/u_long_select[_r2|_r3].json。
用法（ab_xasset 下）：THETADATA_TIER=value python -B u_long_select.py [r2 | r3 | tail]
"""
from __future__ import annotations

import json
import multiprocessing as mp
import random
import sys
import zlib
from datetime import date

import numpy as np
import polars as pl

import common as C
import expiry_rule as ER
import r3_gapaware as R3
import transfer as TR
import u_long as L
import unified as U

sys.path.insert(0, str(C.OPT / "r1_robust"))

S0, SEL_END = date(2020, 12, 1), date(2025, 9, 24)
HOLD = (date(2025, 9, 25), date(2026, 9, 23))
FOLDS = {"F1": ((S0, date(2022, 9, 30)), (date(2022, 10, 1), date(2023, 9, 30))),
         "F2": ((S0, date(2023, 9, 30)), (date(2023, 10, 1), date(2024, 9, 30))),
         "F3": ((S0, date(2024, 9, 30)), (date(2024, 10, 1), SEL_END)),
         "FINAL": ((S0, SEL_END), HOLD)}
# 开仓位：(名字前缀, 标的, 星期几, h, 止盈)；顺序 = 额度顺序
SLOTS = (("f1", "IWM", 4, 1, None), ("sf1", "SPY", 4, 1, None), ("sf5", "SPY", 4, 5, 0.3), ("m1", "IWM", 0, 1, None),
         ("m2", "IWM", 0, 2, None), ("st6", "SPY", 3, 6, 0.3), ("f2", "IWM", 4, 2, None))
GRID = {"IWM": ((0.10, 0.15, 0.20, 0.25), (0.02, 0.04, 0.08, 0.12)),
        "SPY": ((0.10, 0.15, 0.20, 0.30, 0.40), (0.02, 0.04, 0.08))}
MIN_N = 25
ROLES = {"稳健": 0.15, "进取": 0.25, "放大": 0.35}
MODES = ("none", "surv_0.8")
STEP = (0.02, 0.04, 0.08, 0.15)
SEEDS = (0, 1)
BUDGET = 300
# 第 2 轮（r2，看过第 1 轮结果后事先定）：第 1 轮两种模式都选了 none，换来的是深跌敞口——同跌 8% / 12% 时在场亏损 −71% 到 −105%，
# 比现行档还深（u_long_select_tail.csv）；2020-02-21 那周（VIX 17.1、门槛全过，^GSPC 周五→周五 −11.5%）就在数据起点之前。
# 所以第 2 轮把尾部预算定成角色的一部分，不再让训练段年化在有 / 无预算之间挑：B4X 的 16 个情景（同跌 2%–12% 与 1990 年以来的
# 5 组真实最坏联合跌幅），周一 / 周四 / 周五开仓后在场亏损 ≤ c × 权益，稳健 c = 0.35、进取 0.50、放大 0.65
# （现行 C80G / B4G / B4XG 同跌 12% 时 −59% / −86% / −95%）。其余（切分、结构、爬山、D）与第 1 轮相同。
# 第 3 轮（r3，看过第 2 轮结果后事先定）：第 2 轮在 $25k 上爬山，整数张取整让小比例的流在 $25k 时开不出（终选稳健 $25k 878 笔、
# $1M 1117 笔），选出来的回撤靠这个取整：同一组比例 $25k 回撤 −14.5%、$1M −31.2%（现行 C80G −53.9% / −56.9%）。
# 所以第 3 轮爬山改在 $1M（取整误差可忽略，选出的比例与本金无关），其余与第 2 轮相同；评估照旧报 6 个条件，各折测试段另报 $1M。
ROLE_MODES = {D: MODES for D in ROLES.values()}
TAG = ""
SEL_CAP = 25_000          # 爬山与各折测试段用的本金
if sys.argv[1:2] in (["r2"], ["r3"]):
    ROLE_MODES = {0.15: ("surv_0.35",), 0.25: ("surv_0.5",), 0.35: ("surv_0.65",)}
    TAG = "_" + sys.argv[1]
if sys.argv[1:2] == ["r3"]:
    SEL_CAP = 1_000_000


def sname(p, d, w):
    return f"L_{p}_d{int(round(d * 100))}_w{int(round(w * 100))}"


def _register():
    """把网格里的每条流登记进 strategy.STREAMS（lib.stream_def 从这里读）；spawn 的子进程导入本模块时也会执行。"""
    S = TR._lib().S
    for p, sym, wd, h, tp in SLOTS:
        ds, ws = GRID[sym]
        for d in ds:
            for w in ws:
                n = sname(p, d, w)
                if n not in S.STREAMS:
                    S.STREAMS[n] = S.Stream(n, sym, wd, h, d, w, tp)


_register()


def cal_of(a, z):
    return [d for d in L.cal_long() if a <= d <= z]


def tail_of(mode):
    S = TR._lib().S
    if mode == "none":
        return (), None
    c = float(mode.split("_")[1])
    sc = S.TAIL_SCEN_BY_TIER["B4X"]
    return sc, {wd: (c,) * len(sc) for wd in (0, 3, 4)}


# ---------------------------------------------------------------- 第 1 步：结构
_UNIT: dict = {}


def unit_trades(n):
    """一条流按 U 的成交（含 RUTW 补位、到期买回成本），slip 0.5。"""
    if n not in _UNIT:
        lib = TR._lib()
        tr, sym = R3.build({n: 0.1}, 0.5, lib.Gates(basis="patched"), True)
        _UNIT[n] = ER.adjust(tr, sym, 0.5, U.EXPIRY)
    return _UNIT[n]


def grid_job(a):
    from strat import daily_pnl, metrics
    n, (ta, tz) = a
    cal = cal_of(S0, HOLD[1])
    tr = [x for x in unit_trades(n) if ta <= x.t0 <= tz]
    pnl, risk = daily_pnl(tr, cal)
    m = metrics(pnl, risk, cal, ta, tz)
    return dict(stream=n, train_end=str(tz), n=len(tr), ann=m.get("ann", np.nan), mdd=m.get("mdd", np.nan),
                ratio=m.get("ratio", np.nan), win=float(np.mean([x.total > 0 for x in tr])) if tr else np.nan,
                worst=float(min((x.total / x.risk for x in tr), default=np.nan)))


def pick_struct(g: pl.DataFrame) -> dict:
    """每个开仓位取 3×3 邻域平均分最高的合格格子。返回 {开仓位: 流名}。"""
    out = {}
    by = {r["stream"]: r for r in g.iter_rows(named=True)}
    for p, sym, *_ in SLOTS:
        ds, ws = GRID[sym]
        best, bs = None, -np.inf
        for i, d in enumerate(ds):
            for j, w in enumerate(ws):
                r = by[sname(p, d, w)]
                if r["n"] < MIN_N or not (r["ann"] > 0):
                    continue
                nb = [by[sname(p, ds[a], ws[b])]["ratio"] for a in range(max(0, i - 1), min(len(ds), i + 2))
                      for b in range(max(0, j - 1), min(len(ws), j + 2))]
                nb = [x if np.isfinite(x) else 0.0 for x in nb]
                s = float(np.mean(nb))
                if s > bs:
                    best, bs = sname(p, d, w), s
        if best is not None:
            out[p] = best
    return out


# ---------------------------------------------------------------- 第 2 步：比例
def stats_of(eq, a=None, z=None):
    from bt import stats
    s = stats(eq, a, z)
    return dict(cagr=s.get("cagr", np.nan), dd=s.get("maxdd", np.nan), sharpe=s.get("sharpe", np.nan), worst_m=s.get("worst_m", np.nan))


def ev(w, mode, cal, slip=0.5, cap=25_000):
    scen, caps = tail_of(mode)
    eq, done, sym = U.run({n: v for n, v in w.items() if v > 0}, scen, caps, slip, cap, cal=cal)
    return eq, done, sym


def climb(a):
    fold, D, mode, start_lab, seed, names = a
    (ta, tz), _ = FOLDS[fold]
    cal = cal_of(ta, tz)
    rnd = random.Random(zlib.crc32(f"{fold}|{D}|{mode}|{start_lab}|{seed}".encode()))
    init = {"all05": 0.05, "all10": 0.10}
    w = {n: (init[start_lab] if start_lab in init else (0.30 if n.startswith("L_f1_") else 0.0)) for n in names}
    f = lambda t: stats_of(ev(t, mode, cal, cap=SEL_CAP)[0])  # noqa: E731
    best = f(w)
    feas = lambda r: r["dd"] >= -D and np.isfinite(r["cagr"])  # noqa: E731
    if not feas(best):            # 起点不可行：整体按比例缩到可行
        for k in (0.75, 0.5, 0.35, 0.25, 0.15, 0.1):
            t = {n: round(v * k, 3) for n, v in w.items()}
            r = f(t)
            if feas(r):
                w, best = t, r
                break
        else:
            return None
    tried, stall, n_ev = set(), 0, 0
    while stall < BUDGET:
        x, y = rnd.sample(names, 2) if len(names) > 1 else (names[0], names[0])
        t = dict(w)
        t[x] = round(min(max(t[x] + rnd.choice(STEP), 0.0), 1.0), 3)
        if rnd.random() < 0.7 and y != x:
            t[y] = round(min(max(t[y] - rnd.choice(STEP), 0.0), 1.0), 3)
        key = tuple(t.values())
        if key in tried:
            stall += 1
            continue
        tried.add(key)
        r = f(t)
        n_ev += 1
        if feas(r) and r["cagr"] > best["cagr"] + 1e-4:
            w, best, stall = t, r, 0
        else:
            stall += 1
    return dict(fold=fold, D=D, mode=mode, start=start_lab, seed=seed, n_ev=n_ev, w=json.dumps({n: v for n, v in w.items() if v > 0}),
                train_cagr=best["cagr"], train_dd=best["dd"])


# ---------------------------------------------------------------- 评估
def cur_spec(t):
    S = TR._lib().S
    if t == "PlanC":
        return {"iwm_fri1": 0.7, "iwm_mon1": 0.7}, (), None, {"ts_max": None}
    return dict(S.TIERS[t]), S.tail_scen(t), S.TAIL_CAP.get(t), None


def eval_job(a):
    """label, fold, 权重 / 现行档, 模式, 窗口 → 指标。窗口 = (起, 止)，从 $25k 重新起步。"""
    label, fold, spec, win, slip, cap = a
    cal = cal_of(*win)
    if isinstance(spec, str):
        w, scen, caps, gates = cur_spec(spec)
        eq, done, _ = U.run(w, scen, caps, slip, cap, gates=gates, cal=cal)
    else:
        w, mode = spec
        eq, done, _ = ev(w, mode, cal, slip, cap)
    v = eq["equity"].to_numpy()
    r = v[1:] / v[:-1] - 1
    return dict(label=label, fold=fold, start=str(win[0]), end=str(win[1]), slip=slip, capital=cap, n=len(done),
                worst_day=float(r.min()) if len(r) else np.nan, ret=float(v[-1] - 1), **stats_of(eq))


def tail_job(a):
    import u_readme as UR
    label, spec, slip, cap = a
    cal = cal_of(S0, HOLD[1])
    if isinstance(spec, str):
        w, scen, caps, gates = cur_spec(spec)
        eq, done, sym = U.run(w, scen, caps, slip, cap, gates=gates, cal=cal)
    else:
        eq, done, sym = ev(spec[0], spec[1], cal, slip, cap)
    v = eq["equity"].to_numpy() * cap
    prev = dict(zip(cal, np.concatenate([[cap], v[:-1]])))
    scen = [(x, x) for x in TAIL_DROPS]
    return [dict(label=label, slip=slip, capital=cap, wd=wd, drop=d, v=x)
            for wd in (0, 3, 4) for d, x in zip(TAIL_DROPS, UR.book_worst(done, cal, U.spot(), sym, scen, prev, wd))]


TAIL_DROPS = (0.03, 0.047, 0.08, 0.12)


def main():
    assert C.data.TIER != "free", "要 THETADATA_TIER=value"
    pl.Config.set_tbl_rows(300); pl.Config.set_tbl_width_chars(260); pl.Config.set_tbl_cols(-1)
    names = [sname(p, d, w) for p, sym, *_ in SLOTS for d in GRID[sym][0] for w in GRID[sym][1]]
    ctx = mp.get_context("spawn")
    with ctx.Pool(4) as pool:
        # 第 1 步
        grid = pl.DataFrame(pool.map(grid_job, [(n, tr) for n in names for tr, _ in FOLDS.values()], chunksize=8))
        grid.write_csv(C.LONG / f"u_long_select{TAG}_grid.csv")
        struct = {f: pick_struct(grid.filter(pl.col("train_end") == str(tr[1]))) for f, (tr, _) in FOLDS.items()}
        print("结构", json.dumps(struct, indent=1))
        # 第 2 步
        order = {p: i for i, (p, *_) in enumerate(SLOTS)}
        jobs = []
        for f, st in struct.items():
            nm = [st[p] for p in sorted(st, key=order.get)]
            for D in ROLES.values():
                for m in ROLE_MODES[D]:
                    for lab in ("all05", "all10", "f1only"):
                        for s in SEEDS:
                            jobs.append((f, D, m, lab, s, nm))
        cl = pl.DataFrame([r for r in pool.imap_unordered(climb, jobs, chunksize=1) if r is not None])
        cl.write_csv(C.LONG / f"u_long_select{TAG}_climb.csv")
        pick = {}
        for f in FOLDS:
            for role, D in ROLES.items():
                g = cl.filter((pl.col("fold") == f) & (pl.col("D") == D)).sort("train_cagr", descending=True)
                b = g.row(0, named=True)
                st_names = [struct[f][p] for p in sorted(struct[f], key=order.get)]
                w = json.loads(b["w"])
                pick[f"{f}|{role}"] = dict(fold=f, role=role, D=D, mode=b["mode"], w={n: w[n] for n in st_names if n in w},
                                           train_cagr=b["train_cagr"], train_dd=b["train_dd"])
        (C.LONG / f"u_long_select{TAG}.json").write_text(json.dumps(dict(struct=struct, pick=pick), indent=1, ensure_ascii=False),
                                                   encoding="utf-8")
        # 评估：每折测试段（新档 vs 现行档 / 计划 C），终选在保留段、全段与 6 个条件
        refs = ("C80G", "B4G", "B4XG", "PlanC")
        ev_jobs = []
        for f, (_, te) in FOLDS.items():
            for role in ROLES:
                p = pick[f"{f}|{role}"]
                ev_jobs += [(f"new_{role}", f, (p["w"], p["mode"]), te, 0.5, c) for c in {25_000, SEL_CAP}]
            for t in refs:
                ev_jobs += [(t, f, t, te, 0.5, c) for c in {25_000, SEL_CAP}]
        full = (S0, HOLD[1])
        for role in ROLES:
            p = pick[f"FINAL|{role}"]
            for slip, cap in U.CONDS:
                ev_jobs.append((f"new_{role}", "FULL", (p["w"], p["mode"]), full, slip, cap))
                ev_jobs.append((f"new_{role}", "SEL", (p["w"], p["mode"]), (S0, SEL_END), slip, cap))
                ev_jobs.append((f"new_{role}", "HOLD6", (p["w"], p["mode"]), HOLD, slip, cap))
        for t in refs:
            for slip, cap in U.CONDS:
                ev_jobs.append((t, "FULL", t, full, slip, cap))
                ev_jobs.append((t, "SEL", t, (S0, SEL_END), slip, cap))
                ev_jobs.append((t, "HOLD6", t, HOLD, slip, cap))
        evd = pl.DataFrame(pool.map(eval_job, ev_jobs, chunksize=2))
        evd.write_csv(C.LONG / f"u_long_select{TAG}_eval.csv")
        tl = pl.DataFrame([r for x in pool.map(tail_job, [(f"new_{role}", (pick[f"FINAL|{role}"]["w"], pick[f"FINAL|{role}"]["mode"]), s, c)
                                                         for role in ROLES for s, c in U.CONDS]
                                                + [(t, t, s, c) for t in refs[:3] for s, c in U.CONDS]) for r in x])
        tl.write_csv(C.LONG / f"u_long_select{TAG}_tail.csv")

    for k, v in pick.items():
        print(k, v["mode"], f"train {v['train_cagr']:.3f}/{v['train_dd']:.3f}", v["w"])
    main_ = evd.filter((pl.col("slip") == 0.5) & pl.col("capital").is_in([25_000, SEL_CAP]))
    print(main_.select("label", "fold", "capital", "start", "end", "n",
                       *[pl.col(c).round(4) for c in ("cagr", "dd", "sharpe", "worst_m", "worst_day")]).sort("fold", "capital", "label"))
    # 向前滚动拼接：3 折测试段收益连乘
    wf = (main_.filter(pl.col("fold").is_in(["F1", "F2", "F3"])).group_by("label", "capital")
          .agg(wf_growth=(pl.col("ret") + 1).product(), wf_worst_dd=pl.col("dd").min()).sort("capital", "label"))
    print(wf)
    print(evd.filter(pl.col("fold") != "F1").group_by("label", "fold").agg(med_cagr=pl.col("cagr").median().round(4),
                                                                          med_dd=pl.col("dd").median().round(4),
                                                                          worst_dd=pl.col("dd").min().round(4))
          .filter(pl.col("fold").is_in(["FULL", "SEL", "HOLD6"])).sort("fold", "label"))
    print(tl.group_by("label", "wd", "drop").agg(pl.col("v").min().round(3)).sort("label", "wd", "drop"))


def main_tail():
    """只重跑账本尾部（读 long/u_long_select.json 的终选），给周一 / 周四 / 周五组在同跌 3% / 4.7% / 8% / 12% 的最坏值。"""
    pick = json.loads((C.LONG / f"u_long_select{TAG}.json").read_text(encoding="utf-8"))["pick"]
    jobs = [(f"new_{role}", (pick[f"FINAL|{role}"]["w"], pick[f"FINAL|{role}"]["mode"]), s, c) for role in ROLES for s, c in U.CONDS] \
        + [(t, t, s, c) for t in ("C80G", "B4G", "B4XG") for s, c in U.CONDS]
    with mp.get_context("spawn").Pool(4) as pool:
        tl = pl.DataFrame([r for x in pool.map(tail_job, jobs) for r in x])
    tl.write_csv(C.LONG / f"u_long_select{TAG}_tail.csv")
    pl.Config.set_tbl_rows(100)
    print(tl.group_by("label", "wd", "drop").agg(pl.col("v").min().round(3)).sort("drop")
          .pivot(on="drop", index=["label", "wd"], values="v").sort("label", "wd"))


if __name__ == "__main__":
    main_tail() if sys.argv[1:] == ["tail"] else main()     # 参数：无 = 第 1 轮；r2 / r3 = 第 2 / 3 轮；tail = 只重跑第 1 轮的账本尾部
