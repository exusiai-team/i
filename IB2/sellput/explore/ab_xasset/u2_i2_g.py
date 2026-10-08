"""u2_i2 ROW 7（G 档后续方向：周一→周二降权后再放大 / 收紧周一上限 / 预算挪给周一→周三）在唯一口径 U 上重测。
只读本地真实 EOD 缓存，单进程。r3_gapaware.py 的 variants() / variants_r() 原定义在旧口径（README 12 + 补缺口 8 条件）上，
这里换成 U 的 6 个条件，并把父档扩到 C80G / B4G / B4XG 的亲本（B4X、C80）。

用法：python -B u2_i2_g.py <7a|7b|7c>   输出 out/u2_i2_g_<item>.csv（全部候选 x 6 条件汇总）、日志 logs/u2_i2_g_<item>.log

预先登记（看结果前写死）
  7a  周一→周二（iwm_mon1 / iwm_mon1_w4）单笔 x m，m ∈ {0.75, 0.5, 0.25, 0.0}，再整体 x k，k = 0.90..1.60（0.05 步，15 个）；
      尾部情景与上限沿用父档。父档 B4 / A5 / C80 / B4X。m = 0.25 的行就是"G 档 x k"（B4G / C80G / B4XG），
      所以"G 之上 k ≠ 1 有没有帮助"直接看 m = 0.25 行；m = 0 是 G 的更极端版。
      选法（原规则）：每个 (父档, m) 取 U 六个条件回撤中位与父档最接近的 k；该 k 落在网格端点也照报。
  7b  父档 B4 / B4X / A5（外加 G 档 B4G / B4XG 作基底）周一尾部上限 x c（c ∈ {0.8, 0.6}，周五、周四上限不动），整体 x k（同上），选法同 7a。
  7c  周一→周二 x m（m ∈ {0, 0.25, 0.5}），iwm_mon2 x r 并排到周一流最前（原 variants_r 的网格：A5 r ∈ {1,1.5,2,3,4,5,6}，B4 / C80 / B4X
      r ∈ {1,1.25,1.5,2,2.5,3}）。m = 0.25 的行 = 在 G 档之上加 r。
参照（每个候选都报）：父档（B4 / A5 / C80 / B4X）与现行默认（B4 -> B4G，B4X -> B4XG，A5 / C80 -> C80G；G 基底的参照 = 它自己）。
  报 6 条件双优个数、$25k slip 0.5 年化 / 回撤 / Calmar、年化与回撤差的中位、对默认档统一缩放前沿的回撤优势（正 = 同年化更浅）。
验收（U 版，写死；原 README 10/12 + 补缺口 8/8 缩成 U 的 5/6）
  "对父档过关" = 6 条件里双优父档 >= 5；"对默认过关" = 双优现行默认 >= 5 且对默认前沿的回撤优势中位 > 0（只加杠杆不算）。
  只对父档过关、对默认不过关 = "仅胜父档"。邻域（robust.draws 39 次）只对选出的点算。
"""
from __future__ import annotations

import sys

import numpy as np
import polars as pl

import common as C
import u2_i2_lib as L
import u2_i2_r1 as R

KS = tuple(round(0.90 + 0.05 * i, 2) for i in range(15))
MON_TUE = L.MON_TUE
DEF = {"B4": "B4G", "B4X": "B4XG", "A5": "C80G", "C80": "C80G", "B4G": "B4G", "B4XG": "B4XG", "C80G": "C80G"}


def refs_of(T):
    return [T] if DEF[T] == T else [T, DEF[T]]


def wk(T, m, k):
    w, sc, cp = L.tier(T)
    return {n: rf * (m if n in MON_TUE else 1.0) * k for n, rf in w.items()}, sc, cp


def judge(o, T):
    d = DEF[T]
    p_ok = o[f"dual_{T}"] >= 5
    if d == T:
        return "对自身过关" if p_ok else "否"
    fg = o.get(f"fgain_med_{d}")
    d_ok = o[f"dual_{d}"] >= 5 and fg is not None and fg > 0
    return "胜默认" if d_ok else ("仅胜父档" if p_ok else "否")


