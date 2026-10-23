"""探索用公共加载：SOXL 日线 + 带 IV/delta 的 put 报价 + 特征 + Chains（缓存到 pickle 加速重复跑）。
子目录（spread/ synth/ soxl_timing/ weekend/）里的脚本先把 explore/ 加进 sys.path 再 `from _base import *`。"""
import pickle, sys, time
from datetime import date
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import polars as pl
import spread as SP
import hive                                       # put EOD 在 data/extra 的 hive option_eod 分区
PKL = HERE / "_cache"                             # 加工后的 pickle 缓存（可重建，缺了自动生成）

def load(ticker="SOXL", start=date(2023, 10, 1), end=date(2026, 9, 24), max_dte=45):
    p = PKL / f"_cache_{ticker}_{max_dte}.pkl"
    if p.exists():
        return pickle.loads(p.read_bytes())
    daily, q = SP.load(ticker, start, end, max_dte=max_dte)
    feats = SP.features(daily, q)
    ch = SP.Chains(q)
    obj = (daily, q, feats, ch)
    PKL.mkdir(parents=True, exist_ok=True)
    p.write_bytes(pickle.dumps(obj))
    return obj

import numpy as np
from dataclasses import replace

def with_zero_strike(ch):
    """给每条链加一个 strike=0 的虚拟 put（bid 0 / ask≈0 / |delta| 0），长腿选它 = 现金担保 put（CSP）。"""
    import copy
    ch2 = copy.copy(ch)
    ch2.by = {}
    for key, c in ch.by.items():
        ch2.by[key] = {k: np.concatenate([[v0], c[k]]) for k, v0 in
                       dict(strike=0.0, bid=0.0, ask=1e-9, mid=5e-10, volume=1e9, rel_spread=2.0, delta=-0.0, iv=np.nan).items()}
    return ch2

def csp_fix(tr, fee):
    """CSP 只有一条腿：佣金按一条腿重算。"""
    if "pnl" not in tr.columns:
        return tr
    f = pl.col("exit")
    tr = tr.with_columns(pl.when(f.str.starts_with("skip:")).then(None).otherwise(pl.lit(fee)).alias("fees_open"),
                         pl.when(f.is_in(["tp", "sl", "stop", "time"])).then(pl.lit(fee))
                         .when(f == "expiry_itm").then(pl.lit(fee)).otherwise(0.0).alias("fees_close"))
    return tr.with_columns(
        ((pl.col("credit") - pl.col("exit_cost")) * 100 - pl.col("fees_open") - pl.col("fees_close")).alias("pnl"),
        ((pl.col("width") - pl.col("credit")) * 100 + 2 * pl.col("fees_open")).alias("max_loss"),
    ).with_columns((pl.col("pnl") / pl.col("max_loss")).alias("ror"))

def run(ch, daily, feats, sp, vrp, per, capital=25_000.0, csp=False):
    a, b = per
    tr, paths = SP.make_trades(ch, daily, sp, a, b, allow=SP.allow_dates(feats, vrp))
    if csp:
        tr = csp_fix(tr, sp.fee)
    eq, acct = SP.simulate(tr, paths, daily, sp, a, b, capital)
    return tr, eq, acct, SP.metrics(eq, acct, capital)

def per_round(acct, eq):
    """账户口径每轮收益：本轮盈亏 / 开仓日权益。"""
    a = acct.filter(pl.col("pnl_acct").is_not_null())
    if a.is_empty():
        return np.array([])
    e = dict(zip(eq["date"].to_list(), eq["equity"].to_list()))
    return np.array([r["pnl_acct"] / e[r["t"]] for r in a.iter_rows(named=True)])

KEYS = ("total_return", "cagr", "max_dd", "sharpe", "trades", "win_rate", "avg_at_risk")
def brief(m):
    return {k: (round(m[k], 3) if isinstance(m[k], float) else m[k]) for k in KEYS}

