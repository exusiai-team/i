"""Put credit spread 账户级回测：按流动性选腿、按 delta 定安全边际，逐日盯市，报告净值曲线与回撤。

口径、取舍与最终参数：.agents/notes/implemented/feature/2026-09-26-soxl-put-credit-spread-account-backtest.md
数据沿用 margin.load_daily（标的日线）与 options.load_put_eod（ThetaData 免费档 put EOD，17:15 ET 收盘盘口），
所以开仓、止盈、止损都只能在收盘判断。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date

import numpy as np
import plotly.graph_objects as go
import polars as pl
from plotly.subplots import make_subplots
from scipy.special import ndtr

from margin import AQUA, BLUE, INK2, ORANGE, _layout, load_daily
from options import load_put_eod

R = 0.04   # 无风险利率，只用于反解 IV / delta；持有期 ≤ 45 天，影响很小


# ---------------------------------------------------------------- 定价（向量化 BS，欧式近似；价外短期 put 的提前行权溢价可忽略）

def bs_put(S, K, T, sigma, r=R):
    with np.errstate(divide="ignore", invalid="ignore"):
        sq = sigma * np.sqrt(T)
        d1 = (np.log(S / K) + (r + 0.5 * sigma ** 2) * T) / sq
        return K * np.exp(-r * T) * ndtr(-(d1 - sq)) - S * ndtr(-d1)


def implied_vol_put(price, S, K, T, r=R, lo=0.01, hi=10.0, n=60):
    """二分法反解 IV。价格落在 [BS(lo), BS(hi)] 之外（含低于内在价值）或 T ≤ 0 → nan。"""
    price, S, K, T = np.broadcast_arrays(*(np.asarray(x, float) for x in (price, S, K, T)))
    a, b = np.full(price.shape, lo), np.full(price.shape, hi)
    ok = (T > 0) & (price > bs_put(S, K, T, a, r)) & (price < bs_put(S, K, T, b, r))
    for _ in range(n):
        m = (a + b) / 2
        up = bs_put(S, K, T, m, r) < price
        a, b = np.where(up, m, a), np.where(up, b, m)
    return np.where(ok, (a + b) / 2, np.nan)


def put_delta(S, K, T, sigma, r=R):
    with np.errstate(divide="ignore", invalid="ignore"):
        sq = sigma * np.sqrt(T)
        return ndtr((np.log(S / K) + (r + 0.5 * sigma ** 2) * T) / sq) - 1


# ---------------------------------------------------------------- 数据

def enrich(puts: pl.DataFrame, daily: pl.DataFrame) -> pl.DataFrame:
    """每行 put 报价加上：标的收盘 S、mid、相对价差、价外幅度 otm、自然日 dte、IV、delta。"""
    q = (puts.join(daily.select("date", pl.col("close").alias("S")), on="date", how="inner")
         .with_columns(((pl.col("bid") + pl.col("ask")) / 2).alias("mid"),
                       (pl.col("expiration") - pl.col("date")).dt.total_days().alias("dte"),
                       (1 - pl.col("strike") / pl.col("S")).alias("otm"))
         .with_columns(((pl.col("ask") - pl.col("bid")) / pl.col("mid")).alias("rel_spread")))
    S, K, T = q["S"].to_numpy(), q["strike"].to_numpy(), q["dte"].to_numpy() / 365
    iv = implied_vol_put(q["mid"].to_numpy(), S, K, T)
    return q.with_columns(pl.Series("iv", iv), pl.Series("delta", put_delta(S, K, T, iv)))


def load(ticker: str, start: date, end: date, max_dte: int = 45) -> tuple[pl.DataFrame, pl.DataFrame]:
    """(标的日线, 带 IV/delta 的 put 报价)。期权数据从 start 所在月取起。"""
    daily = load_daily(ticker, start, end)
    return daily, enrich(load_put_eod(ticker, start.replace(day=1), end, max_dte=max_dte), daily)


def features(daily: pl.DataFrame, q: pl.DataFrame, atm_dte: int = 7) -> pl.DataFrame:
    """开仓日收盘已知的特征（只用 t 及以前的数据）。

    ret1/ret5：1 日、5 日涨跌；rv10/rv20：已实现波动率（年化）；ma20/ma50：收盘相对均线的偏离；
    iv_atm：离 atm_dte 自然日最近的到期日里、最接近现价那档 put 的 IV；vrp = iv_atm − rv20；
    iv_rank：iv_atm 在过去 60 个交易日里的分位。
    """
    lr = pl.col("close").log().diff()
    d = daily.sort("date").with_columns(
        (pl.col("close") / pl.col("close").shift(1) - 1).alias("ret1"),
        (pl.col("close") / pl.col("close").shift(5) - 1).alias("ret5"),
        (lr.rolling_std(10) * np.sqrt(252)).alias("rv10"), (lr.rolling_std(20) * np.sqrt(252)).alias("rv20"),
        (pl.col("close") / pl.col("close").rolling_mean(20) - 1).alias("ma20"),
        (pl.col("close") / pl.col("close").rolling_mean(50) - 1).alias("ma50"))
    atm = (q.filter(pl.col("dte") > 0).with_columns((pl.col("dte") - atm_dte).abs().alias("dd"),
                                                     (pl.col("strike") / pl.col("S") - 1).abs().alias("mm"))
           .sort("date", "dd", "mm").group_by("date", maintain_order=True).first().select("date", pl.col("iv").alias("iv_atm")))
    d = d.join(atm, on="date", how="left").with_columns((pl.col("iv_atm") - pl.col("rv20")).alias("vrp"))
    iv = d["iv_atm"].to_numpy()
    rank = [np.nan if i < 20 or np.isnan(iv[i]) else float((iv[max(0, i - 59):i + 1] <= iv[i]).mean()) for i in range(len(iv))]
    return d.with_columns(pl.Series("iv_rank", rank)).select(
        "date", "close", "ret1", "ret5", "rv10", "rv20", "ma20", "ma50", "iv_atm", "vrp", "iv_rank")


def liquidity_map(q: pl.DataFrame, by: str = "otm", bins=(0, .05, .10, .15, .20, .25, .30, .40),
                  dte_bins=(0, 3, 7, 14, 21, 31, 45)) -> pl.DataFrame:
    """价外 put 按 (by 分档 × dte 分档) 的流动性：成交量、相对价差、bid > 0 的比例、中间价占现价。
    by = "otm"（价外幅度）或 "adelta"（|delta|）。"""
    q = q.filter((pl.col("strike") < pl.col("S")) & (pl.col("dte") > 0)).with_columns(pl.col("delta").abs().alias("adelta"))
    return (q.with_columns(pl.col(by).cut(list(bins)).alias("bucket"), pl.col("dte").cut(list(dte_bins)).alias("dte_b"))
            .filter(pl.col(by).is_between(bins[0], bins[-1]))
            .group_by("bucket", "dte_b")
            .agg(pl.len().alias("n"), pl.col("volume").median().alias("vol_med"),
                 pl.col("volume").mean().alias("vol_mean"), pl.col("rel_spread").median().alias("rel_spread_med"),
                 (pl.col("bid") > 0).mean().alias("bid_ok"), (pl.col("mid") / pl.col("S")).median().alias("mid_pct_S"))
            .sort("bucket", "dte_b"))


# ---------------------------------------------------------------- 策略

@dataclass(frozen=True)
class Spec:
    """一套开仓 / 退出 / 仓位规则。价格口径：开仓权利金 = mid − slip × 半个对手价宽，平仓成本 = mid + slip × 半个对手价宽。"""
    dte: tuple[int, int, int] = (5, 7, 9)      # (最少, 目标, 最多) 自然日；取范围内离目标最近的挂牌到期日
    delta: float | None = 0.20                 # 短腿 |delta| 目标；None → 用 otm
    otm: float | None = None                   # 短腿行权价 ≤ S × (1 − otm)，取最高的那档
    delta_tol: float = 0.05                    # 短腿实际 |delta| 与目标的最大偏差
    min_otm: float = 0.0                       # 安全边际下限：短腿行权价 ≤ S × (1 − min_otm)，delta 选出的更近就往下挪
    width: float = 0.10                        # 长腿行权价 ≤ 短腿 − width × S，取最高的那档
    long_delta: float | None = None            # 设了就改按 |delta| 选长腿（最近的、低于短腿、有成交的那档），width 不再用
    min_vol: int = 50                          # 短腿当日成交量下限
    min_vol_long: int = 0                      # 长腿当日成交量下限
    max_rel_spread: float = 0.30               # 短腿 (ask − bid)/mid 上限
    max_cost: float | None = None              # 半个对手价宽（两腿合计）/ 中间价权利金 上限：spread 整体的执行成本
    min_credit: float = 0.0                    # 权利金 / 宽度 下限
    slip: float = 0.5                          # 0 = 中间价成交，1 = 对手价成交
    tp: float | None = 0.5                     # 平仓成本 ≤ (1 − tp) × 权利金 → 止盈
    sl: float | None = None                    # 浮亏 ≥ sl × 权利金 → 止损
    stop_buf: float | None = None              # 标的收盘 ≤ 短腿 × (1 + stop_buf) → 止损
    exit_dte: int = 0                          # 离到期 ≤ exit_dte 自然日 → 平仓；0 = 持有到期
    every: int = 1                             # 每隔几个交易日尝试开一笔
    fee: float = 0.65                          # 每张每腿每次成交
    risk: float = 0.05                         # 单笔最大亏损 ≤ 权益 × risk
    max_risk: float = 0.50                     # 在场最大亏损合计 ≤ 权益 × max_risk
    max_open: int = 99                         # 同时在场的笔数上限
    cooldown: int = 0                          # 一笔亏损平仓后，停开新仓的交易日数


class Chains:
    """(date, expiration) → 按行权价升序的 numpy 列；date → [(dte, expiration)]。"""
    COLS = ("strike", "bid", "ask", "mid", "volume", "rel_spread", "delta", "iv")

    def __init__(self, q: pl.DataFrame):
        # 整表排一次序、整列转 numpy，每条链是一段连续切片（视图）；原来逐组 partition_by + sort + to_numpy，
        # SOXL 2020-10..2026-09（36 万行、5,661 条链）1.1 s。q 本身不动（features 的 iv_atm 平局取决于 q 的行序）。
        s = q.select("date", "expiration", *self.COLS).sort("date", "expiration", "strike", maintain_order=True)
        cols = {c: s[c].to_numpy() for c in self.COLS}
        g = (s.select("date", "expiration").with_row_index("i")
             .group_by("date", "expiration", maintain_order=True).agg(pl.col("i").first(), pl.len()))
        self.by = {(d, e): {c: v[i:i + n] for c, v in cols.items()}
                   for d, e, i, n in zip(g["date"].to_list(), g["expiration"].to_list(), g["i"].to_list(), g["len"].to_list())}
        self.exps = {}
        first = q.select("date", "expiration").unique(maintain_order=True)    # 同原来：按 q 里首次出现的顺序
        for d, e in zip(first["date"].to_list(), first["expiration"].to_list()):
            self.exps.setdefault(d, []).append(((e - d).days, e))

    def quote(self, d: date, e: date, k: float):
        c = self.by.get((d, e))
        if c is None:
            return None
        i = np.searchsorted(c["strike"], k)
        return (c["bid"][i], c["ask"][i]) if i < len(c["strike"]) and c["strike"][i] == k else None


def _pick(ch: Chains, t: date, S: float, sp: Spec):
    """选到期日和两条腿。返回 (E, i_short, i_long, chain) 或 跳过原因 str。"""
    lo, tgt, hi = sp.dte
    cands = [(abs(dte - tgt), dte, e) for dte, e in ch.exps.get(t, []) if lo <= dte <= hi]
    if not cands:
        return "no_expiry"
    E = min(cands)[2]
    c = ch.by[(t, E)]
    K = c["strike"]
    liquid = (c["volume"] >= sp.min_vol) & (c["bid"] > 0) & (c["rel_spread"] <= sp.max_rel_spread) & (K < S)
    if sp.delta is not None:
        dev = np.abs(-c["delta"] - sp.delta)
        ok = liquid & (dev <= sp.delta_tol)
        if not ok.any():
            return "no_liquid_short"
        i = np.flatnonzero(ok)[np.argmin(dev[ok])]
        if K[i] > S * (1 - sp.min_otm):
            ok = liquid & (K <= S * (1 - sp.min_otm))
            if not ok.any():
                return "no_liquid_short"
            i = np.flatnonzero(ok)[-1]
    else:
        ok = liquid & (K <= S * (1 - sp.otm))
        if not ok.any():
            return "no_liquid_short"
        i = np.flatnonzero(ok)[-1]
    below = (K < K[i]) & (c["ask"] > 0) & (c["volume"] >= sp.min_vol_long)
    if sp.long_delta is not None:
        dev = np.abs(-c["delta"] - sp.long_delta)
        lk = below & np.isfinite(dev)
        if not lk.any():
            return "no_long_strike"
        return E, i, np.flatnonzero(lk)[np.argmin(dev[lk])], c
    lk = below & (K <= K[i] - sp.width * S + 1e-9)
    if not lk.any():
        return "no_long_strike"
    return E, i, np.flatnonzero(lk)[-1], c


def make_trades(ch: Chains, daily: pl.DataFrame, sp: Spec, start: date, end: date,
                allow: set[date] | None = None) -> tuple[pl.DataFrame, list[dict]]:
    """每 sp.every 个交易日在收盘尝试开 1 张 spread，按规则走到退出。返回 (逐笔表, 每笔的逐日中间价路径)。

    逐笔表按每张计价（美元）；跳过的开仓也留一行（exit = skip:<原因>）。
    路径 = {date: 平仓中间价}，覆盖开仓日到退出日前一天，账户模拟用来盯市。
    到期日按标的收盘价算内在价值结算；有内在价值的腿按平仓收佣金（避免被行权持有正股，偏保守）。
    """
    d = daily.sort("date")
    dates, close = d["date"].to_list(), d["close"].to_numpy()
    pos = {x: i for i, x in enumerate(dates)}
    rows, paths = [], []
    k = 0
    for i, t in enumerate(dates):
        if t < start or t > end:
            continue
        k += 1
        if (k - 1) % sp.every or (allow is not None and t not in allow):
            continue
        S = close[i]
        got = _pick(ch, t, S, sp)
        if isinstance(got, str):
            rows.append(dict(t=t, S=S, exit="skip:" + got))
            continue
        E, a, b, c = got
        Ks, Kl = c["strike"][a], c["strike"][b]
        w = Ks - Kl
        half = ((c["ask"][a] - c["bid"][a]) + (c["ask"][b] - c["bid"][b])) / 2
        mid = c["mid"][a] - c["mid"][b]
        credit = mid - sp.slip * half
        base = dict(t=t, E=E, S=S, K_short=Ks, K_long=Kl, width=w, delta=float(-c["delta"][a]), iv=float(c["iv"][a]),
                    vol_s=int(c["volume"][a]), vol_l=int(c["volume"][b]), rs_s=float(c["rel_spread"][a]),
                    mid_credit=mid, credit=credit)
        if credit <= 0 or credit / w < sp.min_credit:
            rows.append({**base, "exit": "skip:no_credit"})
            continue
        if sp.max_cost is not None and half > sp.max_cost * mid:
            rows.append({**base, "exit": "skip:wide_market"})
            continue
        path, kind, exit_d, cost, SE = {t: mid}, None, None, None, None
        for j in range(i + 1, len(dates)):
            dj = dates[j]
            if dj >= E:
                if dj > E:      # 到期日不在日线里（数据缺口）：按到期前最后一个收盘结算
                    j -= 1
                SE = close[j]
                cost = max(Ks - SE, 0) - max(Kl - SE, 0)
                kind, exit_d = ("expiry_itm" if SE < Ks else "expiry_otm"), dates[j]
                path.pop(exit_d, None)
                break
            qs, ql = ch.quote(dj, E, Ks), ch.quote(dj, E, Kl)
            if qs is None or ql is None:
                path[dj] = path[max(path)]         # 缺报价：沿用上一个盯市值
                continue
            m = (qs[0] + qs[1] - ql[0] - ql[1]) / 2
            ex = min(max(m + sp.slip * ((qs[1] - qs[0]) + (ql[1] - ql[0])) / 2, 0.0), w)
            path[dj] = m
            if sp.tp is not None and ex <= (1 - sp.tp) * credit:
                kind = "tp"
            elif sp.sl is not None and ex - credit >= sp.sl * credit:
                kind = "sl"
            elif sp.stop_buf is not None and close[j] <= Ks * (1 + sp.stop_buf):
                kind = "stop"
            elif (E - dj).days <= sp.exit_dte:
                kind = "time"
            if kind:
                cost, exit_d = ex, dj
                del path[dj]
                break
        if kind is None:        # 数据在到期前结束：仍在场，按最后盯市值计
            rows.append({**base, "exit": "open", "exit_cost": path[max(path)], "hold": len(path),
                         "fees_open": 2 * sp.fee, "fees_close": 0.0})
            paths.append(path)
            continue
        legs_close = 2 if kind in ("tp", "sl", "stop", "time") else int(SE < Ks) + int(SE < Kl)   # np.bool_ 相加是"或"
        rows.append({**base, "exit_date": exit_d, "exit": kind, "exit_cost": cost, "hold": pos[exit_d] - i,
                     "fees_open": 2 * sp.fee, "fees_close": legs_close * sp.fee})
        paths.append(path)
    tr = pl.DataFrame(rows, infer_schema_length=None)
    if "exit_cost" not in tr.columns:
        return tr, paths
    return tr.with_columns(
        ((pl.col("credit") - pl.col("exit_cost")) * 100 - pl.col("fees_open") - pl.col("fees_close")).alias("pnl"),
        ((pl.col("width") - pl.col("credit")) * 100 + 2 * pl.col("fees_open")).alias("max_loss"),
        (pl.col("credit") / pl.col("width")).alias("credit_w"),
        (1 - pl.col("K_short") / pl.col("S")).alias("otm"),
    ).with_columns((pl.col("pnl") / pl.col("max_loss")).alias("ror")), paths


def csp_chains(ch: Chains) -> Chains:
    """每条链加一档 strike = 0 的虚拟 put（买卖价 ≈ 0、|delta| = 0）：长腿选它 = 现金担保 put（CSP），
    宽度 = 行权价，最大亏损 ≈ 行权价 × 100。这样 CSP 与 spread 走同一套选腿、止盈、盯市、仓位逻辑。"""
    out = Chains.__new__(Chains)
    out.exps = ch.exps
    zero = dict(strike=0.0, bid=0.0, ask=1e-12, mid=5e-13, volume=10 ** 9, rel_spread=2.0, delta=-0.0, iv=np.nan)
    out.by = {key: {k: np.concatenate([[zero[k]], c[k]]) for k in Chains.COLS} for key, c in ch.by.items()}
    return out


def as_csp(sp: Spec, notional: float = 1.0) -> Spec:
    """同一短腿规则的 CSP：长腿取虚拟 strike 0；在场名义本金合计 ≤ 权益 × notional，单笔 ≤ 其 1/4。"""
    return replace(sp, long_delta=0.0, min_vol_long=0, risk=notional / 4, max_risk=notional)


def csp_fees(tr: pl.DataFrame, fee: float) -> pl.DataFrame:
    """CSP 只有一条腿：佣金、盈亏、最大亏损按一条腿重算（make_trades 按两条腿收）。"""
    if "pnl" not in tr.columns:
        return tr
    x = pl.col("exit")
    tr = tr.with_columns(pl.when(x.str.starts_with("skip:")).then(None).otherwise(pl.lit(fee)).alias("fees_open"),
                         pl.when(x.is_in(["tp", "sl", "stop", "time", "expiry_itm"])).then(pl.lit(fee)).otherwise(0.0).alias("fees_close"))
    return tr.with_columns(
        ((pl.col("credit") - pl.col("exit_cost")) * 100 - pl.col("fees_open") - pl.col("fees_close")).alias("pnl"),
        ((pl.col("width") - pl.col("credit")) * 100 + 2 * pl.col("fees_open")).alias("max_loss"),
    ).with_columns((pl.col("pnl") / pl.col("max_loss")).alias("ror"))


def filled(tr: pl.DataFrame) -> pl.DataFrame:
    if "exit" not in tr.columns:        # 过滤条件一天都没满足：空表
        return tr
    return tr.filter(~pl.col("exit").str.starts_with("skip:"))


def trade_stats(tr: pl.DataFrame) -> dict:
    """每张 1 手的逐笔统计（不含仓位管理）。ror = 盈亏 / 每张最大亏损；
    ann_ror = Σ盈亏 / Σ(最大亏损 × 持有交易日) × 252，即风险资金按时间加权的单利年化。"""
    f = filled(tr).filter(pl.col("exit") != "open") if tr.height and "pnl" in tr.columns else pl.DataFrame()
    if f.is_empty():
        return {"attempts": tr.height, "n": 0}
    r = f["ror"].to_numpy()
    tail = np.sort(r)[: max(1, int(np.ceil(0.05 * len(r))))]
    return {
        "attempts": tr.height, "n": f.height, "fill_rate": f.height / tr.height, "win_rate": float((r > 0).mean()),
        "mean_ror": float(r.mean()), "worst": float(r.min()), "cvar5": float(tail.mean()),
        "credit_w": float(f["credit_w"].mean()), "delta": float(f["delta"].mean()), "otm": float(f["otm"].mean()),
        "width_pct": float((f["width"] / f["S"]).mean()), "hold": float(f["hold"].mean()),
        "tp_rate": float((f["exit"] == "tp").mean()), "loss_rate": float((f["pnl"] < 0).mean()),
        "max_loss_rate": float((f["ror"] < -0.9).mean()),
        "ann_ror": float(f["pnl"].sum() / (f["max_loss"] * f["hold"].clip(1)).sum() * 252),
    }


# ---------------------------------------------------------------- 账户

def _mark(path: dict, d: date) -> float:
    """d 当天的盯市值；d 不在路径里（回测末尾仍在场）就用 d 之前最后一个。"""
    return path[d] if d in path else path[max(k for k in path if k <= d)]


def simulate(tr: pl.DataFrame, paths: list[dict], daily: pl.DataFrame, sp: Spec, start: date, end: date,
             capital: float = 25_000.0) -> tuple[pl.DataFrame, pl.DataFrame]:
    """逐日：先结算当天退出的仓位，再按当时权益开新仓（张数取整），最后按中间价盯市。

    张数 n = floor(min(权益 × risk, 权益 × max_risk − 在场最大亏损) / 每张最大亏损)，n = 0 就不开。
    在场笔数到 max_open、或亏损平仓后 cooldown 个交易日内，也不开。
    返回 (逐日净值, 实际成交的逐笔表，含 n 与账户盈亏)。
    """
    trades = filled(tr).to_dicts()
    by_entry = {}
    for idx, r in enumerate(trades):
        by_entry.setdefault(r["t"], []).append(idx)
    days = daily.filter(pl.col("date").is_between(start, end)).sort("date")["date"].to_list()
    cash, open_, eq_rows, done, blocked = capital, {}, [], [], -1

    def liability(d):
        return sum(_mark(paths[x], d) * 100 * n for x, n in open_.items())

    def at_risk():
        return sum(trades[x]["max_loss"] * n for x, n in open_.items())

    for k, d in enumerate(days):
        for idx in [x for x in open_ if trades[x].get("exit_date") == d]:
            n, r = open_.pop(idx), trades[idx]
            cash -= r["exit_cost"] * 100 * n + r["fees_close"] * n
            done.append({**r, "n": n, "pnl_acct": r["pnl"] * n})
            if r["pnl"] < 0:                     # 当天起连续 cooldown 个交易日不开新仓（0 = 不停）
                blocked = max(blocked, k + sp.cooldown - 1)
        equity = cash - liability(d)
        for idx in by_entry.get(d, []):
            if k <= blocked or len(open_) >= sp.max_open:
                continue
            r = trades[idx]
            budget = min(equity * sp.risk, equity * sp.max_risk - at_risk())
            n = int(budget // r["max_loss"]) if budget > 0 else 0
            if n < 1:
                continue
            open_[idx] = n
            cash += r["credit"] * 100 * n - r["fees_open"] * n
        eq_rows.append((d, cash - liability(d), cash, len(open_), at_risk()))
    for idx, n in open_.items():        # 回测结束仍在场：按最后盯市值记一笔未实现
        r = trades[idx]
        done.append({**r, "n": n, "pnl_acct": None})
    eq = pl.DataFrame(eq_rows, orient="row", schema=[("date", pl.Date), ("equity", pl.Float64), ("cash", pl.Float64),
                                                      ("n_open", pl.Int64), ("at_risk", pl.Float64)])
    return eq, pl.DataFrame(done, infer_schema_length=None) if done else pl.DataFrame()


def metrics(eq: pl.DataFrame, acct: pl.DataFrame, capital: float = 25_000.0) -> dict:
    """账户级指标。收益按逐日净值算；Sharpe / Sortino 无风险利率取 0，年化按 252 个交易日。"""
    v = np.concatenate([[capital], eq["equity"].to_numpy()])
    days = eq["date"].to_list()
    days = [days[0]] + days                      # v[0] = 起始资金，记在第一天
    r = v[1:] / v[:-1] - 1
    years = len(r) / 252
    dd = v / np.maximum.accumulate(v) - 1
    i_trough = int(dd.argmin())
    i_peak = int(v[: i_trough + 1].argmax())
    longest, run = 0, 0
    for u in dd < 0:
        run = run + 1 if u else 0
        longest = max(longest, run)
    cagr = (v[-1] / capital) ** (1 / years) - 1 if v[-1] > 0 else -1.0
    downside = np.sqrt((np.minimum(r, 0) ** 2).mean())
    closed = acct.filter(pl.col("pnl_acct").is_not_null()) if acct.height else acct
    p = closed["pnl_acct"].to_numpy() if closed.height else np.array([])
    wins, losses = p[p > 0], p[p <= 0]
    m = monthly_returns(eq, capital)
    return {
        "start": eq["date"].min(), "end": eq["date"].max(), "final_equity": float(v[-1]),
        "total_return": float(v[-1] / capital - 1), "cagr": float(cagr), "ann_vol": float(r.std(ddof=1) * np.sqrt(252)),
        "sharpe": float(r.mean() / r.std(ddof=1) * np.sqrt(252)) if r.std() > 0 else float("nan"),
        "sortino": float(r.mean() / downside * np.sqrt(252)) if downside > 0 else float("nan"),
        "max_dd": float(dd.min()), "dd_peak": days[i_peak], "dd_trough": days[i_trough],
        "longest_dd_days": longest, "calmar": float(cagr / -dd.min()) if dd.min() < 0 else float("nan"),
        "best_month": float(m["m_ret"].max()), "worst_month": float(m["m_ret"].min()),
        "pos_months": f'{int((m["m_ret"] > 0).sum())}/{m.height}',
        "trades": int(len(p)), "win_rate": float((p > 0).mean()) if len(p) else float("nan"),
        "avg_win": float(wins.mean()) if len(wins) else 0.0, "avg_loss": float(losses.mean()) if len(losses) else 0.0,
        "profit_factor": float(wins.sum() / -losses.sum()) if losses.sum() < 0 else float("inf"),
        "worst_trade": float(p.min()) if len(p) else float("nan"),
        "fees": float((closed["fees_open"] + closed["fees_close"]).dot(closed["n"])) if closed.height else 0.0,
        "avg_contracts": float(closed["n"].mean()) if closed.height else float("nan"),
        "avg_hold": float(closed["hold"].mean()) if closed.height else float("nan"),
        "avg_at_risk": float((eq["at_risk"] / eq["equity"]).mean()),
    }


LABELS = {"final_equity": "期末权益", "total_return": "总收益", "cagr": "年化收益 CAGR", "ann_vol": "年化波动",
          "sharpe": "Sharpe", "sortino": "Sortino", "calmar": "Calmar", "max_dd": "最大回撤", "dd_peak": "回撤起点",
          "dd_trough": "回撤低点", "longest_dd_days": "最长水下（交易日）", "best_month": "最好月份",
          "worst_month": "最差月份", "pos_months": "正收益月份", "trades": "平仓笔数", "win_rate": "胜率",
          "avg_win": "平均盈利", "avg_loss": "平均亏损", "profit_factor": "盈亏因子", "worst_trade": "最差一笔",
          "fees": "佣金合计", "avg_contracts": "平均张数", "avg_hold": "平均持有（交易日）", "avg_at_risk": "平均风险占用"}
_PCT = {"total_return", "cagr", "ann_vol", "max_dd", "best_month", "worst_month", "win_rate", "avg_at_risk"}
_USD = {"final_equity", "avg_win", "avg_loss", "worst_trade", "fees"}


def metrics_table(cols: dict[str, dict]) -> pl.DataFrame:
    """{列名: metrics(...)} → 指标 × 列 的文字表（百分比、美元、日期各按各的格式）。"""
    def fmt(k, v):
        if not isinstance(v, float):
            return str(v)
        if np.isnan(v) or (k in _USD and v == 0 and k != "fees"):
            return "–"
        if np.isinf(v):
            return "∞"
        return f"{v:.1%}" if k in _PCT else f"${v:,.0f}" if k in _USD else f"{v:.2f}"
    return pl.DataFrame({"指标": list(LABELS.values()), **{c: [fmt(k, m[k]) for k in LABELS] for c, m in cols.items()}})


def monthly_returns(eq: pl.DataFrame, capital: float = 25_000.0) -> pl.DataFrame:
    """自然月收益：月末净值 / 上月末净值 − 1；第一个月相对起始资金。"""
    return (eq.group_by_dynamic("date", every="1mo").agg(pl.col("equity").last())
            .with_columns(pl.col("equity").pct_change().fill_null(pl.col("equity") / capital - 1).alias("m_ret")))


def drawdown(eq: pl.DataFrame, capital: float = 25_000.0) -> np.ndarray:
    """逐日回撤，高点含起始资金（与 metrics 的 max_dd 同口径）。"""
    v = np.concatenate([[capital], eq["equity"].to_numpy()])
    return (v / np.maximum.accumulate(v) - 1)[1:]


def buy_hold(daily: pl.DataFrame, start: date, end: date, capital: float = 25_000.0) -> pl.DataFrame:
    """同期满仓持有标的，第一天收盘买入（与策略第一次能开仓的时点相同）。列与 simulate 的净值表一致，可直接进 metrics。"""
    d = daily.filter(pl.col("date").is_between(start, end)).sort("date")
    v = capital * d["close"] / d["close"][0]
    return pl.DataFrame({"date": d["date"], "equity": v, "cash": 0.0, "n_open": 0, "at_risk": v})


# ---------------------------------------------------------------- 最终参数与报告
# 选参过程、两段指标、否掉的方向：.agents/notes/implemented/feature/2026-09-26-soxl-put-credit-spread-account-backtest.md
# 21 天 / 止盈 70% 与 spread vs CSP：.agents/notes/implemented/feature/2026-09-26-put-spread-vs-csp-per-round.md

DEV = (date(2024, 1, 2), date(2025, 9, 24))        # 研发段
REPORT = (date(2025, 9, 25), date(2026, 9, 24))    # 报告段：近 1 年
FINAL = Spec(dte=(18, 21, 25), delta=0.30, long_delta=0.10, min_vol=200, min_vol_long=50, max_rel_spread=0.20,
             slip=0.5, tp=0.7, sl=None, risk=0.08, max_risk=0.40)
FINAL_VRP = 0.15                                   # 只在 iv_atm − rv20 ≥ 0.15 的收盘开仓；None = 不过滤


def allow_dates(feats: pl.DataFrame, vrp_min: float | None) -> set[date] | None:
    return None if vrp_min is None else set(feats.filter(pl.col("vrp") >= vrp_min)["date"].to_list())


def backtest(ch: Chains, daily: pl.DataFrame, feats: pl.DataFrame, sp: Spec = FINAL, vrp_min: float | None = FINAL_VRP,
             period: tuple[date, date] = REPORT, capital: float = 25_000.0):
    """VRP 过滤 → 逐笔 → 账户。返回 (逐笔表含跳过行, 逐日净值, 实际成交表)。"""
    a, b = period
    tr, paths = make_trades(ch, daily, sp, a, b, allow=allow_dates(feats, vrp_min))
    eq, acct = simulate(tr, paths, daily, sp, a, b, capital)
    return tr, eq, acct


def backtest_csp(ch_csp: Chains, daily: pl.DataFrame, feats: pl.DataFrame, sp: Spec = FINAL, notional: float = 1.0,
                 vrp_min: float | None = FINAL_VRP, period: tuple[date, date] = REPORT, capital: float = 25_000.0):
    """同一开仓日、同一短腿的 CSP 对照（ch_csp = csp_chains(ch)）。返回 (逐笔表, 逐日净值, 实际成交表)。"""
    a, b = period
    sp = as_csp(sp, notional)
    tr, paths = make_trades(ch_csp, daily, sp, a, b, allow=allow_dates(feats, vrp_min))
    tr = csp_fees(tr, sp.fee)
    eq, acct = simulate(tr, paths, daily, sp, a, b, capital)
    return tr, eq, acct


def sweep(ch: Chains, daily: pl.DataFrame, feats: pl.DataFrame, variants: list[tuple[str, dict]],
          periods=(("dev", DEV), ("rep", REPORT)), base: Spec = FINAL, vrp_min: float | None = FINAL_VRP,
          capital: float = 25_000.0) -> pl.DataFrame:
    """每次只改一处（其余取 base），两段各算账户指标。variants = [(标签, {Spec 字段, 或 "vrp": 阈值})]。"""
    rows = []
    for label, kw in variants:
        kw = dict(kw)
        v = kw.pop("vrp", vrp_min)
        row = {"variant": label}
        for name, per in periods:
            _, eq, acct = backtest(ch, daily, feats, replace(base, **kw), v, per, capital)
            m = metrics(eq, acct, capital)
            row |= {f"{k}_{name}": m[k] for k in ("total_return", "cagr", "max_dd", "sharpe", "trades")}
        rows.append(row)
    return pl.DataFrame(rows)


def round_stats(acct: pl.DataFrame, ch: Chains, sp: Spec = FINAL) -> pl.DataFrame:
    """每一轮开仓的收益与安全边际（每张口径，已扣开仓佣金）。

    spread_roc = (权利金 − 开仓佣金) / 最大亏损：到期归零时这一轮赚多少；
    csp_roc = 同一短腿单卖（现金担保 put）的 (权利金 − 佣金) / (行权价 × 100)，成交口径相同；
    otm / be_otm / long_otm = 短腿、盈亏平衡点、长腿在现价下方多远。
    """
    a = acct.filter(pl.col("pnl_acct").is_not_null())
    csp = []
    for r in a.iter_rows(named=True):
        c = ch.by[(r["t"], r["E"])]
        i = int(np.searchsorted(c["strike"], r["K_short"]))
        credit = c["mid"][i] - sp.slip * (c["ask"][i] - c["bid"][i]) / 2
        csp.append((credit * 100 - sp.fee) / (r["K_short"] * 100))
    return a.with_columns(
        ((pl.col("credit") * 100 - pl.col("fees_open")) / pl.col("max_loss")).alias("spread_roc"),
        pl.Series("csp_roc", csp),
        (1 - (pl.col("K_short") - pl.col("credit")) / pl.col("S")).alias("be_otm"),
        (1 - pl.col("K_long") / pl.col("S")).alias("long_otm"),
        (pl.col("width") / pl.col("S")).alias("width_pct"))


# ---------------------------------------------------------------- 图（配色与 margin.py 相同；三色 all-pairs 已过 dataviz 校验）

EXITS = {"tp": ("止盈", BLUE), "expiry_otm": ("到期价外", ORANGE), "expiry_itm": ("到期价内", AQUA)}   # 固定顺序 = 固定配色
BASE_LINE = "#c3c2b7"
TOP = 90            # 标题与图例各占一行，margin._layout 的 60 会让两者重叠


def fig_equity(eq: pl.DataFrame, bench: pl.DataFrame | None = None, bench_name: str = "买入持有",
               capital: float = 25_000.0, title: str = "") -> go.Figure:
    """上：账户权益（对数纵轴，涨跌幅可直接比）；下：回撤。两张子图，不共用纵轴。"""
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.68, 0.32], vertical_spacing=0.05)
    lo, hi = np.inf, 0.0
    for df, name, color in ((eq, "put spread", BLUE), (bench, bench_name, ORANGE)):
        if df is None:
            continue
        v = df["equity"].to_numpy()
        lo, hi = min(lo, v.min()), max(hi, v.max())
        fig.add_trace(go.Scatter(x=df["date"], y=v, mode="lines", line=dict(color=color, width=2), name=name,
                                 legendgroup=name, hovertemplate="$%{y:,.0f}"), row=1, col=1)
        fig.add_trace(go.Scatter(x=df["date"], y=drawdown(df, capital), mode="lines", line=dict(color=color, width=2),
                                 name=name, legendgroup=name, showlegend=False, hovertemplate="%{y:.1%}"), row=2, col=1)
        fig.add_annotation(x=df["date"][-1], y=np.log10(v[-1]), text=f"${v[-1]:,.0f}", xanchor="left", xshift=4,
                           showarrow=False, font=dict(color=INK2, size=11), row=1, col=1)
    ticks = [t * 10 ** k for k in range(3, 8) for t in (1, 1.5, 2, 3, 5, 7.5)]
    ticks = [t for t in ticks if lo / 1.1 <= t <= hi * 1.1]
    _layout(fig, title or "账户权益与回撤", "", "")
    fig.update_yaxes(title="权益（美元，对数）", type="log", tickvals=ticks, tickformat="$,.0f", row=1, col=1)
    fig.update_yaxes(title="回撤", tickformat=".0%", row=2, col=1)
    fig.update_layout(hovermode="x unified", height=560, margin=dict(t=TOP, r=80))
    return fig


def fig_monthly(eq: pl.DataFrame, capital: float = 25_000.0, title: str = "") -> go.Figure:
    m = monthly_returns(eq, capital)
    fig = go.Figure(go.Bar(x=m["date"].dt.strftime("%Y-%m"), y=m["m_ret"], marker=dict(color=BLUE, cornerradius=4),
                           hovertemplate="%{x}: %{y:.1%}<extra></extra>"))
    fig.add_hline(y=0, line=dict(color=BASE_LINE, width=1))
    fig.update_layout(bargap=0.55)
    return _layout(fig, title or "月度收益", "", "月收益", pct_y=True).update_layout(margin=dict(t=TOP))


def fig_trades(acct: pl.DataFrame, title: str = "") -> go.Figure:
    """逐笔账户盈亏（美元，已乘张数），横轴平仓日，颜色 = 平仓方式。"""
    a = acct.filter(pl.col("pnl_acct").is_not_null())
    fig = go.Figure()
    for k in list(EXITS) + sorted(set(a["exit"].to_list()) - set(EXITS)):
        t = a.filter(pl.col("exit") == k)
        if t.is_empty():
            continue
        name, color = EXITS.get(k, (k, INK2))
        fig.add_trace(go.Scatter(
            x=t["exit_date"], y=t["pnl_acct"], mode="markers", name=f"{name}（{t.height} 笔）",
            marker=dict(size=9, color=color, line=dict(color="white", width=2)),
            customdata=list(zip(t["t"].cast(pl.String), t["S"], t["K_short"], t["K_long"], t["n"], t["credit"])),
            hovertemplate="开仓 %{customdata[0]}，现价 %{customdata[1]:.2f}<br>卖 %{customdata[2]} / 买 %{customdata[3]}"
                          " × %{customdata[4]} 张，权利金 %{customdata[5]:.2f}<br>盈亏 $%{y:,.0f}<extra>" + name + "</extra>"))
    fig.add_hline(y=0, line=dict(color=BASE_LINE, width=1))
    return _layout(fig, title or "逐笔盈亏（账户口径）", "平仓日", "美元").update_layout(margin=dict(t=TOP))
