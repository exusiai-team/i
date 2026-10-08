"""U 口径重测 试错表三行里只在逐笔 / 信号层的部分：新周末标的 IBIT / RUTW（406 行）、多收益源里的 M2 / M5（402 行）。

RUTW（multi_engine_research/w_weekend.py t4 的同日配对池 out/w_RUTW_t4_pool.pkl，真实 EOD 成交）：
  U 的差别 = FOMC 用补全日历（周一→周三窗口剔除含 2023-06-14 的单），IWM 持有到期的单按 IBKR 规则扣 MIN_0.25% 的短腿买回成本
  （RUTW 现金结算，零成本）。两项都只动 IWM 一侧，且只会让 IWM 变差，所以是对 RUTW 最有利的修正。报每 1 美元风险均值、逐笔 Sharpe、最差、
  RUTW − IWM 的配对差与 t（原 T5 门槛：两个窗口、两档 slip 下 RUTW 的均值与 Sharpe 都高于 IWM）。
IBIT（out/w_IBIT_trades_<slip>.pkl）：多头跨式 / 多头 put 没有短腿，U 不改它们；空头 put 价差在 U 下只会多扣到期成本（单调变差）。
  这里重算周末 / 平日四种结构的每 1 美元风险均值，并报 U 下最差周末（B4G / B4XG 都是 2025-02-28 → 03-03）IBIT 多头结构的损益。
M2（m2_diag.py）：纯 ETF 价格的配对残差信号诊断，与期权口径无关；云端重跑，对照 out/m2_diag.json。
M5：真实 SPY EOD 链（2023-06 → 2026-09）上 20 日实现方差 > 1.25 × 约 30 天平值隐含方差的日子数与段数，以及它们落在 U 下 B4G 前 3 段回撤
  的哪一侧（之前 / 之内 / 之后）。
输出 out/u2_w.json。用法：python -B u2_w.py
"""
from __future__ import annotations

import json
import pickle
import subprocess
import sys
from datetime import date

import numpy as np
import polars as pl

import common as C
import expiry_rule as ER
import u2_i2_lib as X

ME = C.HERE.parent / "multi_engine_research"
FOMC_0614 = date(2023, 6, 14)


def stats(r):
    r = np.asarray(r)
    return dict(n=len(r), mean=float(r.mean()), sharpe=float(r.mean() / r.std(ddof=1)), worst=float(r.min()))


def rutw():
    pool = pickle.loads((ME / "out" / "w_RUTW_t4_pool.pkl").read_bytes())
    out = {}
    for (slip, name), per in pool.items():
        rr, ri = [], []
        for t, d in sorted(per.items()):
            x, y = d["RUTW"], d["IWM"]
            if name.startswith("mon_wed") and t < FOMC_0614 <= y.legs[0].exp:
                continue
            ci = 0.0
            if y.exit == "expiry":
                ks, kl = sorted((l.strike for l in y.legs), reverse=True)
                ci = ER.min_cost("IWM", y.legs[0].exp, ks, kl, slip, 0.0025, "min")[0]
            rr.append(x.total / x.risk)
            ri.append((y.total - ci) / y.risk)
        dr = np.array(rr) - np.array(ri)
        out[f"{slip}|{name}"] = dict(RUTW=stats(rr), IWM=stats(ri), diff_mean=float(dr.mean()),
                                     diff_t=float(dr.mean() / dr.std(ddof=1) * np.sqrt(len(dr))))
        print(slip, name, json.dumps(out[f"{slip}|{name}"], ensure_ascii=False), flush=True)
    out["T5_gate"] = all(out[k]["RUTW"]["mean"] > out[k]["IWM"]["mean"] and out[k]["RUTW"]["sharpe"] > out[k]["IWM"]["sharpe"]
                         for k in out)
    return out