def simulate_frac(tr, paths, days, sp, capital=25_000.0, frac=True, per_ticker_max=None, brake=None):
    """SP.simulate 的变体：张数可取小数（frac=True，去掉取整噪声），支持多标的（tr 带 ticker 列），
    per_ticker_max = 单标的在场最大亏损合计上限（占权益）。days = 交易日列表。
    brake = [(回撤阈值, 仓位倍数), ...]：权益离历史高点的回撤 ≥ 阈值时，新开仓的 risk / max_risk 乘以对应倍数。"""
    trades = SP.filled(tr).to_dicts()
    by_entry = {}
    for idx, r in enumerate(trades):
        by_entry.setdefault(r["t"], []).append(idx)
    cash, open_, eq_rows, done, peak = capital, {}, [], [], capital
    liab = lambda d: sum(SP._mark(paths[trades[x]["pid"]], d) * 100 * n for x, n in open_.items())
    risk_of = lambda tk=None: sum(trades[x]["max_loss"] * n for x, n in open_.items() if tk is None or trades[x].get("ticker") == tk)
    for d in days:
        for idx in [x for x in open_ if trades[x].get("exit_date") == d]:
            n, r = open_.pop(idx), trades[idx]
            cash -= r["exit_cost"] * 100 * n + r["fees_close"] * n
            done.append({**r, "n": n, "pnl_acct": r["pnl"] * n})
        equity = cash - liab(d)
        peak = max(peak, equity)
        mult = min([m for th, m in (brake or []) if equity <= peak * (1 - th)], default=1.0)
        for idx in by_entry.get(d, []):
            r = trades[idx]
            budget = min(equity * sp.risk * mult, equity * sp.max_risk * mult - risk_of())
            if per_ticker_max is not None:
                budget = min(budget, equity * per_ticker_max - risk_of(r.get("ticker")))
            n = budget / r["max_loss"] if frac else float(int(budget // r["max_loss"]))
            if n <= (0 if frac else 0.5):
                continue
            open_[idx] = n
            cash += r["credit"] * 100 * n - r["fees_open"] * n
        eq_rows.append((d, cash - liab(d), cash, len(open_), risk_of()))
    for idx, n in open_.items():
        done.append({**trades[idx], "n": n, "pnl_acct": None})
    eq = pl.DataFrame(eq_rows, orient="row", schema=[("date", pl.Date), ("equity", pl.Float64), ("cash", pl.Float64),
                                                      ("n_open", pl.Int64), ("at_risk", pl.Float64)])
    return eq, pl.DataFrame(done, infer_schema_length=None) if done else pl.DataFrame()

def trades_for(ch, daily, feats, sp, vrp, start, end, ticker="SOXL", csp=False, allow=None):
    """逐笔 + 路径，给每笔加 ticker 与 pid（路径下标）。allow 优先于 vrp。"""
    al = allow if allow is not None else SP.allow_dates(feats, vrp)
    if SPLITS.get(ticker):                 # 到期可能跨拆股日的开仓全部跳过（拆股后旧行权价的报价不连续）
        bad = {x for s in SPLITS[ticker] for x in daily["date"].to_list() if 0 <= (s - x).days <= 40}
        al = (set(daily["date"].to_list()) if al is None else al) - bad
    tr, paths = SP.make_trades(ch, daily, sp, start, end, allow=al)
    if csp:
        tr = csp_fix(tr, sp.fee)
    f = SP.filled(tr)
    if f.is_empty():
        return f, []
    f = f.with_row_index("pid").with_columns(pl.lit(ticker).alias("ticker"))
    return f, paths

def account(parts, days, sp, capital=25_000.0, frac=True, per_ticker_max=None, brake=None):
    """parts = [(trades, paths), ...]（多标的）→ (净值, 成交, 指标)。"""
    trs, allp, off = [], [], 0
    for f, paths in parts:
        if f.is_empty():
            continue
        trs.append(f.with_columns((pl.col("pid") + off).alias("pid")))
        allp += paths
        off += len(paths)
    tr = pl.concat(trs, how="diagonal_relaxed").sort("t", "ticker")
    eq, acct = simulate_frac(tr, allp, days, sp, capital, frac, per_ticker_max, brake)
    return eq, acct, SP.metrics(eq, acct, capital)

SPLITS: dict = {}

def split_adjust(daily, jump=0.40):
    """隔夜收盘比 ≈ 1/n 或 n（n = 2..20，误差 < 6%）（误差 < 12%）且变化 > 40% → 视为拆 / 合股。返回 (拆股日列表, 复权后的日线)。"""
    d = daily.sort("date")
    c = d["close"].to_numpy()
    r = c[1:] / c[:-1]
    f = np.ones(len(c))
    dates = []
    for i, x in enumerate(r):
        if abs(x - 1) < jump:
            continue
        for n in range(2, 21):
            for ratio in (1 / n, n):
                if abs(x / ratio - 1) < 0.12:
                    dates.append(d["date"][i + 1]); f[: i + 1] *= ratio
                    break
            else:
                continue
            break
    adj = d.with_columns(*(pl.Series(k, d[k].to_numpy() * f) for k in ("open", "high", "low", "close")))
    return dates, adj
def load_local(ticker, start=date(2023, 6, 1), end=date(2026, 9, 24)):
    """只读 raw 原始数据的研究视图，不联网；旧 slim 生成的 pickle 不再命中。"""
    p = PKL / f"_cache_{ticker}_sdkraw_{start:%Y%m%d}_{end:%Y%m%d}.pkl"
    sources = [f for d in hive.dirs('option_eod', ticker, a=start, b=end) for f in d.glob('*.parquet')]
    if p.exists() and sources and p.stat().st_mtime_ns > max(f.stat().st_mtime_ns for f in sources):
        obj = pickle.loads(p.read_bytes())
        SPLITS[ticker] = split_adjust(obj[0])[0]
        return obj
    from margin import load_daily
    from thetadl import load_range
    puts = load_range('put-eod', ticker, start, end, {'max_dte': 45}, download=False)
    puts = puts.unique(["date", "expiration", "strike"]).sort("date", "expiration", "strike")
    daily = load_daily(ticker, start, end, download=False)
    q = SP.enrich(puts, daily)
    sp_dates, adj = split_adjust(daily)
    feats = SP.features(adj, q)            # 特征用复权收盘（拆股日不出现假暴跌）；期权定价仍用当日未复权价
    obj = (daily, q, feats, SP.Chains(q))
    SPLITS[ticker] = sp_dates
    PKL.mkdir(parents=True, exist_ok=True)
    p.write_bytes(pickle.dumps(obj))
    return obj

P0 = (date(2023, 7, 3), date(2023, 12, 29))
PERIODS3 = {"P0": P0, "DEV": SP.DEV, "REP": SP.REPORT}
FULL = (date(2023, 7, 3), date(2026, 9, 24))

def feats_plus(daily, q, feats):
    """再加：iv14（离 14 天最近到期的 ATM put IV）、比值型 VRP（iv/rv20、iv/rv10）、iv 的 60 日分位。"""
    f14 = SP.features(daily, q, atm_dte=14).select("date", pl.col("iv_atm").alias("iv14"))
    f = feats.join(f14, on="date", how="left")
    return f.with_columns((pl.col("iv_atm") / pl.col("rv20")).alias("vr20"), (pl.col("iv_atm") / pl.col("rv10")).alias("vr10"),
                          (pl.col("iv14") / pl.col("rv20")).alias("vr20_14"), (pl.col("iv14") - pl.col("rv20")).alias("vrp14"))

def allow_by(feats, expr):
    return set(feats.filter(expr)["date"].to_list())

def evaluate(ch, daily, feats, sp, allow, periods=PERIODS3, capital=25_000.0, frac=True, ticker="SOXL", csp=False):
    out = {}
    for k, per in periods.items():
        f, paths = trades_for(ch, daily, feats, sp, None, *per, ticker=ticker, csp=csp, allow=allow)
        days = daily.filter(pl.col("date").is_between(*per))["date"].to_list()
        if f.is_empty():
            out |= {f"cagr_{k}": 0.0, f"dd_{k}": 0.0, f"sh_{k}": np.nan, f"n_{k}": 0}
            continue
        eq, acct, m = account([(f, paths)], days, sp, capital, frac)
        out |= {f"cagr_{k}": m["cagr"], f"dd_{k}": m["max_dd"], f"sh_{k}": m["sharpe"], f"n_{k}": m["trades"]}
    shs = [out[f"sh_{k}"] for k in periods]
    out["sh_min"] = float(np.nanmin(shs)) if not all(np.isnan(shs)) else np.nan
    return out

pl.Config.set_tbl_rows(200); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(400); pl.Config.set_float_precision(3)
pl.Config.set_tbl_hide_column_data_types(True); pl.Config.set_tbl_hide_dataframe_shape(True)
