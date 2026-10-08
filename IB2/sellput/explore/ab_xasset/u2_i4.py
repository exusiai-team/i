"""U 口径重测 试错表 R2 行与跨标的行的剩余项：5a 按市值计的尾部预算（B4N）、5b 按邻域选权重（B4R）、5e A / C 的填充流、
6d 按 σ 定宽度 / 按跨标的改 Δ。只读本地真实 EOD 缓存；工具 u2_i2_lib（账户循环与 U 逐位相同）+ u2_i2_bcommon（纯杠杆前沿、判定）。

判定（R2 的"10/12 双优 + 前沿 12/12"按 U 的 6 个条件缩放，与 u2_i2_b_* 相同）：对参照"年化更高且回撤不深"≥ 5/6，
且对参照档位纯杠杆前沿（权重与尾部上限一起 × k'，k' 0.40–2.20）的回撤优势 6/6 为正。参照 = 当年的父档 + U 下的现行默认。

预先登记（看结果前写死，均沿用原研究的定义）
  5a  B4N(k)：尾部预算的情景值 = 到期内在价值 + 价差当前负债（r2_net 口径，从当前权益算起的真实盈亏）；上限 = 父档在同一 net 口径、
      U 的 6 个条件下周五 / 周一的最坏账本（向上取到 1bp）。父档 B4 与 B4G；k ∈ {0.90, 0.92, …, 1.40}。选法：双优个数最多、并列取前沿最小优势最大。
      另报 k = 1 时 net 口径多开 / 少开的订单数（r2_net diag 的口径）。
  5b  B4R：坐标搜索，目标 J = 40 次邻域（robust.draws，权重 ±10%、上限 ±5%）IS（P0 + DEV）Calmar 中位、$25k 与 $1M（slip 0.5）平均；
      每轮试每条流 × {0.75, 0.9, 1.1, 1.3}、rf < 0.05 的流删掉、整体 × {0.9, 1.1}，收增益最大的一步，增益 < 1% 或 4 轮停。
      起点 B4 与 B4G（各自的情景与上限）。终点对起点按判定规则比，另报邻域 Calmar 与 REP。
  5e  A × k + 填充流（rf 0.10 排最后），填充流 ∈ {iwm_fri2（= A5 的结构）、iwm_fri1_w4、iwm_mon1_w4、iwm_mon2、spy_fri1_w、spy_fri5}，
      k ∈ {0.86, 0.88, …, 1.00}；情景与上限 = A5 的 34 个细网格（A 自己的最坏账本）。参照 A（前沿 = A 统一缩放）、A5、C80G。
      选法（r2_afill）：每个填充流取对 A 双优最多、并列取前沿最小优势最大的 k。
      C / C80G 加 iwm_fri2：C × k + iwm_fri2 0.10、C80G × k + iwm_fri2 0.10，上限 = 父档自己在 U 下 11 个情景的最坏账本；k ∈ {0.80, …, 1.10}。
  6d  (i) 按 σ 定宽度：IWM 流（含 RUTW 补位）每个开仓日从 {2%, 4%, 8%} 里选离 c·σ_t 最近的宽度，σ_t = VIX_t/100 × √(h/252)
      （IWM 的周末 / 隔夜按 h 个交易日），c 取使样本中位宽度等于原宽度的值（每条流各自定 c）；权重、情景、上限不动。
      (ii) 按跨标的改 Δ：IWM 流的 0.20Δ 全换成 0.15Δ 或 0.25Δ（同宽度、同权重），情景与上限不动。
      档位 B4G / B4XG / C80G / B4；参照同档。
输出 out/u2_i4_<item>.csv、logs/u2_i4_<item>.log。用法：python -B u2_i4.py <5a|5b|5e|6d>
"""
from __future__ import annotations

import json
import math
import sys
from bisect import bisect_right
from multiprocessing import Pool

import numpy as np
import polars as pl

import common as C
import u2_i2_bcommon as B
import u2_i2_lib as X
import unified as U

sys.path.insert(0, str(C.OPT / "r1_robust"))

CONDS = X.CONDS
LOG = None


