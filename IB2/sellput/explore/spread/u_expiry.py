"""口径 U 的到期处理（SOXL）：对逐笔表做后处理，不改 spread.py。

规则（IBKR）：
  A 两腿都价内（SE <= K_long）：自动行权 / 被行权，净额 = 最大亏损，IBKR 行权佣金 $0 -> fees_close = 0，exit_cost 不变（= 宽度）。
  B 现价在两行权价之间或在短腿上方 0.25% 以内（K_long < SE < K_short * 1.0025）：收盘前只买回短腿，
    成本 = 到期日收盘盘口 mid + slip * 半价差（上限 = 宽度），佣金 1 张 fee；长腿作废。
    短腿报价缺失 / 无效 -> 回退为内在价值 + 1 张佣金（原引擎口径），并计数。
  C 两腿都价外（SE >= K_short * 1.0025）：作废，$0。
  CSP（单腿、现金担保）：价内被行权也是现金担保内的事，$0 佣金，无需买回；价外作废。

用法（在 IB2/sellput/explore/spread 下）：
  PYTHONUTF8=1 ../../../../.venv/Scripts/python.exe -B u_expiry.py     # 二.2：复现 README + 口径 U 重算，输出 u_expiry_*.csv
"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base
from _base import *

HERE = Path(__file__).resolve().parent
BAND = 0.0025


def _valid(q):
    if q is None:
        return False
    bid, ask = float(q[0]), float(q[1])
    return np.isfinite(bid) and np.isfinite(ask) and ask > 0 and bid >= 0 and ask >= bid


def apply_u(tr, daily, ch, slip, fee, csp=False):
    """对到期退出（expiry_itm / expiry_otm）重算 exit_cost、fees_close、pnl、ror；加列 zone、u_note、pnl_old。"""
    if tr.is_empty() or "exit_cost" not in tr.columns:
        return tr
    close = dict(zip(daily["date"].to_list(), daily["close"].to_list()))
    cost, fees, zone, note = [], [], [], []
    for r in tr.iter_rows(named=True):
        kind = r["exit"]
        c0, f0 = r["exit_cost"], r["fees_close"]
        if kind not in ("expiry_itm", "expiry_otm"):
            cost.append(c0); fees.append(f0); zone.append(None); note.append(None)
            continue
        SE, Ks, Kl, E, w = close[r["exit_date"]], r["K_short"], r["K_long"], r["E"], r["width"]
        gap = r["exit_date"] != E            # 到期日不在日线里：按到期前最后一个收盘结算
        if csp:
            cost.append(c0); fees.append(0.0); zone.append("csp_itm" if SE < Ks else "csp_otm"); note.append("gap" if gap else "ok")
        elif SE <= Kl:
            cost.append(c0); fees.append(0.0); zone.append("A_both_itm"); note.append("gap" if gap else "ok")
        elif SE >= Ks * (1 + BAND):
            cost.append(c0); fees.append(0.0); zone.append("C_both_otm"); note.append("gap" if gap else "ok")
        else:
            q = None if gap else ch.quote(E, E, Ks)
            if _valid(q):
                m, half = (q[0] + q[1]) / 2, (q[1] - q[0]) / 2
                cost.append(float(min(max(m + slip * half, 0.0), w))); fees.append(fee); zone.append("B_buyback_short"); note.append("ok")
            else:
                cost.append(c0); fees.append(fee); zone.append("B_buyback_short"); note.append("fallback_gap" if gap else "fallback_noquote")
    tr = tr.with_columns(pl.col("pnl").alias("pnl_old"), pl.Series("exit_cost", cost, dtype=pl.Float64),
                         pl.Series("fees_close", fees, dtype=pl.Float64), pl.Series("zone", zone, dtype=pl.String),
                         pl.Series("u_note", note, dtype=pl.String))
    return tr.with_columns(((pl.col("credit") - pl.col("exit_cost")) * 100 - pl.col("fees_open") - pl.col("fees_close")).alias("pnl")
                           ).with_columns((pl.col("pnl") / pl.col("max_loss")).alias("ror"))


def backtest_u(ch, daily, feats, sp, per, csp=False, u=True, capital=25_000.0):
    """SP.backtest / SP.backtest_csp 的等价物，中间插入 apply_u。csp=True 时 ch 须为 csp_chains(ch)。返回 (tr, eq, acct)。"""
    a, b = per
    if csp:
        sp = SP.as_csp(sp)
    tr, paths = SP.make_trades(ch, daily, sp, a, b, allow=SP.allow_dates(feats, SP.FINAL_VRP))
    if csp:
        tr = SP.csp_fees(tr, sp.fee)
    if u:
        tr = apply_u(tr, daily, ch, sp.slip, sp.fee, csp=csp)
    eq, acct = SP.simulate(tr, paths, daily, sp, a, b, capital)
    return tr, eq, acct


def zone_table(tr):
    f = SP.filled(tr).filter(pl.col("exit").is_in(["expiry_itm", "expiry_otm"])) if "zone" in tr.columns else pl.DataFrame()
    if f.is_empty():
        return pl.DataFrame()
    return (f.group_by("zone", "u_note").agg(pl.len().alias("n"), pl.col("pnl_old").sum().alias("pnl_old_sum"),
                                             pl.col("pnl").sum().alias("pnl_u_sum"), (pl.col("pnl") - pl.col("pnl_old")).sum().alias("delta_sum"))
            .sort("zone", "u_note"))


daily, q, feats, CH = load_local("SOXL")
CHZ = SP.csp_chains(CH)
F = SP.FINAL
PER = {**PERIODS3, "FULL": FULL}



def load_nb(start=date(2024, 1, 2), end=date(2026, 9, 24)):
    """spread_SOXL.ipynb 的取数：2024-01-02 起（rv20 / VRP 预热从这天开始，所以 DEV 笔数 / 年化与 load_local 口径略有差异）。离线。"""
    from margin import load_daily
    from options import load_put_eod
    d = load_daily("SOXL", start, end, download=False)
    qq = SP.enrich(load_put_eod("SOXL", start.replace(day=1), end, max_dte=45, download=False), d)
    return d, SP.Chains(qq), SP.features(d, qq)


# 数据口径：local = explore 的 load_local（2023-06 起，e31/e34 与 s10 用它）；nb = 笔记本的取数（2024-01-02 起，只有 DEV / REP 有意义）
BUNDLES = {"local": (daily, CH, feats), "nb": load_nb()}
PERS = {"local": PER, "nb": {"DEV": SP.DEV, "REP": SP.REPORT}}


def summarize(sp, csp, u, bundle="local"):
    d_, c_, f_ = BUNDLES[bundle]
    out = {}
    for k, per in PERS[bundle].items():
        tr, eq, acct = backtest_u(SP.csp_chains(c_) if csp else c_, d_, f_, sp, per, csp=csp, u=u)
        out[k] = dict(tr=tr, eq=eq, acct=acct, m=SP.metrics(eq, acct))
    return out


def row(name, res):
    r = dict(name=name)
    for k, v in res.items():
        m = v["m"]
        r |= {f"ret_{k}": m["total_return"], f"cagr_{k}": m["cagr"], f"dd_{k}": m["max_dd"], f"sh_{k}": m["sharpe"],
              f"n_{k}": m["trades"], f"win_{k}": m["win_rate"], f"hold_{k}": m["avg_hold"], f"fees_{k}": m["fees"],
              f"worst_month_{k}": m["worst_month"], f"peak_risk_{k}": float((v["eq"]["at_risk"] / v["eq"]["equity"]).max())}
    r["sh_min"] = min(res[k]["m"]["sharpe"] for k in res if k != "FULL")
    return r


if __name__ == "__main__":
    pl.Config.set_tbl_rows(100)
    rows, zrows = [], []
    for bundle in ("local", "nb"):
        for csp, label in ((False, "FINAL spread"), (True, "满额 CSP")):
            for slip, sname in ((0.5, "slip0.5"), (1.0, "slip1.0")):
                sp = replace(F, slip=slip)
                for u in (False, True):
                    res = summarize(sp, csp, u, bundle)
                    name = f"{bundle} {label} {sname} {'U' if u else 'old'}"
                    rows.append(row(name, res))
                    if not u:
                        continue
                    for k in res:
                        zt = zone_table(res[k]["tr"])
                        zrows.append(zt.with_columns(pl.lit(name).alias("name"), pl.lit(k).alias("per"), pl.lit("built").alias("scope")))
                        a = res[k]["acct"]
                        if a.height and "zone" in a.columns:
                            ac = a.filter(pl.col("zone").is_not_null()).group_by("zone", "u_note").agg(
                                pl.len().alias("n"), pl.col("pnl_acct").sum().alias("pnl_u_sum"),
                                ((pl.col("pnl") - pl.col("pnl_old")) * pl.col("n")).sum().alias("delta_sum"))
                            zrows.append(ac.with_columns(pl.lit(name).alias("name"), pl.lit(k).alias("per"), pl.lit("traded").alias("scope"),
                                                         pl.lit(None, dtype=pl.Float64).alias("pnl_old_sum")))
                    if bundle == "local" and sname == "slip0.5":
                        res["FULL"]["acct"].write_csv(HERE / f"u_expiry_acct_{'csp' if csp else 'spread'}.csv")
    df = pl.DataFrame(rows, infer_schema_length=None)
    df.write_csv(HERE / "u_expiry_summary.csv")
    print(df.select("name", "ret_REP", "cagr_REP", "dd_REP", "sh_REP", "n_REP", "win_REP", "ret_DEV", "cagr_DEV", "dd_DEV", "sh_DEV", "n_DEV", "win_DEV"))
    print(df.select("name", "cagr_FULL", "dd_FULL", "sh_FULL", "n_FULL", "win_FULL", "cagr_P0", "cagr_DEV", "cagr_REP", "sh_min",
                    "worst_month_FULL", "hold_FULL", "hold_DEV", "hold_REP", "peak_risk_FULL", "fees_FULL").filter(pl.col("name").str.starts_with("local")))
    print(df.select("name", "worst_month_DEV", "worst_month_REP", "hold_DEV", "hold_REP", "peak_risk_DEV", "peak_risk_REP", "fees_DEV", "fees_REP"))
    z = pl.concat(zrows, how="diagonal_relaxed")
    z.write_csv(HERE / "u_expiry_zones.csv")
    print(z.filter(pl.col("per") != "P0").sort("name", "per", "scope", "zone"))
