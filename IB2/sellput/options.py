"""Sell put / put spread 日频回测：ThetaData 免费档期权 EOD（17:15 ET 收盘盘口）。

口径与取舍：.agents/notes/implemented/feature/2026-09-26-sell-put-safety-margin-research.md
日频只能在收盘开仓、在之后每个收盘检查止盈；1-min 盘口回测是阶段 2 的后续。
"""
from __future__ import annotations

import math
from datetime import date
from statistics import NormalDist

import numpy as np
import plotly.graph_objects as go
import polars as pl

from margin import AQUA, BLUE, ORANGE, _layout, expiry_calendar
from thetadl import load_range  # margin 已把 IB2/download 加进 sys.path

_N = NormalDist().cdf


def _bs_price(spot: float, strike: float, T: float, r: float, sigma: float, q: float = 0.0, right: str = "C") -> float:
    """欧式 BS 价（连续股息率 q）；T ≤ 0 或 sigma ≤ 0 给内在价值。逐位同仓库外 IB/option_pricing.bs_price 的价格。"""
    right = right.upper()[:1]
    if T <= 0 or sigma <= 0:
        return max(spot - strike, 0.0) if right == "C" else max(strike - spot, 0.0)
    sq = sigma * math.sqrt(T)
    d1 = (math.log(spot / strike) + (r - q + 0.5 * sigma * sigma) * T) / sq
    d2 = d1 - sq
    dfr, dfq = math.exp(-r * T), math.exp(-q * T)
    if right == "C":
        return spot * dfq * _N(d1) - strike * dfr * _N(d2)
    return strike * dfr * _N(-d2) - spot * dfq * _N(-d1)


def implied_vol(price: float, spot: float, strike: float, T: float, r: float, q: float = 0.0, right: str = "C",
                lo: float = 1e-4, hi: float = 5.0, tol: float = 1e-10) -> float:
    """对价格二分反解 IV（逐位同 IB/option_pricing.implied_vol，搬进 IB2 去掉仓库外依赖，issue #58）。
    nan = [lo, hi] 里没有根：价格 ≤ 折现内在价值，或 price ≥ BS(hi) / ≤ BS(lo)。"""
    if T <= 0 or price != price:
        return float("nan")
    discounted_intrinsic = (max(spot * math.exp(-q * T) - strike * math.exp(-r * T), 0.0) if right.upper()[:1] == "C"
                            else max(strike * math.exp(-r * T) - spot * math.exp(-q * T), 0.0))
    if price <= discounted_intrinsic + 1e-12:
        return float("nan")
    if price >= _bs_price(spot, strike, T, r, hi, q, right) or price <= _bs_price(spot, strike, T, r, lo, q, right):
        return float("nan")
    for _ in range(300):
        mid = 0.5 * (lo + hi)
        if _bs_price(spot, strike, T, r, mid, q, right) > price:
            hi = mid
        else:
            lo = mid
        if hi - lo < tol:
            break
    return 0.5 * (lo + hi)


def load_put_eod(ticker: str, start: date, end: date, max_dte: int = 16, *, download=True) -> pl.DataFrame:
    """[start, end] 内每天、到期 ≤ max_dte 自然日的全部 put 的 EOD 盘口，最多到美东昨天。
    从 hive option_eod 分区的原始 put 或 call+put 超集生成内存视图，不保存派生子集；download=False 严格离线。"""
    return load_range("put-eod", ticker, start, end, {"max_dte": max_dte}, download=download).sort("date", "expiration", "strike")


# ---------------------------------------------------------------- 回测

def _chains(puts: pl.DataFrame) -> dict:
    """(date, expiration) -> (strikes 升序, bid, ask)"""
    out = {}
    for (d, e), g in puts.partition_by("date", "expiration", as_dict=True).items():
        g = g.sort("strike")
        out[(d, e)] = (g["strike"].to_numpy(), g["bid"].to_numpy(), g["ask"].to_numpy())
    return out


def _quote(chain, k):
    if chain is None:
        return None
    s, b, a = chain
    i = np.searchsorted(s, k)
    return (b[i], a[i]) if i < len(s) and s[i] == k else None


