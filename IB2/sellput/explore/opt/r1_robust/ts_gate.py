"""R1 ts-gate 脆弱性：周五流 VIX/VIX3M 门槛为什么是刀锋，以及平滑替代。只用真实期权 EOD 回测 + 单独的真实标的统计。

事先登记（看结果之前定下的候选，全部汇报）：
  hard 0.97 0.98 0.99 1.00(基线 B4) 1.01 1.02 1.03
  ramp f=clip((hi-ts)/(hi-lo),0,1)：(0.90,1.00) (0.90,1.05) (0.95,1.05) (0.85,1.05) (0.95,1.02)
  step f=1 (ts<0.95) / 0.5 (0.95<=ts<x) / 0 (其余)：x = 1.00 1.03 1.05
  邻域：所有断点同时平移 -0.04 -0.02 0 +0.02 +0.04，报 $25k slip0.5 readme 下最差 maxDD、Calmar 中位数。
  通过标准：12 条件里 >= 10 个 CAGR >= B4-5pp 且 DD >= B4-0.5pp，且邻域最差 DD 明显好于 B4。
用法：PYTHONUTF8=1 ../../../../../.venv/Scripts/python.exe -B ts_gate.py [1 2 3]
输出 out/ts_*.csv
"""
from __future__ import annotations

import sys
from dataclasses import replace
from multiprocessing import Pool

import numpy as np
import pandas as pd
import polars as pl

CAND = ([("hard", g) for g in (0.97, 0.98, 0.99, 1.00, 1.01, 1.02, 1.03)]
        + [("ramp", lo, hi) for lo, hi in ((0.90, 1.00), (0.90, 1.05), (0.95, 1.05), (0.85, 1.05), (0.95, 1.02))]
        + [("step", 0.95, x) for x in (1.00, 1.03, 1.05)])
SHIFTS = (-0.04, -0.02, 0.0, 0.02, 0.04)
BASE = ("hard", 1.00)
KEYCOND = (25_000, 0.5, "readme")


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


def run_spec(sp, capital, slip, basis):
    """lib.trades 的复制：周五流 w 乘 f(ts@t0)，f=0 的跳过；其余与 lib.run 一致。"""
    from lib import CAL, SPOT, Gates, S, _trades, metrics, tail, tier_defs
    from final import _sig
    sig = _sig()
    defs, weights = tier_defs("B4")
    g = Gates(vix_max=30, ts_max=None, fomc=True, basis=basis)
    tr, sym = [], {}
    for name, w in weights.items():
        d = defs[name]
        sym[name] = d["sym"]
        for x in _trades(d["sym"], d["wd"], d["H"], d["delta"], d["width"], d["tp"], slip, g):
            f = fval(sp, sig[x.t0]["ts"]) if d["wd"] == 4 else 1.0
            if f <= 0:
                continue
            tr.append(replace(x, info={"w": w / 0.1 * f, "stream": name}))
    eq, done, cut = tail.portfolio_tail(tr, CAL, 0.1, capital, SPOT, sym, S.tail_scen("B4"), S.TAIL_CAP["B4"])
    eq = eq.with_columns(pl.col("equity") / capital)
    return eq, done, cut, metrics(eq)


def job(a):
    sp, capital, slip, basis = a
    _, done, cut, m = run_spec(sp, capital, slip, basis)
    return dict(spec=label(sp), kind=sp[0], capital=capital, slip=slip, basis=basis, cuts=int(cut), n=len(done),
                cagr=m["cagr"], dd=m["dd"], calmar=m["calmar"], rep=m["REP"], rep_dd=m["REP_dd"])


