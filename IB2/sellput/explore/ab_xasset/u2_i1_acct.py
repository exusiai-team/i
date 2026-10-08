"""U 口径重测 362–366 行里能直接落到账户层的子项：平仓规则、开仓门槛、半仓、CPI、换结构、分散到 SPY / QQQ、平日加仓、按"贵不贵"调仓。

问题：这些方向当时都在旧口径（A / B / C 老档位、无补缺口、无到期处理）下被否；U 下的默认档（C80G / B4G / B4XG）和 A / B 的 U 版（A5 / B4）
是否有哪个变体 6 个条件全部双优？
方法：u2_i1_lib 的链条（与 unified.run 逐位相同，self_check 核对），每个变体 × 档位 × 6 个条件（slip {0.5, 1.0} × {$25k, $100k, $1M}）。
  双优 = 年化更高且回撤不深（同档基线、同条件）；6/6 才算过。第二阶段（run 的 stage=ledger）给过关或接近的变体算账本尾部。
  档位：A5（A 的 U 版）、B4（B 的 U 版）、C（C 的 U 版）、默认档 C80G / B4G / B4XG。
输出 out/u2_i1_acct.csv（逐条件）、out/u2_i1_acct_sum.csv（逐变体汇总）。
用法：python -B u2_i1_acct.py run [组...]；python -B u2_i1_acct.py sum
"""
from __future__ import annotations

import math
import sys
from datetime import date
from functools import lru_cache
from multiprocessing import Pool

import numpy as np
import polars as pl

import common as C
import expiry as X
import u2_i1_lib as L
from u2_i1_lib import Var

TIERS = ("A5", "B4", "C", "C80G", "B4G", "B4XG")
CUT = date(2025, 9, 24)

# ---- 额外流（面板里都有）
for _n, (_sym, _wd, _H, _dl, _w) in {
        "iwm_fri1_w2": ("IWM", 4, 1, 0.20, 0.02), "iwm_mon1_w2": ("IWM", 0, 1, 0.20, 0.02),
        "iwm_tue1_w4": ("IWM", 1, 1, 0.20, 0.04), "iwm_wed1_w4": ("IWM", 2, 1, 0.20, 0.04), "iwm_thu1_w4": ("IWM", 3, 1, 0.20, 0.04),
        "spy_thu8": ("SPY", 3, 8, 0.30, 0.02)}.items():
    if _n != "spy_thu8":
        L.reg(_n, _sym, _wd, _H, _dl, _w)
for _b, (_wd, _dl, _w) in {"iwm_fri1": (4, .2, .08), "iwm_fri1_w4": (4, .2, .04), "iwm_mon1": (0, .2, .08), "iwm_mon1_w4": (0, .2, .04)}.items():
    for _s in ("SPY", "QQQ"):
        L.reg(f"{_b}@{_s}", _s, _wd, 1, _dl, _w)
IWM1 = ("iwm_fri1", "iwm_fri1_w4", "iwm_mon1", "iwm_mon1_w4")


# ---------------------------------------------------------------- 变体：平仓规则
def tp(x):
    return lambda s: s["gain"] >= x


def V_rule(key, rule, rule_on=None):
    return lambda: Var(key, rule=rule, rule_on=rule_on)


def _isnan(v):
    return v != v


RULES = {
    "hold_all": lambda s: False,
    "tp30": tp(.3), "tp50": tp(.5), "tp70": tp(.7), "tp80": tp(.8), "tp90": tp(.9),
    "rem_a_tl3_30": lambda s: s["tl"] >= 3 and s["gain"] >= .3,
    "rem_b_tl3_50": lambda s: s["tl"] >= 3 and s["gain"] >= .5,
    "rem_user": lambda s: (s["tl"] >= 2 and s["gain"] >= .8) or (s["tl"] == 1 and s["z"] == s["z"] and s["z"] < 1.0),
    "sl1": lambda s: s["gain"] <= -1.0, "sl2": lambda s: s["gain"] <= -2.0,
    "tp30_sl2": lambda s: s["gain"] >= .3 or s["gain"] <= -2.0,
    "dS50": lambda s: s["dS"] >= .5, "dS60": lambda s: s["dS"] >= .6,
    "z05": lambda s: s["z"] == s["z"] and s["z"] < .5, "z10": lambda s: s["z"] == s["z"] and s["z"] < 1.0,
}
ON_IWM = lambda sd: sd["H"] >= 2 and sd["sym"] == "IWM"      # noqa: E731
ON_SPY = lambda sd: sd["H"] >= 2 and sd["sym"] == "SPY"      # noqa: E731