def summary(rows, groups, key):
    """每个 (父档, 参数) 组：选出的 k、双优个数、前沿优势、全网格里最好的几个指标。"""
    out = []
    for g in groups:
        rs = [r for r in rows if r["group"] == g]
        T = rs[0]["parent"]
        d = DEF[T]
        pm = L.summ(R.ref6(T))["med_dd"]
        pick = min(rs, key=lambda r: abs(r["med_dd"] - pm))
        best_d = max(rs, key=lambda r: (r[f"dual_{d}"], r.get(f"fgain_med_{d}") or -99))
        fgs = [(r.get(f"fgain_med_{d}"), r["k"]) for r in rs if r.get(f"fgain_med_{d}") is not None]
        bf = max(fgs) if fgs else (None, None)
        out.append(dict(group=g, parent=T, pick_k=pick["k"], pick=pick, n_dual_def_6=sum(r[f"dual_{d}"] == 6 for r in rs),
                        n_dual_def_ge5=sum(r[f"dual_{d}"] >= 5 for r in rs), best_dual_def=best_d[f"dual_{d}"], best_dual_k=best_d["k"],
                        best_fgain=bf[0], best_fgain_k=bf[1]))
    return out


def show(r, T):
    d = DEF[T]
    s = f"{r['label']:<26s} {r['cagr']:6.1%}/{r['dd']:6.1%} Cal {r['calmar']:5.2f} medDD {r['med_dd']:6.1%}"
    s += f" | 父{T} 双优{r[f'dual_{T}']}/6 dC{r[f'd_cagr_{T}'] * 100:+6.1f}pp dDD{r[f'd_dd_{T}'] * 100:+6.2f}pp"
    if d != T:
        s += f" | 默认{d} 双优{r[f'dual_{d}']}/6 dC{r[f'd_cagr_{d}'] * 100:+6.1f}pp dDD{r[f'd_dd_{d}'] * 100:+6.2f}pp"
    if r.get(f"fgain_med_{d}") is not None:
        s += f" | 对{d}前沿 {r[f'fgain_n_{d}']}/{r[f'fgain_cnt_{d}']} 中位{r[f'fgain_med_{d}']:+.2f}pp"
    return s


def run_family(item, fam, groups_fn, pickrule=True):
    """fam: [(group, parent, label, k_or_r, w, sc, cp)]"""
    rows = []
    for T in sorted({x[1] for x in fam}):
        print(R.refline(T), flush=True)
        if DEF[T] != T:
            print(R.refline(DEF[T]), flush=True)
    for g, T, lab, kk, w, sc, cp in fam:
        o = R.ev(lab, w, sc, cp, refs_of(T), fronts=(DEF[T],), do_nb=False)
        o.update(group=g, parent=T, k=kk, verdict=judge(o, T))
        rows.append(o)
    pl.DataFrame(rows).write_csv(C.OUT / f"u2_i2_g_{item}.csv")
    return rows


def finish(item, rows):
    groups = list(dict.fromkeys(r["group"] for r in rows))
    sm = summary(rows, groups, "k")
    print("\n== 选出的点（回撤中位最接近父档的 k）+ 邻域", flush=True)
    for s in sm:
        T = s["parent"]
        pk = s["pick"]
        w = None
        print(f"[{s['group']}] k={s['pick_k']}  {show(pk, T)} | {pk['verdict']}", flush=True)
    print("\n== 全网格概览（对默认档）", flush=True)
    for s in sm:
        T = s["parent"]
        print(f"[{s['group']}] 对{DEF[T]} 6/6 双优的 k 个数 {s['n_dual_def_6']}，>=5/6 的 k 个数 {s['n_dual_def_ge5']}，"
              f"最多双优 {s['best_dual_def']}/6 @k={s['best_dual_k']}；前沿优势中位最大 {s['best_fgain']} @k={s['best_fgain_k']}", flush=True)
    return sm


