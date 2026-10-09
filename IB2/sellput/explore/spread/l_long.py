"""SOXL 两条策略在更长窗口（2020-12 起，ThetaData Value 档真实期权 EOD）上的回测：spread.FINAL，以及 C 8% + W1 15%（合计 ≤ 70%）。

定义与 u_expiry.py / u_combo.py 完全相同：slip 0.5、佣金 $0.65、整数张、$25,000 起步、不计利息、到期按 IBKR 规则（MIN_0.25%，apply_u）。
和那两个脚本的差别只有数据层：
  * THETADATA_TIER=value，load_range 从 2020-01 起读 data/extra/theta/raw/SOXL/ 的 put EOD（只读，download=False，不联网）。
  * 标的日线 = 2023-06-01 起沿用 margin.load_daily（IB / ThetaData，与 load_local 一致）；之前用 yfinance（IB2/download/yfdata.yfraw）。
    yfinance 的收盘是拆股复权的，SOXL 2021-03-02 做过 15 拆 1（期权行权价在拆股前约 600），所以拆股前的 open / low / close 乘回 15，
    得到与当时期权行权价同口径的未复权价格；特征（rv20 / VRP）仍用拆股复权后的收盘（_base.split_adjust）。yfinance 没有 high / volume，留空（本脚本用不到）。
  * 开仓到期日跨过拆股日的单子全部跳过（拆股后旧合约行权价被调整，报价不连续），与 _base.trades_for 的处理一致，只是窗口按各腿最大 DTE 取。
  * soxl_timing/s05_account.py 的模块全局（daily / ch / feats / DATES / CLOSE / POS / VRP）在导入后被替换成长窗口数据，make_trades2 / run_multi 本身不改。
窗口：LONG = 2020-12-01 → 2026-09-23；REPRO = 2023-07-03 → 2026-09-24（README 的"全段"，核对用）；PRE = 2020-12-01 → 2023-06-30（README 之前的样本）。

用法（在 IB2 下，后台）：
  THETADATA_TIER=value PYTHONUTF8=1 ../.venv/Scripts/python.exe -B sellput/explore/spread/l_long.py > sellput/explore/spread/l_long.log 2>&1; echo "EXIT_CODE=$?" >> sellput/explore/spread/l_long.log
输出：l_long_summary.csv（tie × 策略 × 窗口指标）、l_long_years.csv（日历年收益）、l_long_worst_days.csv（最差 3 天）、l_long_equity.csv（逐日净值，asis / readme）、
l_long_trades_<策略>_<窗口>_<tie>.csv（账户逐笔，asis / readme）。tie = SP.features 里 iv_atm 平局的取法，见 with_tie 的注释：asis 是现行代码（主结果），readme 能逐笔复现 README。
"""
import os; os.environ["THETADATA_TIER"] = "value"
import sys, time; from pathlib import Path
EXPL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EXPL)); sys.path.insert(0, str(EXPL / "soxl_timing"))
from s09_combo import *                       # _base 的 pl / np / SP / date / replace，s05 的 allow_set / run_multi，s09 的 leg_core / leg_fri / F
import s05_account as S5
import thetadl
from thetadl import load_range
from margin import load_daily
from _yf import yfraw

HERE = Path(__file__).resolve().parent
BAND = 0.0025                                  # 与 u_expiry.BAND 相同
SPLIT, RATIO = date(2021, 3, 2), 15            # SOXL 15 拆 1（l_long_probe.py 用期权隐含现价核对过）
LOAD_FROM = date(2020, 10, 1)                  # 2020-12-01 开仓前留 ~40 个交易日给 rv20
LOAD_TO = date(2026, 9, 24)
WINDOWS = {"LONG": (date(2020, 12, 1), date(2026, 9, 23)),
           "REPRO": (date(2023, 7, 3), date(2026, 9, 24)),
           "PRE": (date(2020, 12, 1), date(2023, 6, 30))}
CAPITAL = 25_000.0


# ---------------------------------------------------------------- apply_u：u_expiry.py 原样复制（导入它会触发它的全量重算）

def _valid(q):
    if q is None:
        return False
    bid, ask = float(q[0]), float(q[1])
    return np.isfinite(bid) and np.isfinite(ask) and ask > 0 and bid >= 0 and ask >= bid