def backtest(daily: pl.DataFrame, puts: pl.DataFrame, m: float, width: float | None, h: int,
             start: date | None = None, iv_min: float = 0.0, tp: float = 0.8, fill: str = "market",
             fee: float = 0.0, r: float = 0.04, weekly_only: bool = True, _chains_cache: dict | None = None
             ) -> pl.DataFrame:
    """每个交易日收盘开一笔，到期日 = 其后第 h 个交易日（须是挂牌到期日）。逐笔一行。

    m      短腿行权价 ≤ 收盘价 × (1 - m)，取最近的挂牌行权价
    width  None = 现金担保 put（CSP）；> 0 = 长腿行权价 ≤ 短腿 - width 美元；0 < width < 1 视为按现价比例
    fill   market：卖在 bid、买在 ask；平仓付 ask_s - bid_l。mid：都按中间价（收益上限）
    tp     之后每个收盘若平仓成本 ≤ (1 - tp) × 开仓权利金 → 按该成本平仓；到期日不查止盈，按收盘价结算
    fee    每张每条腿每次成交的佣金（美元）；到期作废/被行权不计
    """
    d = daily.sort("date")
    dates, close = d["date"].to_list(), d["close"].to_numpy()
    listed = set(puts["expiration"].unique().to_list())
    exps = set(expiry_calendar(dates)) & listed if weekly_only else listed
    ch = _chains_cache if _chains_cache is not None else _chains(puts)
    rows = []

    def skip(reason, Ks=None, Kl=None, credit=None, iv=None):
        """跳过的开仓也留一行（exit = skip:<原因>），成交率和选择偏差才看得见。"""
        rows.append((t, E, h, S, Ks, Kl, None, None, None, None, credit, iv, None, "skip:" + reason,
                     None, None, None, None, None))

    for i, t in enumerate(dates):
        if (start and t < start) or i + h >= len(dates) or dates[i + h] not in exps:
            continue
        E, S = dates[i + h], close[i]
        chain = ch.get((t, E))
        if chain is None:
            skip("no_chain")
            continue
        strikes = chain[0]
        ks = strikes[strikes <= S * (1 - m)]
        if len(ks) == 0:
            skip("no_strike")
            continue
        Ks = ks[-1]
        bs, as_ = _quote(chain, Ks)
        if width is None:
            Kl, bl, al = None, 0.0, 0.0
        else:
            w = width * S if width < 1 else width
            kl = strikes[strikes <= Ks - w + 1e-9]
            if len(kl) == 0:
                skip("no_long_strike", Ks)
                continue
            Kl = kl[-1]
            bl, al = _quote(chain, Kl)
        mid_s, mid_l = (bs + as_) / 2, (bl + al) / 2
        credit = bs - al if fill == "market" else mid_s - mid_l
        iv = implied_vol(mid_s, S, Ks, max((E - t).days, 1) / 365, r, 0.0, "P") if mid_s > 0 else float("nan")
        if bs <= 0 or credit <= 0:
            skip("no_credit", Ks, Kl, credit, iv)
            continue
        if iv_min > 0 and not (iv >= iv_min):          # 反解不出 IV（nan）时过滤器视为不通过
            skip("iv_filter", Ks, Kl, credit, iv)
            continue
        legs = 1 if Kl is None else 2
        exit_i, exit_cost, kind = i + h, None, None
        for j in range(i + 1, i + h):
            qs, ql = _quote(ch.get((dates[j], E)), Ks), (_quote(ch.get((dates[j], E)), Kl) if Kl is not None else (0.0, 0.0))
            if qs is None or ql is None:
                continue
            cost = qs[1] - ql[0] if fill == "market" else (sum(qs) - sum(ql)) / 2
            if cost <= (1 - tp) * credit:
                exit_i, exit_cost, kind = j, max(cost, 0.0), "tp"
                break
        if exit_cost is None:
            SE = close[i + h]
            exit_cost = max(Ks - SE, 0) - (max(Kl - SE, 0) if Kl is not None else 0)
            kind = "expiry_itm" if SE < Ks else "expiry_otm"
        fees = fee * legs * (2 if kind == "tp" else 1)
        pnl = (credit - exit_cost) * 100 - fees
        capital = Ks * 100 if Kl is None else (Ks - Kl - credit) * 100
        rows.append((t, E, h, S, Ks, Kl, bs, as_, bl, al, credit, iv, dates[exit_i], kind, exit_cost,
                     fees, pnl, capital, exit_i - i))
    df = pl.DataFrame(rows, orient="row", schema=[
        ("t", pl.Date), ("E", pl.Date), ("h", pl.Int64), ("S", pl.Float64), ("K_short", pl.Float64),
        ("K_long", pl.Float64), ("bid_s", pl.Float64), ("ask_s", pl.Float64), ("bid_l", pl.Float64),
        ("ask_l", pl.Float64), ("credit", pl.Float64), ("iv", pl.Float64), ("exit_date", pl.Date),
        ("exit", pl.String), ("exit_cost", pl.Float64), ("fees", pl.Float64), ("pnl", pl.Float64),
        ("capital", pl.Float64), ("hold", pl.Int64)])
    return df.with_columns((pl.col("pnl") / pl.col("capital")).alias("ret"),
                           (pl.col("fees") / (pl.col("credit") * 100)).alias("fee_share"),
                           (1 - pl.col("K_short") / pl.col("S")).alias("otm"))


