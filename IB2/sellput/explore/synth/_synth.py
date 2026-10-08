"""合成期权：VXN 代理 → 7 天 ATM IV → 用真实期权链拟合的曲面（偏斜 + 期限）给任意行权价 / 期限定价，
买卖价差按真实数据的 |Δ|×期限中位数。用来把 put spread 回测延伸到 2010 年起（含 2011、2015、2018、2020、2022）。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
import numpy as np
import polars as pl
from scipy.special import ndtr
from _base import *
from _yf import yf_close

R = 0.04
PX = 50.0          # 合成交易的标的价归一（美元）

def bs_put(S, K, T, sig):
    sq = sig * np.sqrt(T)
    d1 = (np.log(S / K) + (R + 0.5 * sig ** 2) * T) / sq
    return K * np.exp(-R * T) * ndtr(-(d1 - sq)) - S * ndtr(-d1)

def put_delta(S, K, T, sig):
    sq = sig * np.sqrt(T)
    return ndtr((np.log(S / K) + (R + 0.5 * sig ** 2) * T) / sq) - 1

def proxy_frame(t):
    """日线 + 代理特征：rv20、log vxn、SOX/QQQ 60 日波动比。"""
    y = yf_close(t).select("date", "close")
    vxn = yf_close("^VXN").select("date", (pl.col("close") / 100).alias("vxn"))
    qqq = yf_close("QQQ").select("date", pl.col("close").alias("qqq"))
    sox = yf_close("^SOX").select("date", pl.col("close").alias("sox"))
    lr = lambda c: pl.col(c).log().diff()
    return (y.join(vxn, on="date").join(qqq, on="date").join(sox, on="date").sort("date")
            .with_columns((lr("close").rolling_std(20) * np.sqrt(252)).alias("rv20"),
                          (lr("sox").rolling_std(60) * np.sqrt(252)).alias("rv60_sox"),
                          (lr("qqq").rolling_std(60) * np.sqrt(252)).alias("rv60_qqq")))

PROXY_COLS = {"SOXL": ["vxn", "rv60_sox", "rv60_qqq"], "TQQQ": ["vxn", "rv20"]}

class Surface:
    def __init__(self, t, q, feats):
        self.t = t
        pf = proxy_frame(t)
        d = pf.join(feats.select("date", "iv_atm"), on="date", how="inner").drop_nulls()
        cols = PROXY_COLS[t]
        X = np.column_stack([np.ones(d.height)] + [np.log(d[c].to_numpy()) for c in cols])
        self.b_atm, *_ = np.linalg.lstsq(X, np.log(d["iv_atm"].to_numpy()), rcond=None)
        # 曲面：log(IV/iv7) ~ m, m², logT, m·logT, L, m·L, logT·L，m = ln(K/S)/√T，L = log iv7 − 中位数
        z = (q.join(feats.select("date", "iv_atm"), on="date").filter(
            (pl.col("dte") >= 3) & (pl.col("dte") <= 45) & pl.col("iv").is_finite() & (pl.col("delta").abs().is_between(0.02, 0.55))
            & (pl.col("strike") < pl.col("S") * 1.02) & pl.col("iv_atm").is_finite()))
        T = z["dte"].to_numpy() / 365
        m = np.log(z["strike"].to_numpy() / z["S"].to_numpy()) / np.sqrt(T)
        L0 = float(np.median(np.log(z["iv_atm"].to_numpy())))
        self.L0 = L0
        L = np.log(z["iv_atm"].to_numpy()) - L0
        Z = self._design(m, np.log(T), L)
        y = np.log(z["iv"].to_numpy() / z["iv_atm"].to_numpy())
        self.b_s, *_ = np.linalg.lstsq(Z, y, rcond=None)
        res = y - Z @ self.b_s
        self.r2 = 1 - res.var() / y.var()
        # 相对价差：按 |Δ| × 期限分格的中位数
        ad = np.abs(z["delta"].to_numpy()); dte = z["dte"].to_numpy(); rs = z["rel_spread"].to_numpy()
        self.ad_bins = np.array([0, .05, .10, .15, .20, .25, .30, .35, .40, .60])
        self.dte_bins = np.array([0, 7, 14, 21, 30, 46])
        self.rs = np.full((len(self.ad_bins) - 1, len(self.dte_bins) - 1), np.nan)
        for i in range(len(self.ad_bins) - 1):
            for j in range(len(self.dte_bins) - 1):
                k = (ad >= self.ad_bins[i]) & (ad < self.ad_bins[i + 1]) & (dte > self.dte_bins[j]) & (dte <= self.dte_bins[j + 1]) & np.isfinite(rs)
                self.rs[i, j] = np.median(rs[k]) if k.sum() > 30 else np.nan
        self.rs = np.where(np.isnan(self.rs), np.nanmax(self.rs), self.rs)

    @staticmethod
    def _design(m, lT, L):
        return np.column_stack([np.ones_like(m), m, m ** 2, lT, m * lT, L, m * L, lT * L, m ** 2 * L])

    k = 1.0            # IV 整体倍数：用 2023 年后的真实权利金 / 宽度校准（calibrate_k）

    def iv7(self, row):
        x = np.array([1.0] + [np.log(row[c]) for c in PROXY_COLS[self.t]])
        return float(self.k * np.exp(x @ self.b_atm))

    def iv(self, S, K, T, iv7):
        m = np.log(K / S) / np.sqrt(T)
        L = np.log(iv7) - self.L0
        Z = self._design(np.atleast_1d(m), np.atleast_1d(np.log(T)) * np.ones_like(np.atleast_1d(m)), np.atleast_1d(L) * np.ones_like(np.atleast_1d(m)))
        return iv7 * np.exp(Z @ self.b_s)

    def rel_spread(self, adelta, dte):
        i = np.clip(np.searchsorted(self.ad_bins, adelta, side="right") - 1, 0, len(self.ad_bins) - 2)
        j = np.clip(np.searchsorted(self.dte_bins, dte, side="left") - 1, 0, len(self.dte_bins) - 2)
        return self.rs[i, j]


def fridays_after(d0, lo, hi, tgt):
    """[d0+lo, d0+hi] 里离 d0+tgt 最近的周五（周期权到期）。"""
    from datetime import timedelta
    best = None
    for k in range(lo, hi + 1):
        e = d0 + timedelta(days=k)
        if e.weekday() == 4 and (best is None or abs(k - tgt) < abs((best - d0).days - tgt)):
            best = e
    return best


def strike_for_delta(S, T, iv7, surf, target, grid_step=None):
    """目标 |Δ| 的行权价（在 0.3S–S 的细网格上找，IV 取曲面）。"""
    Ks = np.linspace(0.25 * S, S, 1500)
    v = surf.iv(S, Ks, T, iv7)
    dl = -put_delta(S, Ks, T, v)
    i = int(np.argmin(np.abs(dl - target)))
    return float(Ks[i]), float(v[i]), float(dl[i])


def synth_trades(t, surf, pf, sp, start, end, allow=None):
    """与 SP.make_trades 同口径的合成逐笔（每张），allow = 放行的开仓日集合。返回 (逐笔表, 路径列表)。"""
    d = pf.filter(pl.col("date").is_between(start, date(2026, 12, 31))).sort("date").drop_nulls(PROXY_COLS[t] + ["rv20"])
    dates = d["date"].to_list(); close = d["close"].to_numpy()
    iv7 = np.array([surf.iv7(r) for r in d.select(PROXY_COLS[t]).iter_rows(named=True)])
    pos = {x: i for i, x in enumerate(dates)}
    rows, paths = [], []
    lo, tgt, hi = sp.dte
    for i, t0 in enumerate(dates):
        if t0 < start or t0 > end or (allow is not None and t0 not in allow):
            continue
        E = fridays_after(t0, lo, hi, tgt)
        if E is None or E > dates[-1]:
            continue
        sc = PX / close[i]                      # 复权价早年只有几美分，佣金会淹没权利金 → 每笔按开仓价归一到 PX 美元
        S = close[i] * sc; T = (E - t0).days / 365
        Ks, vs, ds = strike_for_delta(S, T, iv7[i], surf, sp.delta)
        if sp.long_delta == 0.0:                       # CSP：长腿 = 行权价 0 的虚拟 put
            Kl, vl, dl_ = 1e-6, vs, 0.0
        elif sp.long_delta is not None:
            Kl, vl, dl_ = strike_for_delta(S, T, iv7[i], surf, sp.long_delta)
        else:
            Kl = Ks - sp.width * S; vl = float(surf.iv(S, Kl, T, iv7[i])[0]); dl_ = float(-put_delta(S, Kl, T, vl))
        if Kl >= Ks:
            continue
        ms, ml = bs_put(S, Ks, T, vs), bs_put(S, Kl, T, vl)
        hs = ms * surf.rel_spread(ds, (E - t0).days) / 2 + ml * surf.rel_spread(dl_, (E - t0).days) / 2
        mid = ms - ml; credit = mid - sp.slip * hs; w = Ks - Kl
        if credit <= 0:
            continue
        path, kind, exit_d, cost, SE = {t0: mid}, None, None, None, None
        for j in range(i + 1, len(dates)):
            dj = dates[j]
            if dj >= E:
                if dj > E:
                    j -= 1
                SE = close[j] * sc
                cost = max(Ks - SE, 0) - max(Kl - SE, 0)
                kind, exit_d = ("expiry_itm" if SE < Ks else "expiry_otm"), dates[j]
                path.pop(exit_d, None)
                break
            Tj = max((E - dj).days, 0.5) / 365
            Sj = close[j] * sc
            v = surf.iv(Sj, np.array([Ks, max(Kl, 1e-3 * Sj)]), Tj, iv7[j])
            p = bs_put(Sj, np.array([Ks, Kl]), Tj, v)
            dd = -put_delta(Sj, np.array([Ks, Kl]), Tj, v)
            m = p[0] - p[1]
            hsj = p[0] * surf.rel_spread(dd[0], (E - dj).days) / 2 + p[1] * surf.rel_spread(dd[1], (E - dj).days) / 2
            ex = min(max(m + sp.slip * hsj, 0.0), w)
            path[dj] = m
            if sp.tp is not None and ex <= (1 - sp.tp) * credit:
                kind = "tp"
            elif (E - dj).days <= sp.exit_dte:
                kind = "time"
            if kind:
                cost, exit_d = ex, dj
                del path[dj]
                break
        if kind is None:
            continue
        legs_close = 2 if kind in ("tp", "time") else int(SE < Ks) + int(SE < Kl)
        rows.append(dict(t=t0, E=E, S=S, K_short=Ks, K_long=Kl, width=w, delta=ds, iv=vs, credit=credit, mid_credit=mid,
                         exit_date=exit_d, exit=kind, exit_cost=cost, hold=pos[exit_d] - i, fees_open=2 * sp.fee,
                         fees_close=legs_close * sp.fee, iv7=iv7[i], rv20=float(d["rv20"][i])))
        paths.append(path)
    tr = pl.DataFrame(rows)
    if tr.is_empty():
        return tr, paths
    tr = tr.with_columns(
        ((pl.col("credit") - pl.col("exit_cost")) * 100 - pl.col("fees_open") - pl.col("fees_close")).alias("pnl"),
        ((pl.col("width") - pl.col("credit")) * 100 + 2 * pl.col("fees_open")).alias("max_loss"),
        (pl.col("credit") / pl.col("width")).alias("credit_w"), (1 - pl.col("K_short") / pl.col("S")).alias("otm"),
    ).with_columns((pl.col("pnl") / pl.col("max_loss")).alias("ror"))
    return tr.with_row_index("pid").with_columns(pl.lit(t).alias("ticker")), paths


def proxy_allow(t, surf, pf, thr=0.15, kind="diff"):
    d = pf.drop_nulls(PROXY_COLS[t] + ["rv20"])
    iv7 = np.array([surf.iv7(r) for r in d.select(PROXY_COLS[t]).iter_rows(named=True)])
    v = iv7 - d["rv20"].to_numpy() if kind == "diff" else iv7 / d["rv20"].to_numpy()
    return set(np.array(d["date"].to_list(), dtype=object)[v >= thr].tolist()), d.with_columns(pl.Series("iv7", iv7))
