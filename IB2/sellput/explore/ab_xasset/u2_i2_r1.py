"""u2_i2 ROW 4（R1 稳健性审计的被否候选）在唯一口径 U 上重测：4c 整体 x0.9/x1.1、4b 尾部预算按比例分摊、
4a 平滑期限结构门槛、4d 其他行权价阶梯形状、4e 阶梯不加细网格上限。只读本地真实 EOD 缓存，单进程。

用法：python -B u2_i2_r1.py <4c|4b|4a|4d|4e>   输出 out/u2_i2_r1_<item>.csv，日志 logs/u2_i2_r1_<item>.log

方法：每个候选在 6 个条件（slip {0.5,1.0} x $25k/$100k/$1M）上与参照档逐条件比较（双优 = 年化更高且回撤不深），
再做邻域（robust.draws 39 次，$25k slip 0.5，权重 ±10% / 上限 ±5%，随机数按流名固定，候选与参照同一组）
与统一缩放前沿（base 档 k=0.5..1.8 的 (年化, 回撤) 曲线；同年化下回撤浅为正）。
候选基底：B4 / B4G（B4XG 在 4c / 4b / 4d 里也测）。参照 = 候选自己的基底档 + 当前默认（B4 族 -> B4G，B4X 族 -> B4XG）。

预先登记（看结果前写死）
  4c  B4 / B4G / B4XG 的权重整体 x0.9、x1.1，尾部情景与上限不变（原 candidates.py 的 B4x0.9/1.1）。
  4b  同三档，尾部预算由"先到先得"改为当天新单共同比例 s 缩放（prorata.py 的做法，张数仍按 floor 取整，RUTW 补位 0.1 张）。
  4a  ts_gate.py 的 15 个规则（hard 0.97..1.03 共 7、ramp 5、step 3；笔记说"20 个"，脚本里实为 15 个规则 + 每个 5 个平移）
      对 B4 / B4G / B4XG 的全部周五开仓（含 RUTW 补位）乘 f(VIX/VIX3M)；平移 ±0.02 / ±0.04 看 $25k slip 0.5 的最差回撤。
  4d  形状（均相对 B4L 的 1:2:1 阶梯）：只改 iwm_fri1_w4 的 L2(1:2:1 0.15/0.20/0.25Δ)、L3(0.20/0.25Δ 各半)、L4(0.15/0.20Δ 各半)、
      L7(宽 2%/4%/8% 各 1/3)；同时改 iwm_fri1_w4 与 iwm_mon2 的 S1(=B4L)、S3b(0.20/0.25Δ)、S4b(0.15/0.20Δ)。
      B4 / B4G 用 B4L 的细网格情景与上限，B4XG 用 B4X 自己的情景与 95% 上限。
  4e  B4L 的阶梯权重（B4、B4G 两个基底）配 (i) B4L 官方细网格上限、(ii) B4 的 11 个粗情景上限（原被否版）、
      (iii) 细网格 + 由 B4 的 U 账本重算的上限（u_chain.caps_from）。另做 tail_grid.py 的逐跌幅账本对比（B4 / B4G 作参照）。
验收（U 版，写死）
  晋级（替换基底）：6/6 条件双优于基底，且邻域 Calmar 中位高于基底。（原：点上 12/12 双优，或 Calmar 中位 +15% 且胜过前沿）
  可选档（B4L 先例）：邻域 Calmar 中位 >= 基底 x1.03，邻域回撤 10% 分位不深于基底 0.2pp 以上，6 条件年化差中位 >= -5pp，
    且（可算时）对基底统一缩放前沿的回撤优势中位 > 0；只加杠杆（年化升、回撤深、不比前沿好）不算。
  4a 专用（ts_gate.py 原规则）：6 条件里 >= 5 个"年化 >= 基底-5pp 且回撤 >= 基底-0.5pp"，且平移 ±0.04 内最差回撤比基底浅 >= 2pp。
  4c 专用：邻域 Calmar 中位高于基底才算改进方向。
  4b 专用：点上回撤与邻域回撤中位都不深于基底且邻域 Calmar 更高才算改进。
"""
from __future__ import annotations

