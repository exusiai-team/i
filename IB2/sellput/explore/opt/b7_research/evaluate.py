"""候选 × 12 条件（资金 3 × slip 2 × 原/补丁日历 2）× B4/B4X，与 baseline.json 逐条件配对，并按计划的两条晋级通道判定。

candidate = 对 Offline 的一个原地改动（例如换掉 gen_trades_cached）；改动前 Offline 与 baseline.py 完全一致。
输出写 out/cand_<label>.json 与 out/cand_<label>.csv。不改现有文件、不联网。
"""
from __future__ import annotations

import csv
import json
import statistics as st
import sys
from pathlib import Path

import polars as pl

HERE = Path(__file__).resolve().parent
OPT = HERE.parent
sys.path[:0] = [str(OPT / "b2_gate_research"), str(OPT), str(HERE)]
import gate_lib as gl  # noqa: E402
import baseline as B  # noqa: E402

OUT = HERE / "out"
KEYS = ("cagr", "dd", "sharpe", "worst_m", "REP", "REP_dd", "peak_util", "cuts", "trades")


def run_rows(off, tier, trades_of=None, portfolio=None, portfolio_kw=lambda slip: {}):
    """trades_of(tier, basis, slip) → 交易表（缺省 baseline.replay）；portfolio 缺省 tail.portfolio_tail。"""
    import strategy as S
    import tail
    from g17_verify import sharpe_full
    portfolio = portfolio or tail.portfolio_tail
    calendar = off.calendar()
    sym = {n: S.STREAMS[n].sym for n in S.STREAMS}
    spot = {s: {r["date"]: float(r["close"]) for r in off.yf_daily(s).iter_rows(named=True)} for s in ("IWM", "SPY")}
    rows = []
    for basis in B.BASES:
        for slip in gl.SLIPS:
            trades = (trades_of or (lambda t, b, s: B.replay(off, t, b, s, calendar, spot, sym)))(tier, basis, slip)
            for capital in gl.CAPITALS:
                eq, done, cuts = portfolio(trades, calendar, gl.RISK_FRAC, capital, spot, sym,
                                           S.tail_scen(tier), S.TAIL_CAP[tier], **portfolio_kw(slip))
                scaled = eq.with_columns(pl.col("equity") / capital)
                r = off.report(scaled)
                rows.append({"tier": tier, "basis": basis, "slip": slip, "capital": capital,
                             "cagr": float(r["cagr"]), "dd": float(r["dd"]), "sharpe": float(sharpe_full(scaled)),
                             "worst_m": float(r["worst_m"]), "REP": float(r["REP"]), "REP_dd": float(r["REP_dd"]),
                             "peak_util": float(eq["util"].max()), "cuts": int(cuts), "trades": len(done)})
    return rows


def baseline_rows():
    data = json.loads((OUT / "baseline.json").read_text(encoding="utf-8"))
    return {(r["tier"], r["basis"], r["slip"], r["capital"]): r for r in data["results"]}


def compare(rows, base):
    """按计划口径：双优通道 / 收益回撤比通道。返回每档的判定摘要。"""
    out = {}
    for tier in B.TIERS:
        pairs = [(r, base[(r["tier"], r["basis"], r["slip"], r["capital"])]) for r in rows if r["tier"] == tier]
        n = len(pairs)
        cal = lambda x: x["cagr"] / -x["dd"]
        d_cagr = [(a["cagr"] - b["cagr"]) * 100 for a, b in pairs]          # 百分点
        d_dd = [(-a["dd"] - -b["dd"]) * 100 for a, b in pairs]              # 回撤绝对值增加的百分点（负 = 回撤更浅）
        d_cal = [cal(a) / cal(b) - 1 for a, b in pairs]
        dual_ok = sum(1 for c, d in zip(d_cagr, d_dd) if c >= -1e-9 and d <= 1e-9)
        cal_ok = sum(1 for x in d_cal if x > 1e-9)
        out[tier] = {
            "conditions": n,
            "median_dcagr_pp": st.median(d_cagr), "median_ddd_pp": st.median(d_dd), "median_dcalmar": st.median(d_cal),
            "dual_ok": dual_ok, "calmar_improved": cal_ok,
            "dual_pass": dual_ok >= 10 and (st.median(d_cagr) >= 10 or -st.median(d_dd) >= 2),
            # 收益回撤比通道另需优于缩放前沿；此处只判前半，前沿对照晋级后再做
            "calmar_pass_pre_frontier": cal_ok >= 10 and st.median(d_cal) >= 0.15,
            "trade_count_diff": [a["trades"] - b["trades"] for a, b in pairs],
        }
    return out


def evaluate(label, prepare, notes=None, **kw):
    off = gl.Offline()
    import strategy as S
    prepare(off)
    rows = []
    for tier in B.TIERS:
        rows += run_rows(off, tier, **kw)
    base = baseline_rows()
    verdict = compare(rows, base)
    OUT.mkdir(exist_ok=True)
    (OUT / f"cand_{label}.json").write_text(json.dumps({"label": label, "notes": notes, "verdict": verdict, "rows": rows},
                                                       ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    with (OUT / f"cand_{label}.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return rows, verdict