VARS: dict = {"base": dict(grp="0", var=lambda: Var())}
for k, f in RULES.items():
    VARS[f"X:{k}"] = dict(grp="2 exit", var=V_rule(f"X:{k}", f))
for k in ("tp50", "tp80", "tp90", "hold_all"):
    VARS[f"X:{k}@iwm"] = dict(grp="2 exit", var=V_rule(f"X:{k}@iwm", RULES[k], ON_IWM))
    VARS[f"X:{k}@spy"] = dict(grp="2 exit", var=V_rule(f"X:{k}@spy", RULES[k], ON_SPY))


# ---------------------------------------------------------------- 变体：开仓门槛 / 缩放
@lru_cache(maxsize=None)
def cr_dist(sym, wd, H, delta, width, slip, rv: bool):
    """该流 IS 段（≤ 2025-09-24）每笔的 credit / W（rv=True 再除以标的 20 日已实现波动），升序。"""
    import g_lib
    out = []
    for t0, p in g_lib.panel(sym).get((wd, H, delta, width), {}).items():
        if t0 > CUT:
            continue
        cr = -(p["m"][0] + slip * p["h"][0]) / ((p["Ks"] - p["Kl"]) * 100)
        if cr <= 0:
            continue
        if rv:
            v = L._rv20(t0, sym if sym in L.spot() else "IWM")
            if not v == v or v <= 0:
                continue
            cr /= v
        out.append(cr)
    return np.array(sorted(out))


def sdk(sd):
    return (sd["sym"], sd["wd"], sd["H"], sd["delta"], sd["width"])


def g_rich_abs(theta, wds):
    return lambda c: not (c["sd"]["wd"] in wds and c["cr"] < theta)


def g_rich_q(q, wds):
    def g(c):
        if c["sd"]["wd"] not in wds:
            return True
        d = cr_dist(*sdk(c["sd"]), c["slip"], False)
        return c["cr"] >= np.quantile(d, q)
    return g


for th in (0.01, 0.015, 0.0175):
    VARS[f"G:rich_mon<{th}"] = dict(grp="2 gate", var=(lambda th=th: Var(f"G:rich_mon<{th}", gate=g_rich_abs(th, (0,)))))
    VARS[f"G:rich_fri<{th}"] = dict(grp="2 gate", var=(lambda th=th: Var(f"G:rich_fri<{th}", gate=g_rich_abs(th, (4,)))))
for q in (0.25,):
    VARS[f"G:rich_mon_q{q}"] = dict(grp="2 gate", var=(lambda q=q: Var(f"G:rich_mon_q{q}", gate=g_rich_q(q, (0,)))))
    VARS[f"G:rich_fri_q{q}"] = dict(grp="2 gate", var=(lambda q=q: Var(f"G:rich_fri_q{q}", gate=g_rich_q(q, (4,)))))
VARS["G:vix9d_fri"] = dict(grp="2 gate", var=lambda: Var("G:vix9d_fri", gate=lambda c: not (c["sd"]["wd"] == 4 and (c["s"]["ts9"] or 0) >= 1.0)))
VARS["G:vix9d_all"] = dict(grp="2 gate", var=lambda: Var("G:vix9d_all", gate=lambda c: not ((c["s"]["ts9"] or 0) >= 1.0)))
VARS["G:half_ts95"] = dict(grp="2 gate", var=lambda: Var(
    "G:half_ts95", scale=lambda c: 0.5 if (c["sd"]["wd"] == 4 and c["s"]["ts"] is not None and 0.95 <= c["s"]["ts"] < 1.0) else 1.0))


# ---------------------------------------------------------------- 变体：CPI（持有期 (t0, E] 含 CPI 公布日不开）
@lru_cache(maxsize=None)
def cpi_days():
    return frozenset(date.fromisoformat(x) for x in open(C.HERE / "cpi_dates.csv", encoding="utf-8").read().split()[1:])


def tf_cpi(h2_only):
    def f(x):
        if h2_only and L.sdef(x.info["stream"].split("~")[0])["H"] < 2:
            return True
        E = x.legs[0].exp
        return not any(x.t0 < d <= E for d in cpi_days())
    return f


def tf_cpi_set(days):
    return lambda x: not any(x.t0 < d <= x.legs[0].exp for d in days)


