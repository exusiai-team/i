"""口径 U 重跑选参候选对照：e26（三段小数张）、e31（$25k 整数张）、e32（7 天一轮 76 组）、e34（仓位档 + 最差一笔 / 月份 / 在场风险峰值）。

问题：笔记选 FINAL（21 天 / 止盈 70% / 长腿 0.10Δ / 单笔 8% 合计 40% / 满额 CSP 对照）时用的候选表，换成 U 的到期处理后排序和结论变不变？
方法：原脚本（e26_periods / e31_integer_cands / e32_7day / e34_sizing_real）的候选与引擎原样，每个候选各跑 old（不处理到期）和 U（apply_u）；
  按笔记的规则：P0 / DEV / REP 较差段 Sharpe（sh_min）。e26 / e32 用 _base.account（小数张），e31 / e34 用 SP.simulate（整数张）。old 行应逐值复现原脚本。
输出：u2_cands.csv（src = e26 / e31 / e32 / e34，basis = old / U，一行一个候选）。
用法（在 IB2/sellput/explore/spread 下）：
  PYTHONUTF8=1 ../../../../.venv/Scripts/python.exe -B u2_cands.py > u2_cands.log 2>&1
"""
import itertools
from u2_common import *

daily, q, feats, ch = load_local("SOXL")
chz = with_zero_strike(ch)
ALL = {**PERIODS3, "FULL": FULL}


def eval_u(chain, sp, allow, u, csp=False, periods=ALL):
    """e26 / e32 的 evaluate：_base.trades_for → apply_u → _base.account（小数张）。"""
    out = {}
    for k, per in periods.items():
        f, paths = trades_for(chain, daily, feats, sp, None, *per, csp=csp, allow=allow)
        days = daily.filter(pl.col("date").is_between(*per))["date"].to_list()
        if f.is_empty():
            out |= {f"cagr_{k}": 0.0, f"dd_{k}": 0.0, f"sh_{k}": np.nan, f"n_{k}": 0}
            continue
        if u:
            f = apply_u(f, daily, ch, sp.slip, sp.fee, csp=csp)
        eq, acct, m = account([(f, paths)], days, sp, 25_000.0, True)
        out |= {f"cagr_{k}": m["cagr"], f"dd_{k}": m["max_dd"], f"sh_{k}": m["sharpe"], f"n_{k}": m["trades"]}
        if k == "FULL":
            pr = per_round(acct, eq)
            out |= {"pr_mean": float(pr.mean()), "rounds_yr": len(pr) / 3.23, "hold": float(acct["hold"].mean())}
    shs = [out[f"sh_{k}"] for k in PERIODS3]
    out["sh_min"] = float(np.nanmin(shs)) if not all(np.isnan(shs)) else np.nan
    return out


rows = []
BASIS = ((False, "old"), (True, "U"))
F = SP.FINAL

# ---- e26：三段小数张，VRP >= 0.15，两档流动性，spread 4%/20%、CSP 名义 48%
al15 = allow_by(feats, pl.col("vrp") >= 0.15)
LIQ = {"strict": dict(min_vol=200, max_rel_spread=0.20, min_vol_long=50), "rs30": dict(min_vol=0, max_rel_spread=0.30, min_vol_long=0)}
# 原脚本里的 dict() 依赖当时的 SP.FINAL（14 天 / 止盈 0.5）；FINAL 后来改成 21 天 / 0.7 / 0.10Δ，这里把每个候选的参数全写出来
D14, D21, D30 = (11, 14, 18), (18, 21, 25), (25, 30, 35)
CAND26 = {"A FINAL 14d tp.5 .10": dict(dte=D14, tp=0.5, long_delta=0.10),
          "B 21d tp.7 .10": dict(dte=D21, tp=0.7, long_delta=0.10),
          "C 21d tp.7 .05": dict(dte=D21, tp=0.7, long_delta=0.05),
          "E 14d tp.7 .05": dict(dte=D14, tp=0.7, long_delta=0.05),
          "F 30d tp.7 .05": dict(dte=D30, tp=0.7, long_delta=0.05),
          "D 21d tp.7 CSP": dict(dte=D21, tp=0.7, long_delta=0.0)}
for ln, lk in LIQ.items():
    for cn, kw in CAND26.items():
        csp = kw.get("long_delta") == 0.0
        sp = replace(F, **lk, **kw, risk=0.12 if csp else 0.04, max_risk=0.48 if csp else 0.20)
        if csp:
            sp = replace(sp, min_vol_long=0)
        for u, b in BASIS:
            rows.append(dict(src="e26", liq=ln, cand=cn, basis=b, **eval_u(chz if csp else ch, sp, al15, u, csp)))