import math
import sys
from dataclasses import replace
from functools import lru_cache

import numpy as np
import polars as pl

import common as C
import u2_i2_lib as L
import unified as U

FAM = {"B4": "B4G", "B4G": "B4G", "B4XG": "B4XG", "B4X": "B4XG", "C80G": "C80G"}
NDRAW = 40


# ---------------------------------------------------------------- 参照缓存
@lru_cache(maxsize=None)
def ref6(name):
    return L.tier6(name)


@lru_cache(maxsize=None)
def refnb(name):
    w, sc, cp = L.tier(name)
    return nb(lambda ww, c: L.run(ww, sc, c, 0.5, 25_000)[0], w, cp)


@lru_cache(maxsize=None)
def refront(name):
    w, sc, cp = L.tier(name)
    return L.front(w, sc, cp)


def nb(fn, weights, caps, n=NDRAW):
    """邻域：返回 39 个抽样的指标列表。fn(w, caps_scaled) -> eq。"""
    import robust
    return [L.metrics(fn(w, robust.scale_caps(caps, k))) for w, k in robust.draws(weights, n)[1:]]


def nbsum(res, ref=None):
    a = lambda k: np.array([m[k] for m in res])  # noqa: E731
    o = dict(nb_cal=float(np.median(a("calmar"))), nb_cal_p10=float(np.quantile(a("calmar"), 0.1)),
             nb_dd=float(np.median(a("dd"))), nb_dd_p10=float(np.quantile(a("dd"), 0.1)), nb_cagr=float(np.median(a("cagr"))))
    if ref is not None:
        o["nb_pair_cal"] = float(np.mean(a("calmar") > np.array([m["calmar"] for m in ref])))
        o["nb_pair_dd"] = float(np.mean(a("dd") >= np.array([m["dd"] for m in ref])))
    return o


def verdict(o, base, deflt=None):
    """按文档字符串的 U 版验收（通用）。o 里要有 dual_<base>、nb_cal_<base>…"""
    b = base
    fg = o.get(f"fgain_med_{b}")
    if o[f"dual_{b}"] == 6 and o["nb_cal"] > o[f"nbref_cal_{b}"]:
        return "晋级"
    ok = (o["nb_cal"] >= o[f"nbref_cal_{b}"] * 1.03 and o["nb_dd_p10"] >= o[f"nbref_dd_p10_{b}"] - 0.002
          and o[f"d_cagr_{b}"] >= -0.05 and (fg is None or fg > 0))
    return "可选档" if ok else "否"


def ev(label, w, sc, cp, refs, fronts=(), runfn=None, do_nb=True, **kw):
    """一个候选的全部报数。refs = 参照档名列表（第一个 = 基底）。runfn(w, sc, cp, slip, cap) -> eq 可换账户引擎。"""
    rf = runfn or (lambda ww, s, c, slip, cap: L.run(ww, s, c, slip, cap, **kw)[0])
    rows = L.run6(lambda slip, cap: rf(w, sc, cp, slip, cap))
    o = dict(label=label, **L.summ(rows))
    for r in refs:
        s = L.summ(rows, ref6(r))
        o.update({f"dual_{r}": s["dual"], f"calhi_{r}": s["cal_hi"], f"d_cagr_{r}": s["d_cagr"], f"d_dd_{r}": s["d_dd"]})
    for fr in fronts:
        g = [x for x in L.front_gain(rows, refront(fr)) if x is not None]
        o[f"fgain_n_{fr}"] = sum(x > 0 for x in g)
        o[f"fgain_cnt_{fr}"] = len(g)
        o[f"fgain_med_{fr}"] = float(np.median(g)) if g else None
    if do_nb:
        res = nb(lambda ww, c: rf(ww, sc, c, 0.5, 25_000), w, cp)
        o.update(nbsum(res))
        for r in refs:
            o[f"nbref_cal_{r}"] = refnb_sum(r)["nb_cal"]
            o[f"nbref_dd_p10_{r}"] = refnb_sum(r)["nb_dd_p10"]
            b = nbsum(res, refnb(r))
            o[f"pair_cal_{r}"], o[f"pair_dd_{r}"] = b["nb_pair_cal"], b["nb_pair_dd"]
    return o