# ---------------------------------------------------------------- task 1
def task1():
    from datetime import timedelta
    from lib import OFF, OUT, SPOT, Gates, b4, tier_defs
    from final import _sig
    sig = _sig()
    defs, _ = tier_defs("B4")
    runs = {}
    for tag, ts_max in (("gate", 1.0), ("nogate", None)):
        eq, done, cuts = b4(0.5, 25_000, Gates(vix_max=30, ts_max=ts_max, fomc=True, basis="readme"))
        e = eq.to_pandas().set_index("date")["equity"]
        e.index = [pd.Timestamp(d).date() for d in e.index]
        prev = e.shift(1).fillna(1.0)
        pnl = {}
        for tr, u in done:
            if defs[tr.info["stream"]]["wd"] != 4:
                continue
            pnl[tr.t0] = pnl.get(tr.t0, 0.0) + u * float(np.sum(tr.pnl)) / 25_000 / float(prev[tr.t0])
        runs[tag] = (e, pnl, done)
    iw = sorted(SPOT["IWM"])
    pos = {d: i for i, d in enumerate(iw)}
    rows = []
    for d, s in sorted(sig.items()):
        if d.weekday() != 4 or d not in pos or d < min(runs["gate"][0].index) or d > max(runs["gate"][0].index):
            continue
        ts, vix = s["ts"], s["vix"]
        if ts is None or vix is None or vix > 30 or not (0.85 <= ts <= 1.15):
            continue
        i = pos[d]
        r = lambda k: (SPOT["IWM"][iw[i + k]] / SPOT["IWM"][d] - 1) if i + k < len(iw) else None
        rows.append(dict(date=d, ts=ts, vix=vix, iwm_fri_mon=r(1), iwm_fri_tue=r(2),
                         pnl_gate=runs["gate"][1].get(d, 0.0), pnl_nogate=runs["nogate"][1].get(d, 0.0)))
    df = pl.DataFrame(rows).with_columns((pl.col("pnl_nogate") - pl.col("pnl_gate")).alias("incr_nogate"))
    df.write_csv(OUT / "ts_task1_fridays.csv")
    with pl.Config(tbl_rows=200, tbl_width_chars=200):
        print("== task1: Fridays VIX<=30 ts in [0.85,1.15], P&L % of equity at entry")
        print(df.with_columns(pl.col(c).round(4) for c in ("ts", "vix", "iwm_fri_mon", "iwm_fri_tue", "pnl_gate", "pnl_nogate", "incr_nogate")))
    # 回撤区间归因（无门槛）
    for tag in ("gate", "nogate"):
        e = runs[tag][0]
        dd = e / e.cummax() - 1
        tdate = dd.idxmin()
        pdate = e[:tdate].idxmax()
        print(f"[{tag}] maxDD {dd.min():.4f} peak {pdate} -> trough {tdate}")
        big = sorted(((d, p) for d, p in runs[tag][1].items() if pdate <= d <= tdate), key=lambda x: x[1])[:6]
        print("  worst Friday-stream entries inside episode:", [(str(d), round(p, 4), round(sig[d]["ts"], 3)) for d, p in big])
    allf = sorted(((p, d) for d, p in runs["nogate"][1].items()))[:8]
    print("[nogate] worst 8 Friday days:", [(str(d), round(p, 4), round(sig[d]["ts"], 3) if sig[d]["ts"] else None) for p, d in allf])
    allw = sorted(((p, d) for d, p in runs["gate"][1].items()))[:5]
    print("[gate] worst 5 Friday days:", [(str(d), round(p, 4), round(sig[d]["ts"], 3)) for p, d in allw])
    ep = []
    for tag in ("gate", "nogate"):
        e = runs[tag][0]
        dd = e / e.cummax() - 1
        ep.append(dict(run=tag, maxdd=float(dd.min()), trough=dd.idxmin(), peak=e[:dd.idxmin()].idxmax()))
    pl.DataFrame(ep).write_csv(OUT / "ts_task1_dd_episode.csv")


# ---------------------------------------------------------------- task 2
def task2():
    from datetime import timedelta
    from lib import OFF, OUT
    ld = lambda s: {r["date"]: float(r["close"]) for r in OFF.yf_daily(s).iter_rows(named=True)}
    iwm, vix, v3 = ld("IWM"), ld("^VIX"), ld("^VIX3M")
    dates = sorted(iwm)
    rows = []
    for i, d in enumerate(dates[:-1]):
        if d.weekday() != 4 or d not in vix or d not in v3:
            continue
        n = dates[i + 1]
        if (n - d).days != 3:               # 只要正常周末（Fri -> Mon）
            continue
        if vix[d] > 30:
            continue
        rows.append(dict(date=d, ts=vix[d] / v3[d], ret=iwm[n] / iwm[d] - 1))
    df = pl.DataFrame(rows)
    edges = [("<0.85", -9, 0.85), ("0.85-0.90", 0.85, 0.90), ("0.90-0.95", 0.90, 0.95), ("0.95-1.00", 0.95, 1.00),
             ("1.00-1.05", 1.00, 1.05), (">=1.05", 1.05, 99)]
    out = []
    for nm, lo, hi in edges:
        x = df.filter((pl.col("ts") >= lo) & (pl.col("ts") < hi))["ret"].to_numpy()
        out.append(dict(bucket=nm, n=len(x), mean_pct=x.mean() * 100, sd_pct=x.std(ddof=1) * 100,
                        p_drop2=(x <= -0.02).mean() * 100, p_drop3=(x <= -0.03).mean() * 100,
                        n_drop2=int((x <= -0.02).sum()), n_drop3=int((x <= -0.03).sum()), worst_pct=x.min() * 100))
    for nm, lo, hi in (("<1.00", -9, 1.0), (">=1.00", 1.0, 99)):
        x = df.filter((pl.col("ts") >= lo) & (pl.col("ts") < hi))["ret"].to_numpy()
        out.append(dict(bucket=nm, n=len(x), mean_pct=x.mean() * 100, sd_pct=x.std(ddof=1) * 100,
                        p_drop2=(x <= -0.02).mean() * 100, p_drop3=(x <= -0.03).mean() * 100,
                        n_drop2=int((x <= -0.02).sum()), n_drop3=int((x <= -0.03).sum()), worst_pct=x.min() * 100))
    o = pl.DataFrame(out)
    o.write_csv(OUT / "ts_task2_longhist.csv")
    print(f"== task2: IWM Fri->Mon, VIX<=30, {df['date'].min()} .. {df['date'].max()}, {df.height} weekends")
    with pl.Config(tbl_rows=50, tbl_width_chars=200):
        print(o.with_columns(pl.col(c).round(2) for c in o.columns if c not in ("bucket", "n", "n_drop2", "n_drop3")))
    # 同一数据在 2023-06 之后（样本内）
    s = df.filter(pl.col("date") >= __import__("datetime").date(2023, 6, 1))
    print("sample-period weekends:", s.height)


