"""M2 ETF 残差回归：信号 / 总回报诊断（计划 §2.5：借券资料不足时只做诊断，不是候选、不进组合）。

规则按 registry 草案（计划 §4）：日 t 收盘用过去 252 日对数收益回归 A 对 B（带截距）得 beta，beta ∉ [0.5, 2] 不开新仓；
x = log(adj_A) − beta·log(adj_B)（近 60 日，含 t），z = (x_t − mean)/std。|z| ≥ 阈值 → 次日开盘买便宜侧、卖贵侧，
名义 1 : |beta|，gross = 模块权益；持仓用入场 beta 与滚动 60 日重算 z，|z| ≤ 0.5、|z| ≥ 4 或满 10 个交易日 → 下一开盘平。
小数份额、复权价（含分红，空头照付），开盘价 = 开盘 × adj/close。借券 0/3/10/30% 年化（actual/360，按空头名义）；
成本 base 2bp、stress 10bp 单边（两腿、进出各一次），佣金不计（小数份额诊断）。
PYTHONUTF8=1 .venv/Scripts/python.exe -B m2_diag.py → out/m2_diag.json
"""
from __future__ import annotations

from datetime import date

import numpy as np

import common as C

PAIRS = (("QQQ", "SPY"), ("IWM", "SPY"))
TH = (2.0, 2.5)
BORROW = (0.0, 0.03, 0.10, 0.30)
BPS = {"base": 2.0, "stress": 10.0}


def panel(a, b):
    da, db = C.daily(a), C.daily(b)
    common = sorted(set(da["date"].to_list()) & set(db["date"].to_list()))
    ia = {d: i for i, d in enumerate(da["date"].to_list())}
    ib = {d: i for i, d in enumerate(db["date"].to_list())}
    def arr(d, ix, col):
        v = d[col].to_numpy()
        return np.array([v[ix[x]] for x in common])
    A = {k: arr(da, ia, k) for k in ("open", "close", "adj")}
    B = {k: arr(db, ib, k) for k in ("open", "close", "adj")}
    for X in (A, B):
        X["aopen"] = X["open"] * X["adj"] / X["close"]
    return common, A, B


def run(pair, th, borrow, bps):
    dates, A, B = panel(*pair)
    la, lb = np.log(A["adj"]), np.log(B["adj"])
    n = len(dates)
    eq = np.ones(n)
    pos = None                      # dict(sa, sb, na, nb, beta, k0)
    pend = None
    trades = []
    cost = bps / 1e4
    for t in range(1, n):
        e = eq[t - 1]
        pnl = 0.0
        # 开盘执行
        if pend is not None:
            kind, info = pend
            if kind == "open":
                pos = info
                pos["k0"] = t
                pnl -= cost * (pos["na"] + pos["nb"])
                # 开盘 → 收盘
                pnl += pos["sa"] * pos["na"] * (A["adj"][t] / A["aopen"][t] - 1) + pos["sb"] * pos["nb"] * (B["adj"][t] / B["aopen"][t] - 1)
                pos["va"] = pos["na"] * A["adj"][t] / A["aopen"][t]
                pos["vb"] = pos["nb"] * B["adj"][t] / B["aopen"][t]
            else:           # 平仓：上一收盘 → 开盘
                ra, rb = A["aopen"][t] / A["adj"][t - 1] - 1, B["aopen"][t] / B["adj"][t - 1] - 1
                pnl += pos["sa"] * pos["va"] * ra + pos["sb"] * pos["vb"] * rb
                pnl -= cost * (pos["va"] * (1 + ra) + pos["vb"] * (1 + rb))
                trades.append((dates[pos["k0"]], dates[t]))
                pos = None
            pend = None
        elif pos is not None:
            ra, rb = A["adj"][t] / A["adj"][t - 1] - 1, B["adj"][t] / B["adj"][t - 1] - 1
            pnl += pos["sa"] * pos["va"] * ra + pos["sb"] * pos["vb"] * rb
            pos["va"] *= 1 + ra
            pos["vb"] *= 1 + rb
        if pos is not None:
            short = pos["va"] if pos["sa"] < 0 else pos["vb"]
            pnl -= borrow * short * (dates[t] - dates[t - 1]).days / 360.0
        eq[t] = e + pnl
        # 收盘信号
        if t < 312:
            continue
        if pos is None:
            y, x = np.diff(la[t - 252:t + 1]), np.diff(lb[t - 252:t + 1])
            beta = np.polyfit(x, y, 1)[0]
            if not (0.5 <= beta <= 2.0):
                continue
            s = la[t - 59:t + 1] - beta * lb[t - 59:t + 1]
            sd = s.std(ddof=1)
            if sd <= 0:
                continue
            z = (s[-1] - s.mean()) / sd
            if abs(z) >= th:
                g = eq[t]
                sa = -1.0 if z > 0 else 1.0          # A 贵 → 空 A、多 B
                pend = ("open", {"sa": sa, "sb": -sa, "na": g / (1 + beta), "nb": g * beta / (1 + beta), "beta": beta})
        else:
            held = t - pos["k0"] + 1
            s = la[t - 59:t + 1] - pos["beta"] * lb[t - 59:t + 1]
            z = (s[-1] - s.mean()) / s.std(ddof=1)
            if abs(z) <= 0.5 or abs(z) >= 4 or held >= 10:
                pend = ("close", None)
    return dates, eq, trades


def main():
    C.block_network()
    out = {}
    spy = C.daily("SPY")
    sadj = dict(zip(spy["date"].to_list(), spy["adj"].to_numpy()))
    for pair in PAIRS:
        for th in TH:
            for cname, bps in BPS.items():
                for bw in BORROW:
                    dates, eq, tr = run(pair, th, bw, bps)
                    k0 = 312
                    d, v = dates[k0:], eq[k0:]
                    m = C.stats(d, v)
                    r = v[1:] / v[:-1] - 1
                    rs = np.array([sadj[x] for x in d])
                    rs = rs[1:] / rs[:-1] - 1
                    w = [i for i, x in enumerate(d) if C.CAL_START <= x <= C.CAL_END]
                    mw = C.stats([d[i] for i in w], v[w])
                    key = f"{pair[0]}/{pair[1]}|{th}|{cname}|borrow{bw}"
                    out[key] = {"start": str(d[0]), "cagr": m["cagr"], "maxdd": m["maxdd"], "sharpe": m["sharpe"],
                                "trades": len(tr), "beta_spy": float(np.cov(r, rs)[0, 1] / rs.var()),
                                "win_cagr": mw["cagr"], "win_dd": mw["maxdd"], "win_sharpe": mw["sharpe"]}
                    print(key, {k: round(x, 3) if isinstance(x, float) else x for k, x in out[key].items()})
    C.write_json(C.OUT / "m2_diag.json", out)


if __name__ == "__main__":
    main()