# ---- e31：$25k 整数张，单笔 8% / 合计 40%
CAND31 = {"old 14d tp.5 .10": dict(dte=D14, long_delta=0.10, tp=0.5),
          "21d tp.7 .05": dict(dte=D21, tp=0.7, long_delta=0.05), "21d tp.7 .10": dict(dte=D21, tp=0.7, long_delta=0.10),
          "21d tp.7 .15": dict(dte=D21, tp=0.7, long_delta=0.15),
          "21d tp.5 .10": dict(dte=D21, long_delta=0.10, tp=0.5), "14d tp.7 .10": dict(dte=D14, tp=0.7, long_delta=0.10)}


def seg_metrics(tr_kw, csp, u, notional=1.0):
    sp = replace(F, **tr_kw)
    out, shs = {}, []
    for k, per in ALL.items():
        _, eq, acct, m = bt(sp, SP.FINAL_VRP, per, csp, u, "local", notional=notional)
        pr = per_round(acct, eq)
        mo = SP.monthly_returns(eq)["m_ret"]
        out |= {f"cagr_{k}": m["cagr"], f"dd_{k}": m["max_dd"], f"sh_{k}": m["sharpe"], f"n_{k}": m["trades"]}
        if k == "FULL":
            out |= {"worst_trade": float(pr.min()) if len(pr) else None, "worst_month": float(mo.min()),
                    "max_at_risk": float((eq["at_risk"] / eq["equity"]).max()), "ml_med": float(acct["max_loss"].median())}
        else:
            shs.append(m["sharpe"])
    out["sh_min"] = float(np.nanmin(shs))
    return out


for cn, kw in CAND31.items():
    for u, b in BASIS:
        rows.append(dict(src="e31", liq="strict", cand=cn, basis=b, **seg_metrics(kw, False, u)))
for u, b in BASIS:
    rows.append(dict(src="e31", liq="strict", cand="CSP 100% 21d tp.7", basis=b, **seg_metrics({}, True, u)))

# ---- e34：仓位档（整数张）
for r in (0.02, 0.04, 0.06, 0.08, 0.12):
    for u, b in BASIS:
        rows.append(dict(src="e34", liq="strict", cand=f"spread {r:.0%}/{5 * r:.0%}", basis=b, **seg_metrics(dict(risk=r, max_risk=5 * r), False, u)))
for x in (0.5, 1.0):
    for u, b in BASIS:
        rows.append(dict(src="e34", liq="strict", cand=f"CSP {x:.0%}", basis=b, **seg_metrics({}, True, u, notional=x)))

# ---- e32：7 天一轮 76 组（小数张，8% / 40%）
AL = {v: allow_by(feats, pl.col("vrp") >= v) for v in (0.10, 0.15, 0.20)}
AL[None] = set(daily["date"].to_list())
for u, b in BASIS:
    rows.append(dict(src="e32", liq="strict", cand="FINAL 21d", basis=b, vrp=0.15, sd=0.30, ld=0.10, tp=0.7, **eval_u(ch, F, AL[0.15], u)))
    for vr, sd, ld, tp in itertools.product((0.10, 0.15, 0.20, None), (0.15, 0.20, 0.25, 0.30), (0.05, 0.10), (0.5, 0.7, None)):
        if ld >= sd - 0.05:
            continue
        sp = replace(F, dte=(5, 7, 9), delta=sd, long_delta=ld, tp=tp)
        rows.append(dict(src="e32", liq="strict", cand="7d", basis=b, vrp=vr, sd=sd, ld=ld, tp=tp, **eval_u(ch, sp, AL[vr], u)))

df = pl.DataFrame(rows, infer_schema_length=None)
df.write_csv(HERE / "u2_cands.csv")

if __name__ == "__main__":
    pl.Config.set_tbl_rows(300); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(300); pl.Config.set_float_precision(3)
    show = ["liq", "cand", "basis", "sh_P0", "sh_DEV", "sh_REP", "sh_min", "cagr_FULL", "dd_FULL", "sh_FULL", "n_FULL", "cagr_P0", "cagr_DEV", "cagr_REP"]
    for s in ("e26", "e31", "e34"):
        print("==", s)
        print(df.filter(pl.col("src") == s).select(show + (["worst_trade", "worst_month", "max_at_risk"] if s != "e26" else [])).sort("liq", "cand", "basis"))
    print("== e32 top by sh_min (7d only), old vs U")
    e = df.filter(pl.col("src") == "e32")
    for b in ("old", "U"):
        print(b)
        print(e.filter((pl.col("basis") == b) & (pl.col("cand") == "7d")).sort("sh_min", descending=True, nulls_last=True)
              .select("vrp", "sd", "ld", "tp", "sh_P0", "sh_DEV", "sh_REP", "sh_min", "cagr_FULL", "dd_FULL", "sh_FULL", "rounds_yr", "pr_mean", "hold").head(8))
        print(e.filter((pl.col("basis") == b) & (pl.col("cand") == "FINAL 21d")).select("sh_P0", "sh_DEV", "sh_REP", "sh_min", "cagr_FULL", "dd_FULL", "sh_FULL"))