def P(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    if LOG:
        LOG.write(s + "\n")
        LOG.flush()


def legs(tr):
    return [(l.strike, l.qty) for l in tr.legs]


def worst_book(done, sym, scen, eq, cap, net: bool):
    """周五 / 周一开仓日新单下完后，账本在 scen 下的价值 / 定仓权益的最小值（负 = 亏损）。net = 加旧仓与新单的当前负债。"""
    T = X.tail()
    sp = X.spot()
    cal = X.lib().CAL
    v = eq["equity"].to_numpy() * cap
    prev = dict(zip(cal, np.concatenate([[cap], v[:-1]])))
    by, live = {}, []
    for tr, u in done:
        by.setdefault(tr.t0, []).append((tr, u))
    out = {0: [0.0] * len(scen), 4: [0.0] * len(scen)}
    for t in cal:
        live = [(tr, u) for tr, u in live if tr.dates[-1] > t]
        if t not in by:
            continue
        live += by[t]
        wd = t.weekday()
        if wd not in out:
            continue
        sh = [{"IWM": sp["IWM"][t] * (1 - di), "SPY": sp["SPY"][t] * (1 - ds), "RUTW": sp["RUTW"][t] * (1 - di)} for di, ds in scen]
        ks = [bisect_right(tr.dates, t) for tr, _ in live]
        for j, x in enumerate(sh):
            val = sum(u * (T.unit_payoff(legs(tr), x[sym[tr.info["stream"]]]) + (X.net_v(tr, k) if net else 0.0))
                      for (tr, u), k in zip(live, ks))
            out[wd][j] = min(out[wd][j], val / prev[t])
    return out


def caps_from(ws: list) -> dict:
    return {wd: tuple(float(math.floor(-min(x[wd][j] for x in ws) * 1e4) / 1e4 + 1e-4) for j in range(len(ws[0][wd]))) for wd in (0, 4)}


def pick(csv: list, fam: str, ref: str) -> dict:
    d = [r for r in csv if r["cand"].startswith(fam + "(") and r["ref"] == ref]
    return max(d, key=lambda r: (r["dual"], r["min_gain"] if r["min_gain"] == r["min_gain"] else -99.0))


# ---------------------------------------------------------------- 5a
def _w5a(a):
    w, scen, caps, (slip, cap) = a
    eq, done, sym = X.run(w, scen, caps, slip, cap)
    return worst_book(done, sym, scen, eq, cap, True)


def s5a():
    S = X.S()
    csv = []
    refs = {"B4": "B4", "B4G": "B4G"}
    ks = [round(0.90 + 0.02 * i, 2) for i in range(26)]
    for base in ("B4", "B4G"):
        w0, scen, caps0 = X.tier(base)
        with Pool(3) as pool:
            ws = pool.map(_w5a, [(w0, scen, caps0, c) for c in CONDS])
        ncaps = caps_from(ws)
        P(f"[{base}] net 口径最坏账本上限 周五 {ncaps[4]}")
        P(f"[{base}]                   周一 {ncaps[0]}")
        P(f"[{base}] 原（内在价值）上限   周五 {caps0[4]}")
        P(f"[{base}]                   周一 {caps0[0]}")
        e1, d1, _ = X.run(w0, scen, caps0, 0.5, 25_000)
        e2, d2, _ = X.run(w0, scen, ncaps, 0.5, 25_000, tail_kind="net")
        u1 = {(tr.t0, tr.info["stream"]): u for tr, u in d1}
        u2 = {(tr.t0, tr.info["stream"]): u for tr, u in d2}
        keys = set(u1) | set(u2)
        more = sum(u2.get(k, 0) > u1.get(k, 0) + 1e-9 for k in keys)
        less = sum(u2.get(k, 0) < u1.get(k, 0) - 1e-9 for k in keys)
        P(f"[{base}] k=1 $25k slip0.5：net 口径多开 {more} 单、少开 {less} 单（共 {len(keys)}）")
        for k in ks:
            w = {n: v * k for n, v in w0.items()}
            rows = X.run6(lambda s, c: X.run(w, scen, ncaps, s, c, tail_kind="net")[0])
            B.report(f"{base}N(k={k:.2f})", rows, refs, LOG, csv)
        for ref in ("B4", "B4G"):
            b = pick(csv, f"{base}N", ref)
            P(f"选法 {base}N 对 {ref}: {b['cand']} {b['cagr']:.1%}/{b['dd']:.1%} 双优 {b['dual']}/6 前沿正 {b['n_gain']}/{b['n_valid']} "
              f"min {b['min_gain']:+.2f}pp  {'PASS' if B.passes(b) else '-'}")
    B.write_csv(csv, C.OUT / "u2_i4_5a.csv")


# ---------------------------------------------------------------- 5b
_CTX = {}


def _j(a):
    import robust
    label, w, k_only = a
    scen, caps = _CTX["scen"], _CTX["caps"]
    out = []
    for cap in (25_000, 1_000_000):
        v = []
        for wi, kc in robust.draws(w, 41)[1:]:
            m = X.metrics(X.run(wi, scen, robust.scale_caps(caps, kc), 0.5, cap)[0])
            v.append(m["IS"] / -m["IS_dd"] if m["IS_dd"] < 0 else np.nan)
        out.append(float(np.nanmedian(v)))
    return label, w, float(np.mean(out))


def _init5b(base):
    w, sc, cp = X.tier(base)
    _CTX.update(scen=sc, caps=cp)


def moves(w):
    ms = []
    for n in w:
        for m in (0.75, 0.9, 1.1, 1.3):
            ms.append((f"{n}x{m}", {**w, n: w[n] * m}, False))
        if w[n] < 0.05:
            ms.append((f"{n}->0", {k: v for k, v in w.items() if k != n}, False))
    for g in (0.9, 1.1):
        ms.append((f"global x{g}", {k: v * g for k, v in w.items()}, False))
    return ms


def s5b():
    import robust
    csv = []
    res = {}
    for base in ("B4", "B4G"):
        w0, scen, caps = X.tier(base)
        with Pool(3, initializer=_init5b, initargs=(base,)) as pool:
            _, _, j0 = pool.map(_j, [("start", w0, False)])[0]
            w, j, steps = dict(w0), j0, []
            P(f"[{base}] 起点 J = {j0:.4f}")
            for sweep in range(4):
                out = pool.map(_j, moves(w))
                lab, wb, jb = max(out, key=lambda r: r[2])
                P(f"[{base}] 第 {sweep + 1} 轮 最好 {lab} J = {jb:.4f}（{jb / j - 1:+.2%}）")
                if jb / j - 1 < 0.01:
                    break
                w, j = wb, jb
                steps.append(lab)
        P(f"[{base}] 收的步：{steps or '无'}；J {j0:.4f} → {j:.4f}")
        res[base] = dict(steps=steps, weights=w, J0=j0, J=j)
        if steps:
            rows = X.run6(lambda s, c: X.run(w, scen, caps, s, c)[0])
            B.report(f"{base}R", rows, {base: base, "B4G": "B4G"}, LOG, csv)
            nb0, nb1 = X.nb_cal(w0, scen, caps), X.nb_cal(w, scen, caps)
            P(f"[{base}] 邻域 Calmar 中位 {nb0['nb_cal']:.2f} → {nb1['nb_cal']:.2f}，回撤中位 {nb0['nb_dd']:.1%} → {nb1['nb_dd']:.1%}；"
              f"$25k REP {X.at(B.base(base)[0])['REP']:.1%} → {X.at(rows)['REP']:.1%}")
    (C.OUT / "u2_i4_5b.json").write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
    if csv:
        B.write_csv(csv, C.OUT / "u2_i4_5b.csv")


# ---------------------------------------------------------------- 5e
FILLERS = ("iwm_fri2", "iwm_fri1_w4", "iwm_mon1_w4", "iwm_mon2", "spy_fri1_w", "spy_fri5")


def filler_name(f, w):
    if f not in w:
        return f
    d = X.lib().stream_def(f)
    X.register(f + "_f", d["sym"], d["wd"], d["H"], d["delta"], d["width"], d["tp"])
    return f + "_f"


def _w5e(a):
    w, scen, caps, (slip, cap) = a
    eq, done, sym = X.run(w, scen, caps, slip, cap)
    return worst_book(done, sym, scen, eq, cap, False)


def s5e():
    S = X.S()
    csv = []
    scen, caps = S.tail_scen("A5"), S.TAIL_CAP["A5"]
    refs = {"A": "A", "A5": "A5", "C80G": "C80G"}
    for f in FILLERS:
        for k in [round(0.86 + 0.02 * i, 2) for i in range(8)]:
            w = {n: v * k for n, v in S.TIERS["A"].items()}
            w[filler_name(f, w)] = 0.10
            rows = X.run6(lambda s, c: X.run(w, scen, caps, s, c)[0])
            B.report(f"A+{f}(k={k:.2f})", rows, refs, LOG, csv)
        for ref in ("A", "A5"):
            b = pick(csv, f"A+{f}", ref)
            P(f"选法 A+{f} 对 {ref}: {b['cand']} {b['cagr']:.1%}/{b['dd']:.1%} 双优 {b['dual']}/6 前沿正 {b['n_gain']}/{b['n_valid']}"
              f"（范围外 {b['n_off']}） min {b['min_gain']:+.2f}pp  {'PASS' if B.passes(b) else '-'}")
    for base in ("C", "C80G"):
        w0, sc, _ = X.tier(base)
        with Pool(3) as pool:
            ws = pool.map(_w5e, [(w0, sc, None, c) for c in CONDS])
        cp = caps_from(ws)
        P(f"[{base}] 自己的 U 最坏账本上限 周五 {cp[4]} 周一 {cp[0]}")
        for k in [round(0.80 + 0.02 * i, 2) for i in range(16)]:
            w = {n: v * k for n, v in w0.items()}
            w["iwm_fri2"] = 0.10
            rows = X.run6(lambda s, c: X.run(w, sc, cp, s, c)[0])
            B.report(f"{base}+iwm_fri2(k={k:.2f})", rows, {base: base, "C80G": "C80G"}, LOG, csv)
        for ref in (base, "C80G"):
            b = pick(csv, f"{base}+iwm_fri2", ref)
            P(f"选法 {base}+iwm_fri2 对 {ref}: {b['cand']} {b['cagr']:.1%}/{b['dd']:.1%} 双优 {b['dual']}/6 前沿正 {b['n_gain']}/{b['n_valid']}"
              f"（范围外 {b['n_off']}） min {b['min_gain']:+.2f}pp  {'PASS' if B.passes(b) else '-'}")
    B.write_csv(csv, C.OUT / "u2_i4_5e.csv")


# ---------------------------------------------------------------- 6d
def vix():
    d = C.yf_daily("^VIX")
    return dict(zip(d["date"].to_list(), d["close"].to_list()))


def s6d():
    S = X.S()
    L = X.lib()
    vx = vix()
    csv = []
    for tier in ("B4G", "B4XG", "C80G", "B4"):
        w0, scen, caps = X.tier(tier)
        iwm = [n for n in w0 if L.stream_def(n)["sym"] == "IWM"]
        # (i) 按 σ 定宽度：每条 IWM 流登记 2% / 4% / 8% 三个宽度版本，按开仓日挑一个
        w1, choose = {}, {}
        for n, rf in w0.items():
            if n not in iwm:
                w1[n] = rf
                continue
            d = L.stream_def(n)
            sig = {t: vx[t] / 100 * math.sqrt(d["H"] / 252) for t in vx}
            c = d["width"] / float(np.median([sig[t] for t in L.CAL if t.weekday() == d["wd"] and t in sig]))
            for wd_ in (0.02, 0.04, 0.08):
                nm = f"{n}~w{int(wd_ * 100)}"
                X.register(nm, "IWM", d["wd"], d["H"], d["delta"], wd_, d["tp"])
                w1[nm] = rf
            choose[n] = (c, sig)

        def keep(tr, choose=choose):
            st = tr.info["stream"].replace("~rutw", "")
            if "~w" not in st:
                return True
            base, wtag = st.split("~w")
            c, sig = choose[base]
            s_ = sig.get(tr.t0)
            if s_ is None:
                return wtag == str(int(L.stream_def(base)["width"] * 100))
            tgt = c * s_
            best = min((0.02, 0.04, 0.08), key=lambda x: abs(x - tgt))
            return int(wtag) == int(best * 100)

        rows = X.run6(lambda s, cc: X.run(w1, scen, caps, s, cc, trade_filter=keep)[0])
        B.report(f"{tier} σ宽度", rows, {tier: tier}, LOG, csv)
        # (ii) 改 Δ
        for dl in (0.15, 0.25):
            w2 = {}
            for n, rf in w0.items():
                d = L.stream_def(n)
                if n in iwm and abs(d["delta"] - 0.20) < 1e-9:
                    nm = f"{n}~d{int(dl * 100)}"
                    X.register(nm, "IWM", d["wd"], d["H"], dl, d["width"], d["tp"])
                    w2[nm] = rf
                else:
                    w2[n] = rf
            rows = X.run6(lambda s, cc: X.run(w2, scen, caps, s, cc)[0])
            B.report(f"{tier} IWM Δ{dl:.2f}", rows, {tier: tier}, LOG, csv)
    B.write_csv(csv, C.OUT / "u2_i4_6d.csv")


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.set_start_method("spawn")  # Linux 默认 fork 会继承 polars 线程池，子进程第一次并行调用就卡死；spawn 与原 Windows 环境一致
    it = sys.argv[1]
    LOG = open(C.HERE / "logs" / f"u2_i4_{it}.log", "w", encoding="utf-8")
    globals()["s" + it]()
