"""u2_i2 B 部分公共层：在 u2_i2_lib 之上加"纯杠杆前沿 + 判定"，供 u2_i2_b_*.py 复用（不改 u2_i2_lib）。

前沿（与 R2 各脚本的 B4s / As 同义）：基准档权重与尾部上限一起 × k'（纯杠杆；无上限的档只乘权重）。
  u2_i2_lib.front(cap_scale=True) 在 k' > 1 时不放宽上限，前沿会被自己的上限卡住、偏容易；这里 k' > 1 也同乘上限，是更难的那条。
判定（R2 事先定的规则按 6 个条件缩放）：对参照"年化更高且回撤不深" ≥ 5/6，且对参照前沿的回撤优势在 6 个条件里全为正
（前沿范围外算不出的条件单列 n_off，不算正也不算负）。
"""
from __future__ import annotations

import json
import sys
import time
from datetime import date

import numpy as np

import common as C
import u2_i2_lib as X

sys.path.insert(0, str(C.OPT / "r1_robust"))

CONDS = X.CONDS
KS = [round(0.40 + 0.05 * i, 2) for i in range(37)]            # 0.40 … 2.20
MON_TUE = X.MON_TUE
_FR: dict = {}
_BASE: dict = {}


def scale_caps(caps, k):
    if caps is None:
        return None
    return {wd: tuple(c * k for c in v) for wd, v in caps.items()} if isinstance(caps, dict) else tuple(c * k for c in caps)


def front_pl(w, scen, caps, ks=KS, **kw):
    """{条件: [(cagr, dd)]}：w × k'、caps × k'（纯杠杆）。"""
    out = {c: [] for c in CONDS}
    for k in ks:
        wk = {n: v * k for n, v in w.items()}
        cp = scale_caps(caps, k)
        for c in CONDS:
            m = X.metrics(X.run(wk, scen, cp, c[0], c[1], **kw)[0])
            out[c].append((m["cagr"], m["dd"]))
    return out


def base(name):
    """档位 name 的 6 条件指标与纯杠杆前沿（进程内缓存 + out/u2_i2_bfront_<name>.pkl 磁盘缓存，档位定义变了要手动删）。"""
    if name not in _BASE:
        import pickle
        p = C.OUT / f"u2_i2_bfront_{name}.pkl"
        w, sc, cp = X.tier(name)
        if p.exists():
            _BASE[name], _FR[name] = pickle.loads(p.read_bytes())
        else:
            _BASE[name] = X.tier6(name)
            _FR[name] = front_pl(w, sc, cp)
            p.write_bytes(pickle.dumps((_BASE[name], _FR[name])))
    return _BASE[name], _FR[name]


def judge(rows, refs: dict) -> dict:
    """refs = {参照名: 档位名}。返回 {参照名: 汇总}，含 dual / 前沿优势个数。"""
    out = {}
    for lab, t in refs.items():
        b, fr = base(t)
        s = X.summ(rows, b)
        g = X.front_gain(rows, fr)
        v = [x for x in g if x is not None]
        s.update(n_gain=sum(x > 0 for x in v), n_valid=len(v), n_off=len(g) - len(v),
                 min_gain=min(v) if v else float("nan"), med_gain=float(np.median(v)) if v else float("nan"))
        out[lab] = s
    return out


def line(s: dict) -> str:
    return (f"{s['cagr']:.1%}/{s['dd']:.1%} Cal {s['calmar']:.1f} | 双优 {s['dual']}/6 "
            f"ΔCAGR中位 {s['d_cagr'] * 100:+.1f}pp ΔDD中位 {s['d_dd'] * 100:+.2f}pp | 前沿优势>0 {s['n_gain']}/{s['n_valid']}(范围外{s['n_off']}) "
            f"min {s['min_gain']:+.2f} med {s['med_gain']:+.2f}pp")


def passes(s: dict) -> bool:
    return s["dual"] >= 5 and s["n_off"] == 0 and s["n_gain"] == 6


def report(label: str, rows, refs: dict, fh=None, csv=None) -> dict:
    j = judge(rows, refs)
    for lab, s in j.items():
        txt = f"{label:34s} vs {lab:5s} {line(s)}  {'PASS' if passes(s) else '-'}"
        print(txt, flush=True)
        if fh:
            fh.write(txt + "\n")
            fh.flush()
        if csv is not None:
            csv.append(dict(cand=label, ref=lab, **{k: v for k, v in s.items()}))
    return j


def write_csv(rows: list, path):
    import polars as pl
    pl.DataFrame(rows).write_csv(path)


def ledger_worst(w, scen, caps, eval_scen, **kw):
    """6 个条件下，周一 / 周五开仓日、新单下完后账本在 eval_scen 各情景（IWM 跌幅, SPY 跌幅）的内在价值 / 定仓权益的历史最坏值
    （取 6 条件里最差；正数 = 亏损占权益比例）。返回 {0: [...], 4: [...]}。"""
    import numpy as np
    out = {0: [0.0] * len(eval_scen), 4: [0.0] * len(eval_scen)}
    sp = X.spot()
    for slip, cap in CONDS:
        eq, done, sym = X.run(w, scen, caps, slip, cap, **kw)
        v = eq["equity"].to_numpy() * cap
        prev = dict(zip(X.lib().CAL, np.concatenate([[cap], v[:-1]])))
        for wd in (0, 4):
            by, live = {}, []
            for tr, u in done:
                by.setdefault(tr.t0, []).append((tr, u))
            for t_ in X.lib().CAL:
                live = [(tr, u) for tr, u in live if tr.dates[-1] > t_]
                if t_ in by:
                    live += by[t_]
                    if t_.weekday() != wd:
                        continue
                    sh = [{"IWM": sp["IWM"][t_] * (1 - di), "SPY": sp["SPY"][t_] * (1 - ds), "RUTW": sp["RUTW"][t_] * (1 - di)}
                          for di, ds in eval_scen]
                    for j, x in enumerate(sh):
                        val = sum(u * X.tail().unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym[tr.info["stream"]]])
                                  for tr, u in live)
                        out[wd][j] = max(out[wd][j], -val / prev[t_])
    return out


def cpi_days():
    return frozenset(date.fromisoformat(x) for x in open(C.HERE / "cpi_dates.csv", encoding="utf-8").read().split()[1:])


def head(label, rows):
    m = X.at(rows)
    print(f"[{label}] $25k slip0.5: {m['cagr']:.1%}/{m['dd']:.1%} Cal {m['calmar']:.1f}", flush=True)


def t():
    return time.time()