def ibit():
    out = {}
    for slip in (0.5, 1.0):
        T = pickle.loads((ME / "out" / f"w_IBIT_trades_{slip}.pkl").read_bytes())
        for kind in ("weekend", "weekday"):
            for s in ("long_straddle", "long_put_0.2", "long_put_0.3", "short_spread_20_4"):
                xs = [x for x in T if x.info["kind"] == kind and x.info["struct"] == s]
                if xs:
                    out[f"{slip}|{kind}|{s}"] = stats([x.total / x.risk for x in xs])
        wk = [x for x in T if x.t0 == date(2025, 2, 28) and x.info["struct"] in ("long_straddle", "long_put_0.2", "long_put_0.3")]
        out[f"{slip}|2025-02-28"] = {x.info["struct"]: float(x.total / x.risk) for x in wk}
    return out


def m2():
    f = ME / "out" / "m2_diag.json"
    old = f.read_text(encoding="utf-8")
    r = subprocess.run([sys.executable, "-B", "m2_diag.py"], cwd=ME, capture_output=True, text=True)
    new = f.read_text(encoding="utf-8")
    return dict(exit=r.returncode, identical_to_committed=(old == new), result=json.loads(new), stderr=r.stderr[-500:])


def m5():
    q = (pl.scan_parquet(C.OPT / "_enriched" / "SPY_dte50.parquet").filter(pl.col("right") == "P")
         .select("date", "expiration", "strike", "F", "iv").collect())
    q = q.with_columns(dte=(pl.col("expiration") - pl.col("date")).dt.total_days(), dist=(pl.col("strike") / pl.col("F") - 1).abs())
    q = q.filter((pl.col("dte") >= 20) & (pl.col("dte") <= 45) & pl.col("iv").is_not_null() & (pl.col("iv") > 0))
    q = q.with_columns(dd=(pl.col("dte") - 30).abs()).sort("date", "dd", "dist")
    atm = q.group_by("date", maintain_order=True).first().select("date", "iv")
    d = C.yf_daily("SPY")
    ds, cl = d["date"].to_list(), d["close"].to_numpy()
    lr = np.diff(np.log(cl), prepend=np.nan)
    rv = {ds[i]: float(np.std(lr[i - 19:i + 1], ddof=1) * np.sqrt(252)) for i in range(21, len(ds))}
    hits = sorted(t for t, iv in zip(atm["date"].to_list(), atm["iv"].to_list())
                  if t in rv and date(2023, 6, 1) <= t <= date(2026, 9, 23) and rv[t] ** 2 > 1.25 * iv ** 2)
    segs, last = [], None
    for t in hits:
        if last is None or (t - last).days > 5:
            segs.append([t, t])
        else:
            segs[-1][1] = t
        last = t
    # U 下 B4G 的前 3 段回撤（峰 → 谷）
    w, sc, cp = X.tier("B4G")
    eq = X.run(w, sc, cp, 0.5, 25_000)[0]
    v, dts = eq["equity"].to_numpy(), eq["date"].to_list()
    eps, used = [], np.zeros(len(v), bool)
    for _ in range(3):
        dd = np.where(used, 0, v / np.maximum.accumulate(v) - 1)
        j = int(np.argmin(dd))
        i = int(np.argmax(v[:j + 1])) if j > 0 else 0
        eps.append((dts[i], dts[j], float(dd[j])))
        used[i:j + 1] = True
    rel = []
    for a, b in segs:
        where = [("内" if p <= a <= tr or p <= b <= tr else ("前" if b < p else "后")) + f"{p}→{tr}" for p, tr, _ in eps]
        rel.append(dict(seg=f"{a}→{b}", vs_eps=where))
    return dict(days=len(hits), segments=len(segs), segs=[f"{a}→{b}" for a, b in segs], b4g_eps=[(str(a), str(b), x) for a, b, x in eps],
                rel=rel)


def main():
    res = dict(rutw=rutw(), ibit=ibit(), m2=m2(), m5=m5())
    (C.OUT / "u2_w.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("ibit", "m5")}, ensure_ascii=False, indent=1, default=str))
    print("M2", json.dumps(res["m2"], ensure_ascii=False)[:2000])


if __name__ == "__main__":
    main()