EV0213 = frozenset({date(2024, 2, 13)})
VARS["C:cpi_ex0213"] = dict(grp="3 cpi", tf=lambda: tf_cpi_set(cpi_days() - EV0213))      # 去掉 2024-02-13 之外的 CPI 窗口（检验是否靠单日）
VARS["C:cpi_only0213"] = dict(grp="3 cpi", tf=lambda: tf_cpi_set(EV0213))                  # 只去掉 2024-02-13 那一天（事后挑日的对照）
VARS["C:cpi_all"] = dict(grp="3 cpi", tf=lambda: tf_cpi(False))
VARS["C:cpi_h2"] = dict(grp="3 cpi", tf=lambda: tf_cpi(True))


# ---------------------------------------------------------------- 变体：改权重（分散 / 加仓 / 换结构 / 放大 A4 / 贵不贵调仓）
def wt_split(fs, fq):
    def f(tier, w, scen, caps):
        out = {}
        for n, rf in w.items():
            if n in IWM1 and rf > 0:
                out[n] = rf * (1 - fs - fq)
                if fs:
                    out[f"{n}@SPY"] = rf * fs
                if fq:
                    out[f"{n}@QQQ"] = rf * fq
            else:
                out[n] = rf
        return out, scen, caps
    return f


def wt_add(names, rf):
    def f(tier, w, scen, caps):
        return {**w, **{n: rf for n in names}}, scen, caps
    return f


for lab, (fs, fq) in {"spy1/3": (1 / 3, 0), "qqq1/3": (0, 1 / 3), "spy+qqq 1/3 each": (1 / 3, 1 / 3), "spy1/2": (.5, 0)}.items():
    VARS[f"D:split_{lab}"] = dict(grp="4 split", wt=lambda fs=fs, fq=fq: wt_split(fs, fq))
for rf in (0.1, 0.2, 0.4):
    VARS[f"D:add_tue-thu_{rf}"] = dict(grp="4 add", wt=lambda rf=rf: wt_add(("iwm_tue1_w4", "iwm_wed1_w4", "iwm_thu1_w4"), rf))
    VARS[f"D:add_thu_{rf}"] = dict(grp="4 add", wt=lambda rf=rf: wt_add(("iwm_thu1_w4",), rf))


@lru_cache(maxsize=None)
def tail_unit(name, jump=0.047):
    """该流（slip 0.5 持有到期交易）在标的一次性跳 −jump 时每单位 risk 的中位亏损（到期损益公式）。"""
    d = L.sdef(name)
    vals = []
    for x in LIB_trades(d):
        ks, kl = X.strikes(x)
        s0 = L.spot()[d["sym"]][x.t0]
        loss = min(max(ks - s0 * (1 - jump), 0.0), ks - kl) * 100 + x.cost0
        vals.append(max(loss, 0.0) / x.risk)
    return float(np.median(vals))


def LIB_trades(d):
    return L.LIB._trades(d["sym"], d["wd"], d["H"], d["delta"], d["width"], None, 0.5, L.LIB.Gates(basis="patched"))


def wt_swap(kinds):
    """周五 / 周一的 IWM 1 天流换成宽 2%，rf 按"−4.7% 跳空时亏损占权益相同"缩放。"""
    def f(tier, w, scen, caps):
        out = {}
        for n, rf in w.items():
            if n in ("iwm_fri1", "iwm_fri1_w4") and "fri" in kinds:
                m = "iwm_fri1_w2"
            elif n in ("iwm_mon1", "iwm_mon1_w4") and "mon" in kinds:
                m = "iwm_mon1_w2"
            else:
                out[n] = out.get(n, 0.0) + rf
                continue
            out[m] = out.get(m, 0.0) + rf * tail_unit(n) / tail_unit(m)
        return out, scen, caps
    return f


VARS["S:swap_fri_w2"] = dict(grp="2 struct", wt=lambda: wt_swap(("fri",)))
VARS["S:swap_both_w2"] = dict(grp="2 struct", wt=lambda: wt_swap(("fri", "mon")))


def wt_a4(k):
    def f(tier, w, scen, caps):
        a4 = dict(L.S.TIERS["A4"])
        return {n: rf * k for n, rf in a4.items()}, (), None
    return f


for k in (1.0, 1.4, 1.7, 2.0, 2.4):
    VARS[f"E:A4x{k}"] = dict(grp="5 a4", wt=lambda k=k: wt_a4(k), tiers=("B4", "B4G", "B4XG"))