def apply_u(tr, daily, ch, slip, fee):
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
        gap = r["exit_date"] != E
        if SE <= Kl:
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


# ---------------------------------------------------------------- 数据

def build():
    t0 = time.time()
    new = load_daily("SOXL", date(2023, 6, 1), LOAD_TO, download=False)
    old = (yfraw("SOXL").filter(pl.col("date").is_between(LOAD_FROM - timedelta(days=45), date(2023, 5, 31))).sort("date")
           .with_columns(pl.when(pl.col("date") < SPLIT).then(RATIO).otherwise(1).alias("f"))
           .select("date", (pl.col("open") * pl.col("f")).alias("open"), pl.lit(None, pl.Float64).alias("high"),
                   (pl.col("low") * pl.col("f")).alias("low"), (pl.col("close") * pl.col("f")).alias("close"),
                   pl.lit(None, pl.Float64).alias("volume"), pl.lit("yf").alias("source")))
    daily = pl.concat([old, new.select(old.columns)], how="vertical_relaxed").unique("date").sort("date")
    sp_dates, adj = split_adjust(daily)
    assert sp_dates == [SPLIT], sp_dates
    print(f"daily {daily.height} rows {daily['date'].min()}..{daily['date'].max()}  source {dict(daily.group_by('source').len().iter_rows())}"
          f"  splits {sp_dates}  {time.time() - t0:.0f}s", flush=True)
    puts = load_range("put-eod", "SOXL", LOAD_FROM, LOAD_TO, {"max_dte": 45}, cache=S5.CACHE, download=False)
    puts = puts.unique(["date", "expiration", "strike"]).sort("date", "expiration", "strike")
    print(f"puts {puts.height} rows {puts['date'].min()}..{puts['date'].max()}  {time.time() - t0:.0f}s", flush=True)
    q = SP.enrich(puts, daily)
    feats = SP.features(adj, q)                # 与 _base.load_local 相同：特征用复权收盘，定价用当日未复权价
    ch = SP.Chains(q)
    print(f"enriched {q.height} rows, chains {len(ch.by)}  {time.time() - t0:.0f}s", flush=True)
    return daily, q, feats, ch


daily, q, feats_asis, ch = build()
feats = feats_asis
_d = daily.sort("date")
S5.daily, S5.q, S5.feats, S5.ch, S5._d = daily, q, feats, ch, _d
S5.DATES, S5.CLOSE = _d["date"].to_list(), _d["close"].to_numpy()
S5.POS = {x: i for i, x in enumerate(S5.DATES)}
S5.VRP = dict(zip(feats["date"].to_list(), feats["vrp"].to_list()))
ALL_DAYS = daily["date"].to_list()


# ---------------------------------------------------------------- iv_atm 的平局问题
# SP.features 取"离 7 个自然日最近的到期日里最接近现价的 put 的 IV"，用的是不稳定排序：周四（离 7 天差 ±1 的两个到期日，如 6 天和 8 天）
# 和周一（3 天和 11 天）等两个到期日等距时，取哪个是任意的（同一数据换一次读入顺序就可能换边）。1502 个交易日里有 27 天这样的平局。
# 下面给出确定性的取法，作敏感度对照：
#   asis   = 现行 SP.features 原样（主结果）
#   short  = 平局取较短到期日        long = 平局取较长到期日
#   readme = 2023-06 起的日期取 README 当时落盘的 _cache_SOXL_sdkraw_20230601_20260924.pkl 里的 iv_atm（只读），之前的日期同 asis；用来核对能否逐笔复现 README

def with_tie(mode):
    if mode == "asis":
        return feats_asis
    t = q.filter(pl.col("dte") > 0).with_columns((pl.col("dte") - 7).abs().alias("dd"), (pl.col("strike") / pl.col("S") - 1).abs().alias("mm"))
    if mode in ("short", "long"):
        iv = (t.sort("date", "dd", "mm", "dte", descending=[False, False, False, mode == "long"])
              .group_by("date", maintain_order=True).first().select("date", pl.col("iv").alias("iv_new")))
    else:
        import pickle
        old = pickle.loads((EXPL / "_cache" / "_cache_SOXL_sdkraw_20230601_20260924.pkl").read_bytes())[2].select("date", pl.col("iv_atm").alias("iv_new"))
        iv = old.filter(pl.col("iv_new").is_not_null())
    f = feats_asis.join(iv, on="date", how="left").with_columns(pl.coalesce("iv_new", "iv_atm").alias("iv_atm")).drop("iv_new")
    return f.with_columns((pl.col("iv_atm") - pl.col("rv20")).alias("vrp"))