@lru_cache(maxsize=None)
def refnb_sum(name):
    return nbsum(refnb(name))


def line(o, refs):
    s = f"{o['label']:<34s} {o['cagr']:6.1%}/{o['dd']:6.1%} Cal {o['calmar']:5.2f} medDD {o['med_dd']:6.1%}"
    for r in refs:
        s += f" | vs{r} 双优{o[f'dual_{r}']}/6 dC {o[f'd_cagr_{r}'] * 100:+6.1f}pp dDD {o[f'd_dd_{r}'] * 100:+5.2f}pp"
        if o.get(f"fgain_med_{r}") is not None:
            s += f" 前沿{o[f'fgain_n_{r}']}/{o[f'fgain_cnt_{r}']} 中位{o[f'fgain_med_{r}']:+.2f}pp"
    if "nb_cal" in o:
        s += f" | nb Cal {o['nb_cal']:.2f} dd中位 {o['nb_dd']:.1%} p10 {o['nb_dd_p10']:.1%}"
        s += " ".join(f" 配对{r}:Cal{o[f'pair_cal_{r}']:.0%}/dd{o[f'pair_dd_{r}']:.0%}" for r in refs)
    return s


def refline(name):
    r = ref6(name)
    o = dict(label=f"[ref {name}]", **L.summ(r))
    s = f"{o['label']:<34s} {o['cagr']:6.1%}/{o['dd']:6.1%} Cal {o['calmar']:5.2f} medDD {o['med_dd']:6.1%}"
    n = refnb_sum(name)
    return s + f" | nb Cal {n['nb_cal']:.2f} dd中位 {n['nb_dd']:.1%} p10 {n['nb_dd_p10']:.1%}"


def save(rows, item):
    pl.DataFrame(rows).write_csv(C.OUT / f"u2_i2_r1_{item}.csv")


def refs_for(base):
    """参照档：基底、B4（原笔记的比较对象）、当前默认。去重、基底在前。"""
    out = [base]
    for x in ("B4", FAM[base]):
        if x not in out:
            out.append(x)
    return out


# ---------------------------------------------------------------- 4c
def s4c():
    rows = []
    for base in ("B4", "B4G", "B4XG"):
        w, sc, cp = L.tier(base)
        refs = refs_for(base)
        print(refline(base), flush=True)
        for k in (0.9, 1.1):
            o = ev(f"{base} x{k}", {n: v * k for n, v in w.items()}, sc, cp, refs, fronts=())
            o["base"], o["verdict"] = base, ("改进方向" if o["nb_cal"] > o[f"nbref_cal_{base}"] else "否")
            rows.append(o)
            print(line(o, refs), "|", o["verdict"], flush=True)
    save(rows, "4c")