def sc_rich(mode, hi=1.5):
    """按 credit/W ÷ 已实现波动在该流 IS 三分位里的位置调仓：low = 底三分之一。"""
    def s(c):
        d = cr_dist(*sdk(c["sd"]), c["slip"], True)
        v = L._rv20(c["t0"], c["sd"]["sym"] if c["sd"]["sym"] in L.spot() else "IWM")
        if not v == v or v <= 0 or len(d) < 6:
            return 1.0
        r = c["cr"] / v
        lo, hi_ = np.quantile(d, [1 / 3, 2 / 3])
        if mode == "skip_low":
            return 0.0 if r < lo else 1.0
        if mode == "half_low":
            return 0.5 if r < lo else 1.0
        if mode == "hi_up":
            return hi if r >= hi_ else 1.0
        if mode == "half_low_hi_up":
            return 0.5 if r < lo else (hi if r >= hi_ else 1.0)
        return 1.0
    return s


for m in ("skip_low", "half_low", "hi_up", "half_low_hi_up"):
    VARS[f"E:rich_{m}"] = dict(grp="5 rich", var=(lambda m=m: Var(f"E:rich_{m}", scale=sc_rich(m))))


# ---------------------------------------------------------------- 运行
def job(a):
    tier, vn, cond, ledger = a
    v = VARS[vn]
    w, sc, cp = L.tier_spec(tier)
    if "wt" in v:
        w, sc, cp = v["wt"]()(tier, w, sc, cp)
    var = v["var"]() if "var" in v else Var()
    tf = v["tf"]() if "tf" in v else None
    try:
        r = L.cond_row(f"{tier}|{vn}", w, sc, cp, cond, var, ledger=ledger, tfilter=tf)
    except Exception as e:                         # noqa: BLE001
        return dict(label=f"{tier}|{vn}", slip=cond[0], capital=cond[1], err=repr(e))
    return dict(tier=tier, variant=vn, grp=v["grp"], **r)


def main_run(groups):
    jobs = []
    for vn, v in VARS.items():
        if groups and v["grp"] not in groups and vn != "base":
            continue
        for t in v.get("tiers", TIERS):
            for c in L.CONDS:
                jobs.append((t, vn, c, False))
    for t in TIERS:
        for c in L.CONDS:
            if ("base" in VARS) and (t, "base", c, False) not in jobs:
                jobs.append((t, "base", c, False))
    jobs = list(dict.fromkeys(jobs))
    with Pool(3) as p:
        rows = p.map(job, jobs, chunksize=6)
    df = pl.DataFrame(rows, infer_schema_length=None)
    suffix = "" if not groups else "_" + "_".join(g.replace(" ", "") for g in groups)
    df.write_csv(C.OUT / f"u2_i1_acct{suffix}.csv")
    if "err" in df.columns:
        print(df.filter(pl.col("err").is_not_null()).select("label", "err").unique())
    print(len(df), "rows")


def main_sum(files):
    df = pl.concat([pl.read_csv(C.OUT / f, infer_schema_length=None) for f in files], how="diagonal_relaxed")
    df = df.filter(pl.col("err").is_null()) if "err" in df.columns else df
    df = df.unique(subset=["label", "slip", "capital"], keep="last")
    rows = []
    for t in sorted(df["tier"].unique().to_list()):
        base = f"{t}|base"
        for lab in sorted(df.filter(pl.col("tier") == t)["label"].unique().to_list()):
            if lab == base:
                continue
            d = L.dual(df, base, lab)
            d.update(tier=t, variant=lab.split("|", 1)[1], grp=df.filter(pl.col("label") == lab)["grp"][0])
            rows.append(d)
    out = pl.DataFrame(rows)
    out.write_csv(C.OUT / "u2_i1_acct_sum.csv")
    pl.Config.set_tbl_rows(400); pl.Config.set_tbl_width_chars(220); pl.Config.set_tbl_cols(20)
    for t in sorted(out["tier"].unique().to_list()):
        b = df.filter((pl.col("label") == f"{t}|base") & (pl.col("slip") == 0.5) & (pl.col("capital") == 25_000)).row(0, named=True)
        print(f"== {t} base {b['cagr']:.3f} / {b['dd']:.3f} calmar {b['calmar']:.2f}")
        print(out.filter(pl.col("tier") == t).sort("grp", "variant").select(
            "grp", "variant", "dual", pl.col("cagr", "dd", "calmar", "d_cagr", "d_dd", "REP").round(4), "n_trades"))


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.set_start_method("spawn")  # Linux 默认 fork 会继承 polars 线程池，子进程第一次并行调用就卡死；spawn 与原 Windows 环境一致
    if sys.argv[1] == "run":
        main_run(sys.argv[2:])
    else:
        main_sum(sys.argv[2:] or ["u2_i1_acct.csv"])