def set_feats(f):
    global feats
    feats = f
    S5.feats = f
    S5.VRP = dict(zip(f["date"].to_list(), f["vrp"].to_list()))


def bad_dates(n):
    """开仓后 n 天内会跨过拆股日的开仓日。"""
    return {x for x in ALL_DAYS if 0 <= (SPLIT - x).days <= n}


def guard(leg, n):
    name, sp, allow, pick, ex, risk = leg
    return (name, sp, allow - bad_dates(n), pick, ex, risk)


# ---------------------------------------------------------------- 两条策略

def run_final(per):
    allow = SP.allow_dates(feats, SP.FINAL_VRP) - bad_dates(25)          # FINAL 最长 25 天到期
    tr, paths = SP.make_trades(ch, daily, SP.FINAL, per[0], per[1], allow=allow)
    tr = apply_u(tr, daily, ch, SP.FINAL.slip, SP.FINAL.fee)
    eq, acct = SP.simulate(tr, paths, daily, SP.FINAL, per[0], per[1], CAPITAL)
    return tr, eq, acct


_orig = S5.make_trades2


def make_trades2_u(sp, start, end, allow=None, pick=None, exit_fn=None):
    tr, paths = _orig(sp, start, end, allow=allow, pick=pick, exit_fn=exit_fn)
    if tr.is_empty():
        return tr, paths
    return apply_u(tr, S5.daily, S5.ch, sp.slip, sp.fee), paths


def run_combo(per):
    S5.make_trades2 = make_trades2_u
    try:
        legs = [guard(leg_core(0.10, 0.08), 25), guard(leg_fri(1, vrp=0.10, risk=0.15), 8)]   # W1 = 下周五到期，最长约 11 天；周五开仓只需 8 天窗口
        res, kept = run_multi(legs, 0.7, periods={"FULL": per}, frac=False, keep=True)
    finally:
        S5.make_trades2 = _orig
    return kept["eq"], kept["acct"]


# ---------------------------------------------------------------- 指标

def stats(eq, acct):
    m = SP.metrics(eq, acct, CAPITAL)
    v = np.concatenate([[CAPITAL], eq["equity"].to_numpy()])
    r = v[1:] / v[:-1] - 1
    days = eq["date"].to_list()
    order = np.argsort(r)[:3]
    worst = [(days[i], float(r[i])) for i in order]
    peak_risk = float((eq["at_risk"] / eq["equity"]).max())
    peak_day = eq.with_columns((pl.col("at_risk") / pl.col("equity")).alias("rk")).sort("rk", descending=True)["date"][0]
    out = dict(start=days[0], end=days[-1], n_days=len(days), years=len(days) / 252, trades=m["trades"], win_rate=m["win_rate"], total_return=m["total_return"],
               final_equity=m["final_equity"], cagr=m["cagr"], max_dd=m["max_dd"], dd_peak=m["dd_peak"], dd_trough=m["dd_trough"],
               calmar=m["cagr"] / -m["max_dd"] if m["max_dd"] < 0 else float("nan"), sharpe=m["sharpe"], ann_vol=m["ann_vol"],
               worst_day=worst[0][1], worst_day_date=worst[0][0], worst_month=m["worst_month"], best_month=m["best_month"],
               peak_risk=peak_risk, peak_risk_day=peak_day, avg_at_risk=m["avg_at_risk"], avg_hold=m["avg_hold"], fees=m["fees"])
    return out, worst


def year_returns(eq):
    e = eq.with_columns(pl.col("date").dt.year().alias("y")).group_by("y", maintain_order=True).agg(pl.col("equity").last().alias("end"),
                                                                                                    pl.len().alias("days"), pl.col("date").first().alias("first"),
                                                                                                    pl.col("date").last().alias("last"))
    prev = [CAPITAL] + e["end"].to_list()[:-1]
    return e.with_columns(pl.Series("prev", prev)).with_columns((pl.col("end") / pl.col("prev") - 1).alias("ret"))


