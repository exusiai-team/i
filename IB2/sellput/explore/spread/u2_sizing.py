"""口径 U 重跑"按每轮赚 2% 加仓、Kelly、一轮结束再开下一轮"（rejected 笔记 2026-09-26-put-spread-size-for-2pct-per-round-compounding）。

问题：笔记的否决理由（8% 下每轮只赚约 1%、要实赚 2% 须单笔 16% 而同时在场最大亏损达 100%、亏满频率估不出）在 U（到期按 IBKR 规则买回短腿）下还成不成立？
方法：笔记原话"spread.backtest(…, replace(FINAL, …), period=…)"——这里用 FINAL（21 天 / 止盈 70%，当前定稿）而不是笔记当时的旧 FINAL（14 天 / 止盈 50%），
  old / U 各跑；DEV / REP 用笔记本取数（nb，2024-01-02 起），全段用 local（含 P0）。
  1 叠仓：risk = r, max_risk = 5r
  2 一轮结束再开下一轮：risk = max_risk = r, max_open = 1
  3 持有到期不止盈（tp = None），8% / 40%
  4 FINAL 每轮账户口径：到期归零能赚 / 实际 / 最差 / 每年轮数 / 开仓时风险占用
  5 Kelly：VRP >= 0.15 的放行日每天 1 张、不受仓位限制（真实 EOD 链），亏满笔数、Clopper-Pearson 区间、f*、不同亏满概率下的对数增长
  长历史代理（SOXL 2010 起、IV = rv20 + 0.15 的合成定价）：禁用（只用真实 ThetaData 报价），不重跑。
输出：u2_sizing_stack.csv / u2_sizing_one.csv / u2_sizing_hold.csv / u2_sizing_round.csv / u2_sizing_kelly.csv / u2_sizing_kelly_table.csv
用法（在 IB2/sellput/explore/spread 下）：
  PYTHONUTF8=1 ../../../../.venv/Scripts/python.exe -B u2_sizing.py > u2_sizing.log 2>&1
"""
from u2_common import *
from math import log

V0 = SP.FINAL_VRP
BASIS = ((False, "old"), (True, "U"))


def prof(name, sp, bundle, per_name, u, vrp=V0, extra=None):
    per = PERS[bundle][per_name]
    tr, eq, acct, m = bt(sp, vrp, per, False, u, bundle)
    pr = per_round(acct, eq)
    a = acct.filter(pl.col("pnl_acct").is_not_null())
    r = dict(name=name, bundle=bundle, per=per_name, basis="U" if u else "old", **(extra or {}))
    r |= dict(cagr=m["cagr"], ret=m["total_return"], dd=m["max_dd"], sh=m["sharpe"], n=m["trades"], win=m["win_rate"], worst_month=m["worst_month"],
              peak_risk=float((eq["at_risk"] / eq["equity"]).max()))
    if len(pr):
        e = dict(zip(eq["date"].to_list(), eq["equity"].to_list()))
        zero = [(x["credit"] * 100 - x["fees_open"]) * x["n"] / e[x["t"]] for x in a.iter_rows(named=True)]
        risk0 = [x["max_loss"] * x["n"] / e[x["t"]] for x in a.iter_rows(named=True)]
        yrs = (per[1] - per[0]).days / 365.25
        r |= dict(pr_med=float(np.median(pr)), pr_mean=float(pr.mean()), pr_min=float(pr.min()), rounds=len(pr), rounds_yr=len(pr) / yrs,
                  zero_med=float(np.median(zero)), risk_open_med=float(np.median(risk0)))
    return r


rows1, rows2, rows3, rows4 = [], [], [], []
SEGS_NB = ("DEV", "REP")
for u, b in BASIS:
    # 1 叠仓
    for rr in (0.04, 0.08, 0.12, 0.16, 0.20, 0.25, 0.30):
        sp = replace(F, risk=rr, max_risk=5 * rr)
        for k in SEGS_NB:
            rows1.append(prof(f"stack {rr:.0%}/{5 * rr:.0%}", sp, "nb", k, u, extra=dict(risk=rr)))
        rows1.append(prof(f"stack {rr:.0%}/{5 * rr:.0%}", sp, "local", "FULL", u, extra=dict(risk=rr)))
    # 2 一轮结束再开下一轮
    for rr in (0.08, 0.16, 0.25, 0.50, 1.00):
        sp = replace(F, risk=rr, max_risk=rr, max_open=1)
        for k in SEGS_NB:
            rows2.append(prof(f"one-at-a-time {rr:.0%}", sp, "nb", k, u, extra=dict(risk=rr)))
        rows2.append(prof(f"one-at-a-time {rr:.0%}", sp, "local", "FULL", u, extra=dict(risk=rr)))
    # 3 不止盈
    for tp in (0.7, None):
        sp = replace(F, tp=tp)
        for k in SEGS_NB:
            rows3.append(prof(f"tp={tp}", sp, "nb", k, u, extra=dict(tp=str(tp))))
        rows3.append(prof(f"tp={tp}", sp, "local", "FULL", u, extra=dict(tp=str(tp))))