# ---------------------------------------------------------------- task 3
def task3():
    from lib import CAPITALS, OUT, SLIPS
    cond = [(c, s, b) for c in CAPITALS for s in SLIPS for b in ("readme", "patched")]
    jobs, seen = [], set()

    def add(sp, c, s, b):
        k = (sp, c, s, b)
        if k not in seen:
            seen.add(k)
            jobs.append(k)

    for sp in CAND:
        for c, s, b in cond:
            add(sp, c, s, b)
        for d in SHIFTS:
            add(shifted(sp, d), *KEYCOND)
    print(f"task3: {len(jobs)} unique runs, conditions {cond}", flush=True)
    with Pool(8) as pool:
        rows = list(pool.imap(job, jobs, chunksize=2))
    df = pl.DataFrame(rows)
    df.write_csv(OUT / "ts_task3_runs.csv")
    summarize(df, cond)


def summarize(df, cond):
    from lib import OUT
    key = df.filter((pl.col("capital") == KEYCOND[0]) & (pl.col("slip") == KEYCOND[1]) & (pl.col("basis") == KEYCOND[2]))
    base = df.filter(pl.col("spec") == label(BASE)).select("capital", "slip", "basis", pl.col("cagr").alias("b_cagr"),
                                                            pl.col("dd").alias("b_dd"), pl.col("calmar").alias("b_calmar"),
                                                            pl.col("rep").alias("b_rep"))
    rows = []
    for sp in CAND:
        L = label(sp)
        x = df.filter(pl.col("spec") == L).join(base, on=["capital", "slip", "basis"])
        x = x.with_columns((pl.col("cagr") - pl.col("b_cagr")).alias("dc"), (pl.col("dd") - pl.col("b_dd")).alias("ddd"),
                           (pl.col("calmar") - pl.col("b_calmar")).alias("dcal"), (pl.col("rep") - pl.col("b_rep")).alias("drep"))
        ok = ((x["dc"] >= -0.05) & (x["ddd"] >= -0.005)).sum()
        nb = [key.filter(pl.col("spec") == label(shifted(sp, d))).row(0, named=True) for d in SHIFTS]
        k0 = x.filter((pl.col("capital") == KEYCOND[0]) & (pl.col("slip") == KEYCOND[1]) & (pl.col("basis") == KEYCOND[2])).row(0, named=True)
        rows.append(dict(spec=L, n_ok=int(ok), med_dcagr_pp=float(x["dc"].median()) * 100, med_ddd_pp=float(x["ddd"].median()) * 100,
                         med_dcalmar=float(x["dcal"].median()), med_drep_pp=float(x["drep"].median()) * 100,
                         cagr25=k0["cagr"], dd25=k0["dd"], calmar25=k0["calmar"], rep25=k0["rep"],
                         nb_worst_dd=min(r["dd"] for r in nb), nb_med_calmar=float(np.median([r["calmar"] for r in nb])),
                         nb_min_cagr=min(r["cagr"] for r in nb), nb_dds=" ".join(f"{r['dd']*100:.1f}" for r in nb)))
    s = pl.DataFrame(rows)
    s.write_csv(OUT / "ts_task3_summary.csv")
    with pl.Config(tbl_rows=50, tbl_width_chars=250, tbl_cols=20):
        print(s.with_columns(pl.col(c).round(3) for c in s.columns if c not in ("spec", "n_ok", "nb_dds")))


def main():
    from lib import OUT
    OUT.mkdir(exist_ok=True)
    secs = sys.argv[1:] or ["1", "2", "3"]
    for s in secs:
        globals()[f"task{s}"]()


if __name__ == "__main__":
    main()