def trade_by_year(acct):
    a = acct.filter(pl.col("pnl_acct").is_not_null())
    return a.group_by(pl.col("t").dt.year().alias("y")).agg(pl.len().alias("n"), (pl.col("pnl_acct") > 0).mean().alias("win"),
                                                          pl.col("pnl_acct").sum().alias("pnl")).sort("y")


def check_split(acct):
    """账户成交的单子没有到期日跨过拆股日的。"""
    a = acct.filter(pl.col("E").is_not_null())
    bad = a.filter((pl.col("t") < SPLIT) & (pl.col("E") >= SPLIT))
    assert bad.is_empty(), bad


if __name__ == "__main__":
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(300); pl.Config.set_float_precision(4)
    SN = ["FINAL", "C8%+W1 15% (cap70%)"]
    rows, years, worst_rows, eq_rows = [], [], [], []
    for tie in ("asis", "short", "long", "readme"):
        set_feats(with_tie(tie))
        for wname, per in WINDOWS.items():
            for sname in SN:
                t0 = time.time()
                if sname == "FINAL":
                    tr, eq, acct = run_final(per)
                else:
                    eq, acct = run_combo(per)
                check_split(acct)
                st, worst = stats(eq, acct)
                st |= dict(tie=tie, strategy=sname, window=wname)
                rows.append(st)
                for r in year_returns(eq).iter_rows(named=True):
                    years.append(dict(tie=tie, strategy=sname, window=wname, year=r["y"], ret=r["ret"], days=r["days"], first=r["first"], last=r["last"]))
                for i, (d, x) in enumerate(worst, 1):
                    worst_rows.append(dict(tie=tie, strategy=sname, window=wname, rank=i, date=d, ret=x))
                if tie in ("asis", "readme"):
                    eq_rows.append(eq.select("date", "equity", "at_risk").with_columns(pl.lit(tie).alias("tie"), pl.lit(sname).alias("strategy"), pl.lit(wname).alias("window")))
                    acct.write_csv(HERE / f"l_long_trades_{'final' if sname == 'FINAL' else 'c_w1'}_{wname}_{tie}.csv")
                if tie != "asis":
                    continue                      # 详细打印只给主结果
                print(f"\n===== [{tie}] {sname} | {wname} {per}  ({time.time() - t0:.0f}s)")
                print({k: (round(v, 4) if isinstance(v, float) else v) for k, v in st.items()})
                print("worst 3 days:", [(str(d), round(x, 4)) for d, x in worst])
                print(year_returns(eq).select("y", "days", "first", "last", "ret"))
                print(trade_by_year(acct))
                if "leg" in acct.columns:
                    print(acct.filter(pl.col("pnl_acct").is_not_null()).group_by("leg").agg(pl.len().alias("n"), (pl.col("pnl_acct") > 0).mean().alias("win"),
                                                                                             pl.col("pnl_acct").sum().alias("pnl")))
                if "zone" in acct.columns:
                    print(acct.filter(pl.col("zone").is_not_null() & pl.col("pnl_acct").is_not_null()).group_by("zone", "u_note").agg(pl.len().alias("n")).sort("zone", "u_note"))
                sys.stdout.flush()
    pl.DataFrame(rows).select("tie", "strategy", "window", pl.all().exclude("tie", "strategy", "window")).write_csv(HERE / "l_long_summary.csv")
    pl.DataFrame(years).write_csv(HERE / "l_long_years.csv")
    pl.DataFrame(worst_rows).write_csv(HERE / "l_long_worst_days.csv")
    pl.concat(eq_rows).write_csv(HERE / "l_long_equity.csv")
    print("\n==== SUMMARY (tie = iv_atm 平局取法)")
    print(pl.DataFrame(rows).select("tie", "strategy", "window", "trades", "win_rate", "cagr", "max_dd", "calmar", "sharpe", "worst_day", "worst_day_date",
                                    "worst_month", "peak_risk", "total_return", "final_equity").sort("window", "strategy", "tie"))