def filled(tr: pl.DataFrame) -> pl.DataFrame:
    return tr.filter(~pl.col("exit").str.starts_with("skip:"))


def summarize(tr: pl.DataFrame) -> dict:
    """ann_ret = Σpnl / Σ(capital × 持有交易日) × 252：资金-时间加权，相当于每天错开开一笔、资金不闲置。"""
    attempts = tr.height
    tr = filled(tr)
    if tr.is_empty():
        return {"attempts": attempts, "n": 0}
    r = tr["ret"].to_numpy()
    tail = np.sort(r)[: max(1, int(np.ceil(0.05 * len(r))))]
    cap_days = (tr["capital"] * tr["hold"]).sum()
    return {
        "attempts": attempts, "n": tr.height, "fill_rate": tr.height / attempts,
        "weeks": tr["E"].n_unique(), "win_rate": float((r > 0).mean()),
        "mean_ret": float(r.mean()), "median_ret": float(np.median(r)),
        "skew": float(((r - r.mean()) ** 3).mean() / r.std() ** 3) if r.std() > 0 else float("nan"),
        "worst": float(r.min()), "cvar5": float(tail.mean()), "avg_hold": float(tr["hold"].mean()),
        "tp_rate": float((tr["exit"] == "tp").mean()), "itm_rate": float((tr["exit"] == "expiry_itm").mean()),
        "avg_otm": float(tr["otm"].mean()), "avg_iv": float(tr["iv"].mean()),
        "fee_share": float(tr["fee_share"].mean()),
        "ann_ret": float(tr["pnl"].sum() / cap_days * 252) if cap_days > 0 else float("nan"),
    }


def grid(daily: pl.DataFrame, puts: pl.DataFrame, ms, widths, hs, start: date | None = None, **kw) -> pl.DataFrame:
    ch = _chains(puts)
    out = []
    for m in ms:
        for w in widths:
            for h in hs:
                s = summarize(backtest(daily, puts, m, w, h, start=start, _chains_cache=ch, **kw))
                out.append({"m": m, "width": "CSP" if w is None else str(w), "h": h, **s})
    return pl.DataFrame(out, infer_schema_length=None)


# ---------------------------------------------------------------- 图

def fig_equity(trades: dict[str, pl.DataFrame], title: str = "") -> go.Figure:
    """各配置按平仓日累计的每手盈亏（美元）。不同配置占用资金不同，只比形状与回撤，不比高度。"""
    fig = go.Figure()
    for (name, tr), color in zip(trades.items(), [BLUE, ORANGE, AQUA]):
        t = filled(tr).sort("exit_date").with_columns(pl.col("pnl").cum_sum().alias("cum"))
        fig.add_trace(go.Scatter(x=t["exit_date"], y=t["cum"], mode="lines", line=dict(color=color, width=2),
                                 name=name, hovertemplate=name + "<br>%{x}: 累计 %{y:.0f} 美元<extra></extra>"))
    return _layout(fig, title or "累计盈亏（每笔 1 手，按平仓日）", "平仓日", "美元")


def fig_ret_hist(tr: pl.DataFrame, title: str = "") -> go.Figure:
    r = filled(tr)["ret"]
    fig = go.Figure(go.Histogram(x=r, nbinsx=60, marker=dict(color=BLUE, line=dict(color="white", width=1)),
                                 hovertemplate="%{x:.1%}: %{y} 笔<extra></extra>"))
    return _layout(fig, title or "逐笔资金收益率分布", "每笔收益 / 占用资金", "笔数", pct_x=True)


def fig_fee_share(tab: pl.DataFrame, title: str = "") -> go.Figure:
    """fee_table 的输出：spread 宽度 vs 佣金占权利金比例。"""
    fig = go.Figure(go.Bar(x=tab["width"], y=tab["fee_share"], marker=dict(color=BLUE, cornerradius=4),
                           text=[f"{v:.0%}" for v in tab["fee_share"]], textposition="outside",
                           hovertemplate="宽度 %{x}: 佣金占权利金 %{y:.1%}<extra></extra>"))
    return _layout(fig, title or "佣金吃掉多少权利金（按 spread 宽度）", "spread 宽度", "佣金 / 权利金", pct_y=True)
