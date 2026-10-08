"""账户级比较：同一风险预算下，"当周 + 下周分仓"、周五开 2–4 周阶梯、每天可开（FINAL 式）等排班，真实期权 EOD。

make_trades2 = spread.make_trades 的推广（选腿、成交、佣金、结算口径完全相同），多两样：
  pick(t, [(dte, E)]) → 到期日：按"第几周的周五"选，而不只是离目标天数最近；
  exit_fn(ctx) → 平仓原因 / None：在止盈判断之后按当天收盘的状态决定是否提前平（第 k 天、星期几、剩余天数、VRP、短腿 Δ 等）。
账户用 _base.simulate_frac（小数张数，去掉 $25k 取整噪声）；定稿候选再用 spread.simulate 整数张数复核。
"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from datetime import timedelta
from _base import *

daily, q, feats, ch = load_local("SOXL")
_d = daily.sort("date")
DATES, CLOSE = _d["date"].to_list(), _d["close"].to_numpy()
POS = {x: i for i, x in enumerate(DATES)}
VRP = dict(zip(feats["date"].to_list(), feats["vrp"].to_list()))
monday = lambda x: x - timedelta(days=x.weekday())
PER4 = {**PERIODS3, "FULL": FULL}


def week_pick(wk, prefer_fri=True):
    """到期日 = 开仓日之后第 wk 周里最后一个挂牌到期日（通常是周五；节假日是周四）。"""
    def f(t, exps):
        c = [(E.weekday(), E) for dte, E in exps if dte >= 1 and (monday(E) - monday(t)).days // 7 == wk]
        return max(c)[1] if c else None
    return f


def delta_at(d, E, K):
    c = ch.by.get((d, E))
    if c is None:
        return np.nan
    i = np.searchsorted(c["strike"], K)
    return float(-c["delta"][i]) if i < len(c["strike"]) and c["strike"][i] == K else np.nan


def make_trades2(sp, start, end, allow=None, pick=None, exit_fn=None):
    rows, paths = [], []
    for i, t in enumerate(DATES):
        if t < start or t > end or (allow is not None and t not in allow):
            continue
        S = CLOSE[i]
        if pick is not None:
            E = pick(t, ch.exps.get(t, []))
            if E is None:
                continue
            sp2 = replace(sp, dte=((E - t).days,) * 3)
            got = SP._pick(ch, t, S, sp2)
        else:
            got = SP._pick(ch, t, S, sp)
        if isinstance(got, str):
            continue
        E, a, b, c = got
        Ks, Kl = c["strike"][a], c["strike"][b]
        w = Ks - Kl
        half = ((c["ask"][a] - c["bid"][a]) + (c["ask"][b] - c["bid"][b])) / 2
        mid = c["mid"][a] - c["mid"][b]
        credit = mid - sp.slip * half
        if credit <= 0 or credit / w < sp.min_credit or (sp.max_cost is not None and half > sp.max_cost * mid):
            continue
        base = dict(t=t, E=E, S=S, K_short=Ks, K_long=Kl, width=w, delta=float(-c["delta"][a]), iv=float(c["iv"][a]),
                    vol_s=int(c["volume"][a]), vol_l=int(c["volume"][b]), rs_s=float(c["rel_spread"][a]), mid_credit=mid, credit=credit,
                    vrp0=VRP.get(t))
        path, kind, exit_d, cost, SE = {t: mid}, None, None, None, None
        for j in range(i + 1, len(DATES)):
            dj = DATES[j]
            if dj >= E:
                if dj > E:
                    j -= 1
                SE = CLOSE[j]
                cost = max(Ks - SE, 0) - max(Kl - SE, 0)
                kind, exit_d = ("expiry_itm" if SE < Ks else "expiry_otm"), DATES[j]
                path.pop(exit_d, None)
                break
            qs, ql = ch.quote(dj, E, Ks), ch.quote(dj, E, Kl)
            if qs is None or ql is None:
                path[dj] = path[max(path)]
                continue
            m = (qs[0] + qs[1] - ql[0] - ql[1]) / 2
            ex = min(max(m + sp.slip * ((qs[1] - qs[0]) + (ql[1] - ql[0])) / 2, 0.0), w)
            path[dj] = m
            if sp.tp is not None and ex <= (1 - sp.tp) * credit:
                kind = "tp"
            elif sp.sl is not None and ex - credit >= sp.sl * credit:
                kind = "sl"
            elif (E - dj).days <= sp.exit_dte:
                kind = "time"
            elif exit_fn is not None:
                kind = exit_fn(dict(k=j - i, d=dj, E=E, t=t, X=ex, M=m, credit=credit, W=w, S=CLOSE[j], Ks=Ks, Kl=Kl,
                                    vrp=VRP.get(dj), td_left=None))
            if kind:
                cost, exit_d = ex, dj
                del path[dj]
                break
        if kind is None:
            rows.append({**base, "exit": "open", "exit_cost": path[max(path)], "hold": len(path), "fees_open": 2 * sp.fee, "fees_close": 0.0})
            paths.append(path)
            continue
        legs_close = 2 if kind not in ("expiry_itm", "expiry_otm") else int(SE < Ks) + int(SE < Kl)
        rows.append({**base, "exit_date": exit_d, "exit": kind, "exit_cost": cost, "hold": POS[exit_d] - i,
                     "fees_open": 2 * sp.fee, "fees_close": legs_close * sp.fee})
        paths.append(path)
    if not rows:
        return pl.DataFrame(), []
    tr = pl.DataFrame(rows, infer_schema_length=None).with_columns(
        ((pl.col("credit") - pl.col("exit_cost")) * 100 - pl.col("fees_open") - pl.col("fees_close")).alias("pnl"),
        ((pl.col("width") - pl.col("credit")) * 100 + 2 * pl.col("fees_open")).alias("max_loss"),
        (pl.col("credit") / pl.col("width")).alias("credit_w"), (1 - pl.col("K_short") / pl.col("S")).alias("otm"),
    ).with_columns((pl.col("pnl") / pl.col("max_loss")).alias("ror"))
    return tr.with_row_index("pid").with_columns(pl.lit("SOXL").alias("ticker")), paths


def allow_set(vrp=None, wds=None, extra=None):
    f = feats
    if vrp is not None:
        f = f.filter(pl.col("vrp") >= vrp)
    if wds is not None:
        f = f.filter((pl.col("date").dt.weekday() - 1).is_in(list(wds)))
    if extra is not None:
        f = f.filter(extra)
    return set(f["date"].to_list())


def run(sp, allow=None, pick=None, exit_fn=None, periods=PER4, frac=True, parts=None, capital=25_000.0):
    """parts = [(sp, allow, pick, exit_fn), ...]：同一账户里并行的几条腿（例如当周 + 下周），共享风险预算。"""
    out = {}
    legs = parts or [(sp, allow, pick, exit_fn)]
    for k, per in periods.items():
        built = [make_trades2(s_, *per, allow=a_, pick=p_, exit_fn=e_) for s_, a_, p_, e_ in legs]
        built = [(f, p) for f, p in built if not f.is_empty()]
        days = daily.filter(pl.col("date").is_between(*per))["date"].to_list()
        if not built:
            out |= {f"cagr_{k}": 0.0, f"dd_{k}": 0.0, f"sh_{k}": np.nan, f"n_{k}": 0}
            continue
        eq, acct, m = account(built, days, sp, capital, frac)
        out |= {f"cagr_{k}": m["cagr"], f"dd_{k}": m["max_dd"], f"sh_{k}": m["sharpe"], f"n_{k}": m["trades"]}
        if k == "FULL":
            a = acct.filter(pl.col("pnl_acct").is_not_null())
            out |= {"hold": float(a["hold"].mean()), "ror": float(a["ror"].mean()), "worst_ror": float(a["ror"].min()),
                    "at_risk": m["avg_at_risk"], "worst_m": m["worst_month"], "peak_risk": float((eq["at_risk"] / eq["equity"]).max())}
    out["sh_min"] = float(np.nanmin([out[f"sh_{k}"] for k in PERIODS3]))
    out["cagr_min"] = float(min(out[f"cagr_{k}"] for k in PERIODS3))
    return out


def simulate_multi(tr, paths, days, max_risk, capital=25_000.0, frac=True, peak_brake=None):
    """simulate_frac 的多腿版：每笔自带 risk（单笔最大亏损占开仓时权益的比例）；在场最大亏损合计 ≤ 权益 × max_risk。
    同一天先开 order 小的腿。frac=False → 整数张数。"""
    trades = SP.filled(tr).sort("t", "order").to_dicts()
    by_entry = {}
    for idx, r in enumerate(trades):
        by_entry.setdefault(r["t"], []).append(idx)
    cash, open_, eq_rows, done = capital, {}, [], []
    liab = lambda d: sum(SP._mark(paths[trades[x]["pid"]], d) * 100 * n for x, n in open_.items())
    risk_now = lambda: sum(trades[x]["max_loss"] * n for x, n in open_.items())
    for d in days:
        for idx in [x for x in open_ if trades[x].get("exit_date") == d]:
            n, r = open_.pop(idx), trades[idx]
            cash -= r["exit_cost"] * 100 * n + r["fees_close"] * n
            done.append({**r, "n": n, "pnl_acct": r["pnl"] * n})
        equity = cash - liab(d)
        for idx in by_entry.get(d, []):
            r = trades[idx]
            budget = min(equity * r["risk"], equity * max_risk - risk_now())
            n = budget / r["max_loss"] if frac else float(int(budget // r["max_loss"]))
            if n <= (0 if frac else 0.5):
                continue
            open_[idx] = n
            cash += r["credit"] * 100 * n - r["fees_open"] * n
        eq_rows.append((d, cash - liab(d), cash, len(open_), risk_now()))
    for idx, n in open_.items():
        done.append({**trades[idx], "n": n, "pnl_acct": None})
    eq = pl.DataFrame(eq_rows, orient="row", schema=[("date", pl.Date), ("equity", pl.Float64), ("cash", pl.Float64),
                                                      ("n_open", pl.Int64), ("at_risk", pl.Float64)])
    return eq, pl.DataFrame(done, infer_schema_length=None) if done else pl.DataFrame()


def run_multi(legs, max_risk, periods=PER4, frac=True, capital=25_000.0, keep=False):
    """legs = [(名字, sp, allow, pick, exit_fn, risk), ...]：并行的几条腿各按自己的单笔风险开，共享合计上限。
    risk 可以是数或 polars 表达式（在逐笔表上求值，例如按开仓日倾斜）。"""
    out, kept = {}, {}
    for k, per in periods.items():
        parts, allp, off = [], [], 0
        for order, (name, sp, allow, pick, exit_fn, risk) in enumerate(legs):
            f, p = make_trades2(sp, *per, allow=allow, pick=pick, exit_fn=exit_fn)
            if f.is_empty():
                continue
            rx = risk if isinstance(risk, pl.Expr) else pl.lit(risk)       # 表达式 → 按开仓日等逐笔定单笔风险
            parts.append(f.with_columns((pl.col("pid") + off).alias("pid"), rx.alias("risk"), pl.lit(order).alias("order"),
                                        pl.lit(name).alias("leg")))
            allp += p
            off += len(p)
        days = daily.filter(pl.col("date").is_between(*per))["date"].to_list()
        if not parts:
            out |= {f"cagr_{k}": 0.0, f"dd_{k}": 0.0, f"sh_{k}": np.nan, f"n_{k}": 0}
            continue
        tr = pl.concat(parts, how="diagonal_relaxed")
        eq, acct = simulate_multi(tr, allp, days, max_risk, capital, frac)
        m = SP.metrics(eq, acct, capital)
        out |= {f"cagr_{k}": m["cagr"], f"dd_{k}": m["max_dd"], f"sh_{k}": m["sharpe"], f"n_{k}": m["trades"]}
        if k == "FULL":
            a = acct.filter(pl.col("pnl_acct").is_not_null())
            out |= {"hold": float(a["hold"].mean()), "ror": float(a["ror"].mean()), "worst_ror": float(a["ror"].min()),
                    "at_risk": m["avg_at_risk"], "worst_m": m["worst_month"], "peak_risk": float((eq["at_risk"] / eq["equity"]).max()),
                    "worst_eq": float(per_round(acct, eq).min()) if a.height else None}
            kept = dict(eq=eq, acct=acct)
    if all(f"sh_{k}" in out for k in PERIODS3):
        out["sh_min"] = float(np.nanmin([out[f"sh_{k}"] for k in PERIODS3]))
        out["cagr_min"] = float(min(out[f"cagr_{k}"] for k in PERIODS3))
    return (out, kept) if keep else out


COLS = ["name", "cagr_FULL", "dd_FULL", "sh_FULL", "n_FULL", "cagr_P0", "cagr_DEV", "cagr_REP", "sh_min", "cagr_min", "dd_DEV", "dd_REP",
        "hold", "ror", "worst_ror", "at_risk", "peak_risk", "worst_m"]


def show(rows, sort="cagr_FULL"):
    df = pl.DataFrame(rows)
    print(df.select([c for c in COLS if c in df.columns]).sort(sort, descending=True))
    return df