pl.Config.set_tbl_rows(300); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(300); pl.Config.set_float_precision(3)
for nm, rows in (("stack", rows1), ("one", rows2), ("hold", rows3)):
    d = pl.DataFrame(rows, infer_schema_length=None)
    d.write_csv(HERE / f"u2_sizing_{nm}.csv")
    print("==", nm)
    print(d.select("name", "basis", "per", "cagr", "dd", "sh", "n", "pr_med", "pr_mean", "pr_min", "rounds_yr", "worst_month", "peak_risk").sort("name", "per", "basis"))

# 4 FINAL 每轮账户口径（8% / 40%）
for u, b in BASIS:
    for k in SEGS_NB:
        rows4.append(prof("FINAL", F, "nb", k, u))
    rows4.append(prof("FINAL", F, "local", "FULL", u))
d4 = pl.DataFrame(rows4, infer_schema_length=None)
d4.write_csv(HERE / "u2_sizing_round.csv")
print("== FINAL per round")
print(d4.select("name", "bundle", "per", "basis", "cagr", "pr_med", "pr_mean", "pr_min", "zero_med", "rounds_yr", "risk_open_med", "n"))

# 5 Kelly：放行日每天 1 张、不受仓位限制。FINAL21 = 当前定稿（21 天 / 止盈 70%）；LEGACY14 = 笔记当时的旧 FINAL（14 天 / 止盈 50%），用来对账笔记的"115 笔、2 笔亏满"
daily_n, ch_n, feats_n = BUNDLES["nb"]
SPECS = {"FINAL21": F, "LEGACY14": replace(F, dte=(11, 14, 18), tp=0.5)}
kel = []
for sn, spx in SPECS.items():
    for u, b in BASIS:
        for k in SEGS_NB:
            a_, b_ = PERS["nb"][k]
            tr, _ = SP.make_trades(ch_n, daily_n, spx, a_, b_, allow=SP.allow_dates(feats_n, V0))
            if u:
                tr = apply_u(tr, daily_n, ch_n, spx.slip, spx.fee)
            f = SP.filled(tr)
            kel.append(f.select("t", "exit", "ror", "pnl", "exit_cost", "width", "credit").with_columns(pl.lit(k).alias("per"), pl.lit(b).alias("basis"), pl.lit(sn).alias("spec")))
kt = pl.concat(kel)
kt = kt.with_columns((pl.col("exit_cost") >= pl.col("width") - 1e-9).alias("full_loss"))


def cp(k, n, a=0.05):
    from scipy.stats import beta
    lo = 0.0 if k == 0 else beta.ppf(a / 2, k, n - k + 1)
    hi = 1.0 if k == n else beta.ppf(1 - a / 2, k + 1, n - k)
    return lo, hi


def growth(ror, f):
    return float(np.mean(np.log1p(f * ror)))


krows, trows = [], []
for sn in SPECS:
    for b in ("old", "U"):
        g = kt.filter((pl.col("basis") == b) & (pl.col("spec") == sn))
        for scope in ("DEV", "REP", "ALL"):
            s = g if scope == "ALL" else g.filter(pl.col("per") == scope)
            ror = s["ror"].to_numpy()
            n, nfl = len(ror), int(s["full_loss"].sum())
            win = ror[ror > 0]
            w = float(win.mean())
            fs = np.linspace(0, 0.999, 1000)
            gs = np.array([growth(ror, x) for x in fs])
            lo, hi = cp(nfl, n)
            krows.append(dict(spec=sn, basis=b, scope=scope, n=n, n_full_loss=nfl, p_hat=nfl / n, cp_lo=lo, cp_hi=hi, win_rate=float((ror > 0).mean()), w_mean_win=w,
                              p_breakeven=w / (1 + w), f_star_emp=float(fs[gs.argmax()]), g_at_8=growth(ror, 0.08), g_at_16=growth(ror, 0.16), g_at_25=growth(ror, 0.25),
                              mean_ror=float(ror.mean()), worst_ror=float(ror.min())))
            if scope == "ALL":
                for p in (0.02, 0.04, 0.06, 0.08, 0.10):
                    gb = lambda f: (1 - p) * log(1 + f * w) + p * log(1 - f)
                    fstar = ((1 - p) * w - p) / w
                    trows.append(dict(spec=sn, basis=b, p_full_loss=p, f_star=fstar, g_at_8=gb(0.08), g_at_25=gb(0.25), w=w))
dk, dkt = pl.DataFrame(krows), pl.DataFrame(trows)
dk.write_csv(HERE / "u2_sizing_kelly.csv"); dkt.write_csv(HERE / "u2_sizing_kelly_table.csv")
print("== Kelly sample (one contract on every VRP>=0.15 day, no position cap; nb data 2024-01-02 起)")
print(dk)
print(dkt)
print("== full-loss trades")
print(kt.filter(pl.col("full_loss")).sort("spec", "basis", "t"))
print("== 5 worst trades per spec x basis")
for sn in SPECS:
    for b in ("old", "U"):
        print(sn, b)
        print(kt.filter((pl.col("spec") == sn) & (pl.col("basis") == b)).sort("ror").head(5))