# ---------------------------------------------------------------- 4b 按比例分摊的账户引擎
def port_pr(trades, sym_of, scen, caps, capital, cal=None, lot=None, max_util=1.0):
    """u2_i2_lib.port 的复制：有上限的日子，先按权重/额度算出每笔想要的张数，再取共同比例 s 使各情景不超上限（prorata.py）。"""
    T = L.tail()
    cal = cal or L.lib().CAL
    lot = U.LOT if lot is None else lot
    sp = L.spot()
    by_t0 = {}
    for tr in trades:
        by_t0.setdefault(tr.t0, []).append(tr)
    eq = float(capital)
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
        day_caps = caps.get(t.weekday()) if isinstance(caps, dict) else caps
        want, uw = [], used
        for tr in todays:
            q = lot.get(sym_of[tr.info["stream"]], 1.0)
            u = math.floor(0.1 * tr.info["w"] * eq / tr.risk / q + 1e-9) * q
            room = max_util * eq - uw
            if u * tr.risk > room:
                u = math.floor(room / tr.risk / q + 1e-9) * q
            u = max(u, 0.0)
            want.append((tr, u))
            uw += u * tr.risk
        if day_caps is not None and todays:
            sh = [{"IWM": sp["IWM"][t] * (1 - di), "SPY": sp["SPY"][t] * (1 - ds), "RUTW": sp["RUTW"][t] * (1 - di),
                   "QQQ": sp["QQQ"].get(t, sp["SPY"][t]) * (1 - L.QQQ_BETA * ds)} for di, ds in scen]
            pay = lambda tr, x: T.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym_of[tr.info["stream"]]])  # noqa: E731
            book = [sum(u * pay(tr, x) for tr, u, _ in open_pos) for x in sh]
            new = [sum(u * pay(tr, x) for tr, u in want) for x in sh]
            s = 1.0
            for b, n, c in zip(book, new, day_caps):
                if n < 0:
                    s = min(s, max((c * eq + b) / -n, 0.0))
            if s < 1.0:
                want = [(tr, math.floor(u * s / lot.get(sym_of[tr.info["stream"]], 1.0) + 1e-9) * lot.get(sym_of[tr.info["stream"]], 1.0))
                        for tr, u in want]
        for tr, u in want:
            if u <= 0:
                continue
            day_pnl += u * tr.pnl[0]
            used += u * tr.risk
            done.append((tr, u))
            if len(tr.dates) > 1:
                open_pos.append((tr, u, 1))
        eq += day_pnl
        rows.append((t, eq))
    df = pl.DataFrame(rows, orient="row", schema=[("date", pl.Date), ("equity", pl.Float64)])
    return df.with_columns(pl.col("equity") / capital), done


def run_pr(w, sc, cp, slip, cap):
    tr, sym = L.build(w, slip)
    return port_pr(tr, sym, sc, cp, cap)[0]


def s4b():
    rows = []
    # 自检：不设上限时与 L.port 逐位相同
    w, sc, cp = L.tier("B4G")
    a = run_pr(w, (), None, 0.5, 25_000)["equity"].to_numpy()
    b = L.run(w, (), None, 0.5, 25_000)[0]["equity"].to_numpy()
    print("prorata selfcheck (no caps) maxdiff", float(np.max(np.abs(a - b))), flush=True)
    for base in ("B4", "B4G", "B4XG"):
        w, sc, cp = L.tier(base)
        refs = refs_for(base)
        print(refline(base), flush=True)
        o = ev(f"{base}-prorata", w, sc, cp, refs, fronts=(base,), runfn=run_pr)
        b = base
        o["base"] = base
        o["verdict"] = ("改进" if (o[f"d_dd_{b}"] >= 0 and o["nb_dd"] >= refnb_sum(b)["nb_dd"] - 1e-9
                                 and o["nb_cal"] > refnb_sum(b)["nb_cal"]) else "否")
        rows.append(o)
        print(line(o, refs), "|", o["verdict"], flush=True)
    save(rows, "4b")


# ---------------------------------------------------------------- 4a
HARD = [("hard", g) for g in (0.97, 0.98, 0.99, 1.00, 1.01, 1.02, 1.03)]
CAND = (HARD + [("ramp", lo, hi) for lo, hi in ((0.90, 1.00), (0.90, 1.05), (0.95, 1.05), (0.85, 1.05), (0.95, 1.02))]
        + [("step", 0.95, x) for x in (1.00, 1.03, 1.05)])
SHIFTS = (-0.04, -0.02, 0.0, 0.02, 0.04)


def label(sp):
    return sp[0] + "_" + "_".join(f"{v:.2f}" for v in sp[1:])


def shifted(sp, d):
    return (sp[0],) + tuple(round(v + d, 4) for v in sp[1:])


def fval(sp, ts):
    if ts is None:
        return 0.0
    k = sp[0]
    if k == "hard":
        return 1.0 if ts < sp[1] else 0.0
    if k == "ramp":
        lo, hi = sp[1], sp[2]
        return float(min(1.0, max(0.0, (hi - ts) / (hi - lo))))
    a, x = sp[1], sp[2]
    return 1.0 if ts < a else (0.5 if ts < x else 0.0)