def nb_for(rows_pick, w_of):
    """对选出的点算邻域（$25k slip 0.5，39 次），并与父档 / 默认的邻域比。"""
    for r, (w, sc, cp), T in rows_pick:
        res = R.nb(lambda ww, c: L.run(ww, sc, c, 0.5, 25_000)[0], w, cp)
        s = R.nbsum(res)
        out = f"  邻域 [{r['label']}] Cal中位 {s['nb_cal']:.2f} dd中位 {s['nb_dd']:.1%} p10 {s['nb_dd_p10']:.1%}"
        for ref in refs_of(T):
            b = R.nbsum(res, R.refnb(ref))
            rn = R.refnb_sum(ref)
            out += f" | vs{ref}(Cal {rn['nb_cal']:.2f}, p10dd {rn['nb_dd_p10']:.1%}) 配对Cal更高{b['nb_pair_cal']:.0%} dd更浅{b['nb_pair_dd']:.0%}"
        print(out, flush=True)


def s7a():
    fam = []
    for T in ("B4", "A5", "C80", "B4X"):
        for m in (0.75, 0.5, 0.25, 0.0):
            for k in KS:
                w, sc, cp = wk(T, m, k)
                fam.append((f"{T}-M{m:.2f}", T, f"{T}-M{m:.2f}x{k:.2f}", k, w, sc, cp))
    # G 基底单独 x k 只是 m = 0.25 的行；这里另外把父档本身 x k（m = 1）作"加杠杆"对照
    for T in ("B4", "A5", "C80", "B4X"):
        for k in KS:
            w, sc, cp = wk(T, 1.0, k)
            fam.append((f"{T}-M1.00", T, f"{T}-M1.00x{k:.2f}", k, w, sc, cp))
    rows = run_family("7a", fam, None)
    sm = finish("7a", rows)
    picks = []
    for s in sm:
        T, m = s["parent"], float(s["group"].split("M")[1])
        if m == 1.0:
            continue
        picks.append((s["pick"], wk(T, m, s["pick_k"]), T))
    nb_for(picks, None)


def caps_mc(cp, c):
    return {**cp, 0: tuple(x * c for x in cp[0])}


def s7b():
    fam = []
    for T in ("B4", "B4X", "A5", "B4G", "B4XG"):
        for c in (0.8, 0.6):
            for k in KS:
                w, sc, cp = wk(T, 1.0, k)
                fam.append((f"{T}-Mc{c:.1f}", T, f"{T}-Mc{c:.1f}x{k:.2f}", k, w, sc, caps_mc(cp, c)))
    rows = run_family("7b", fam, None)
    sm = finish("7b", rows)
    picks = []
    for s in sm:
        T, c = s["parent"], float(s["group"].split("Mc")[1])
        w, sc, cp = wk(T, 1.0, s["pick_k"])
        picks.append((s["pick"], (w, sc, caps_mc(cp, c)), T))
    nb_for(picks, None)


def rgrid(T):
    return (1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 6.0) if T == "A5" else (1.0, 1.25, 1.5, 2.0, 2.5, 3.0)


def wr(T, m, r):
    S = L.S()
    w0, sc, cp = L.tier(T)
    first_mon = next(n for n in w0 if S.STREAMS[n].weekday == 0)
    w = {}
    for n, rf in w0.items():
        if n == first_mon:
            w["iwm_mon2"] = w0["iwm_mon2"] * r
        if n != "iwm_mon2":
            w[n] = rf * (m if n in MON_TUE else 1.0)
    return w, sc, cp


def s7c():
    fam = []
    for T in ("A5", "B4", "C80", "B4X"):
        for m in (0.0, 0.25, 0.5):
            for r in rgrid(T):
                w, sc, cp = wr(T, m, r)
                fam.append((f"{T}-R{m:.2f}", T, f"{T}-R{m:.2f}/{r:.2f}", r, w, sc, cp))
    rows = run_family("7c", fam, None)
    print("\n== 7c 逐网格（$25k slip 0.5）", flush=True)
    for T in ("A5", "B4", "C80", "B4X"):
        for m in (0.0, 0.25, 0.5):
            rs = [r for r in rows if r["group"] == f"{T}-R{m:.2f}"]
            print(f"[{T}-R{m:.2f}] ref 父档 {T}、默认 {DEF[T]}", flush=True)
            for r in rs:
                print("  " + show(r, T), "|", r["verdict"], flush=True)


if __name__ == "__main__":
    for it in sys.argv[1:]:
        globals()["s" + it]()