def run_gate(sp, w, sc, cp, slip, cap):
    from final import _sig
    sig = _sig()
    g = L.lib().Gates(basis="patched", ts_max=None)
    fm = {}

    def f(tr):
        if tr.t0.weekday() != 4:
            return 1.0
        if tr.t0 not in fm:
            fm[tr.t0] = fval(sp, sig[tr.t0]["ts"] if tr.t0 in sig else None)
        return fm[tr.t0]

    return L.run(w, sc, cp, slip, cap, gates=g, trade_filter=lambda tr: f(tr) > 0,
                 tr_map=lambda tr: replace(tr, info={**tr.info, "w": tr.info["w"] * f(tr)}))[0]


def s4a():
    rows = []
    for base in ("B4", "B4G", "B4XG"):
        w, sc, cp = L.tier(base)
        refs = refs_for(base)
        print(refline(base), flush=True)
        # 自检：hard 1.00 与基底一致
        e1 = run_gate(("hard", 1.0), w, sc, cp, 0.5, 25_000)["equity"].to_numpy()
        e0 = L.run(w, sc, cp, 0.5, 25_000)[0]["equity"].to_numpy()
        print("hard1.00 selfcheck maxdiff", float(np.max(np.abs(e1 - e0))), flush=True)
        b_sh = [L.metrics(run_gate(shifted(("hard", 1.0), d), w, sc, cp, 0.5, 25_000)) for d in SHIFTS]
        b_worst = min(m["dd"] for m in b_sh)
        for sp in CAND:
            fn = lambda ww, s, c, slip, cap, sp=sp: run_gate(sp, ww, s, c, slip, cap)  # noqa: E731
            o = ev(f"{base}|{label(sp)}", w, sc, cp, refs, fronts=(base,), runfn=fn)
            rws = L.run6(lambda slip, cap: fn(w, sc, cp, slip, cap))
            b6 = ref6(base)
            o["n_ok"] = sum(a["cagr"] >= b["cagr"] - 0.05 and a["dd"] >= b["dd"] - 0.005 for a, b in zip(rws, b6))
            sh = [L.metrics(run_gate(shifted(sp, d), w, sc, cp, 0.5, 25_000)) for d in SHIFTS]
            o["sh_worst_dd"] = min(m["dd"] for m in sh)
            o["sh_dds"] = " ".join(f"{m['dd'] * 100:.1f}" for m in sh)
            o["sh_med_cal"] = float(np.median([m["calmar"] for m in sh]))
            o["base_sh_worst_dd"] = b_worst
            o["base_sh_dds"] = " ".join(f"{m['dd'] * 100:.1f}" for m in b_sh)
            o["base"], o["spec"] = base, label(sp)
            o["verdict"] = "通过" if (o["n_ok"] >= 5 and o["sh_worst_dd"] >= b_worst + 0.02) else "否"
            rows.append(o)
            print(line(o, refs[:2]), f"| n_ok {o['n_ok']}/6 平移DD {o['sh_dds']} (基底 {o['base_sh_dds']}) | {o['verdict']}", flush=True)
    save(rows, "4a")


# ---------------------------------------------------------------- 阶梯构造（4d / 4e）
def find_stream(name, key, val):
    """基于流 name 改 key（delta / width）为 val；已有同参数的流就复用，没有就登记。返回流名。"""
    S = L.S()
    s = S.STREAMS[name]
    if getattr(s, key) == val:
        return name
    t = replace(s, **{key: val})
    for n, x in S.STREAMS.items():
        if (x.sym, x.weekday, x.h, x.delta, x.width, x.tp) == (t.sym, t.weekday, t.h, t.delta, t.width, t.tp):
            return n
    nm = f"{name}@{key[0]}{val}"
    L.register(nm, t.sym, t.weekday, t.h, t.delta, t.width, t.tp)
    return nm


def ladder_w(w, name, parts):
    """parts = [(key, val, share)]，在 name 的位置按顺序展开。"""
    out = {}
    for n, v in w.items():
        if n != name:
            out[n] = v
            continue
        for key, val, share in parts:
            out[find_stream(name, key, val)] = v * share
    return out


L121 = [("delta", 0.15, .25), ("delta", 0.20, .5), ("delta", 0.25, .25)]
L3P = [("delta", 0.20, .5), ("delta", 0.25, .5)]
L4P = [("delta", 0.15, .5), ("delta", 0.20, .5)]
L7P = [("width", 0.02, 1 / 3), ("width", 0.04, 1 / 3), ("width", 0.08, 1 / 3)]


def shapes():
    return {
        "L2 fri1w4 d15/20/25 1:2:1": [("iwm_fri1_w4", L121)],
        "L3 fri1w4 d20/25": [("iwm_fri1_w4", L3P)],
        "L4 fri1w4 d15/20": [("iwm_fri1_w4", L4P)],
        "L7 fri1w4 w2/4/8": [("iwm_fri1_w4", L7P)],
        "S1 both d15/20/25 1:2:1 (=B4L)": [("iwm_fri1_w4", L121), ("iwm_mon2", L121)],
        "S3b both d20/25": [("iwm_fri1_w4", L3P), ("iwm_mon2", L3P)],
        "S4b both d15/20": [("iwm_fri1_w4", L4P), ("iwm_mon2", L4P)],
    }


def apply_shape(w, spec):
    for name, parts in spec:
        w = ladder_w(w, name, parts)
    return w


def nstreams_check(w):
    """每条流在面板里真有成交（面板缺 cell 会静默为空）。"""
    tr, _ = L.build(w, 0.5)
    cnt = {}
    for x in tr:
        cnt[x.info["stream"]] = cnt.get(x.info["stream"], 0) + 1
    miss = [n for n in w if w[n] > 0 and not any(k == n or k.startswith(n + "~") for k in cnt)]
    assert not miss, f"面板无成交的流 {miss}"
    return cnt


def s4d():
    rows = []
    B4L_sc, B4L_cp = L.S().tail_scen("B4L"), L.S().TAIL_CAP["B4L"]
    # 自检：我的阶梯构造 S1 on B4 与 strategy 的 B4L 等价
    wL = apply_shape(L.tier("B4")[0], shapes()["S1 both d15/20/25 1:2:1 (=B4L)"])
    mine = L.metrics(L.run(wL, B4L_sc, B4L_cp, 0.5, 25_000)[0])
    off = L.metrics(L.run(*L.tier("B4L"), 0.5, 25_000)[0])
    print("S1 vs 官方 B4L selfcheck", mine["cagr"], off["cagr"], mine["dd"], off["dd"], flush=True)
    for base in ("B4", "B4G", "B4XG"):
        w0, sc0, cp0 = L.tier(base)
        sc, cp = (B4L_sc, B4L_cp) if base != "B4XG" else (sc0, cp0)
        refs = refs_for(base)
        print(refline(base), flush=True)
        o0 = None
        for nm, spec in shapes().items():
            w = apply_shape(w0, spec)
            nstreams_check(w)
            o = ev(f"{base}|{nm}", w, sc, cp, refs, fronts=(base,))
            o["base"], o["shape"] = base, nm
            o["verdict"] = verdict(o, base)
            rows.append(o)
            print(line(o, refs), "|", o["verdict"], flush=True)
    # 相对 B4L 阶梯（S1）的比较：把 B4 / B4G 的 S1 当参照档报每个形状的配对
    save(rows, "4d")


# ---------------------------------------------------------------- 4e
SCx = ([(f"a_same_{x:.3f}", x, x) for x in [round(0.005 * i, 4) for i in range(1, 25)]]
       + [(f"b_half_{x:.3f}", x, x / 2) for x in [round(0.005 * i, 4) for i in range(1, 25)]]
       + [(f"c_iwm1_spy{s:.2f}", 0.01, s) for s in (0.02, 0.03, 0.04)])
SCEN_FINE_GRID = tuple((a, b) for _, a, b in SCx)


def derived_caps(w, sc, cp, bscen):
    """由 w 在 (sc, cp) 下的 U 账本（6 个条件）算出 bscen 上的周五 / 周一最坏账本 -> 上限（向上取到 1bp，同 u_chain.caps_from）。"""
    import u_chain as UC

    class P:
        map = staticmethod(lambda f, xs: list(map(f, xs)))

    return UC.caps_from(P, w, sc, cp, bscen)


def ledger_worst(w, sc, cp, cap):
    import u_readme as UR
    eq, done, sym = L.run(w, sc, cp, 0.5, cap)
    v = eq["equity"].to_numpy() * cap
    prev = dict(zip(L.lib().CAL, np.concatenate([[cap], v[:-1]])))
    return {wd: UR.book_worst(done, L.lib().CAL, U.spot(), sym, SCEN_FINE_GRID, prev, wd) for wd in (4, 0)}


def s4e():
    rows = []
    S = L.S()
    fine_sc, fine_cp = S.tail_scen("B4L"), S.TAIL_CAP["B4L"]
    sh1 = shapes()["S1 both d15/20/25 1:2:1 (=B4L)"]
    cfgs = {}
    for base in ("B4", "B4G"):
        w0, sc0, cp0 = L.tier(base)
        wl = apply_shape(w0, sh1)
        nstreams_check(wl)
        dcp = derived_caps(w0, sc0, cp0, fine_sc)
        cfgs[base] = {
            f"{base}+ladder fine(B4L caps)": (wl, fine_sc, fine_cp),
            f"{base}+ladder coarse(B4 11 scen)": (wl, sc0, cp0),
            f"{base}+ladder fine(U-derived caps from {base})": (wl, fine_sc, dcp),
        }
        print(base, "U-derived fine caps wd0[:6]", dcp[0][:6], "vs B4L", fine_cp[0][:6], flush=True)
        print(base, "U-derived fine caps wd4[:6]", dcp[4][:6], "vs B4L", fine_cp[4][:6], flush=True)
    for base in ("B4", "B4G"):
        w0, sc0, cp0 = L.tier(base)
        refs = refs_for(base)
        print(refline(base), flush=True)
        for nm, (w, sc, cp) in cfgs[base].items():
            o = ev(nm, w, sc, cp, refs, fronts=(base,))
            o["base"], o["cfg"] = base, nm
            o["verdict"] = verdict(o, base)
            rows.append(o)
            print(line(o, refs), "|", o["verdict"], flush=True)
    save(rows, "4e")
    # 逐跌幅账本对比（tail_grid.py）：候选比基底深的情景（> 0.5pp）
    tg = []
    for base in ("B4", "B4G"):
        w0, sc0, cp0 = L.tier(base)
        for cap in (25_000, 100_000, 1_000_000):
            ref = ledger_worst(w0, sc0, cp0, cap)
            for nm, (w, sc, cp) in cfgs[base].items():
                cw = ledger_worst(w, sc, cp, cap)
                for g, wd in (("weekend", 4), ("monday", 0)):
                    ex = [(ref[wd][j] - cw[wd][j]) * 100 for j in range(len(SCx))]   # >0: 候选更深 (pp，账本为负数)
                    deeper = [(SCx[j][0], round(e, 2)) for j, e in enumerate(ex) if e > 0.5]
                    mx = max(range(len(ex)), key=lambda j: ex[j])
                    tg.append(dict(base=base, cap=cap, cfg=nm, group=g, n_deeper=len(deeper), max_excess_pp=ex[mx], at=SCx[mx][0]))
                    print(f"  [账本] {nm:<46s} ${cap:>9,} {g:8s} 比{base}深>0.5pp: {len(deeper)} 个 最大 {ex[mx]:.2f}pp @ {SCx[mx][0]}", flush=True)
    pl.DataFrame(tg).write_csv(C.OUT / "u2_i2_r1_4e_tail.csv")


if __name__ == "__main__":
    for it in sys.argv[1:]:
        globals()["s" + it]()
