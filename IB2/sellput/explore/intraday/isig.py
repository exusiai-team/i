"""訊號面板：现行与新档用到的 IWM 流，开仓日 10:00 → 15:50 每 10 分钟各开一笔（盘中当时的链选腿），
连同该分钟看得见的盘中特征一起存下，给 s7_signal.py 做"按訊號择时开仓 / 跳过 / 平仓"的研究。

每个 (流, 开仓日, 分钟) 一行（out/sig_IWM.parquet）：
  结果  ret05 / ret10 = 持有到期（到期日 15:50 IBKR 规则）每 1 美元风险的收益（slip 0.5 / 1.0）；
        ds35 / ds50 / ds65 = 同一笔加 Δ 止损（短腿 |Δ| ≥ p 连续 2 分钟就平；Δ 用开仓分钟短腿的隐含波动率、当分钟平价远期与剩余时间，
        即随波动率与剩余时间伸缩的止损，不同于 S3 的固定倍数 / 固定距离），slip 0.5。
  特征（都只用该分钟及以前的报价与前一交易日收盘）
        r_prev  现价 / 前一交易日收盘 − 1          r_open  现价 / 开盘（09:31–09:35 中位数）− 1
        r_30 / r_60  近 30 / 60 分钟涨跌             rv      开盘到此刻 1 分钟对数收益的年化波动
        dd_hi   现价 / 当日最高 − 1                  up_lo   现价 / 当日最低 − 1，lo_age 当日最低距今分钟数
        iv_atm  平价附近 put 隐含波动率              iv_s    短腿隐含波动率          cr  权利金 / 风险（slip 0.5）
        ts_iv   iv_atm / 下一个到期的平价隐含波动（盘中期限结构，> 1 = 近端更贵）
  现价 = 最近到期的平价远期（iq.Day.chain 同法；最近到期常是 0DTE，≈ 现价）。
另存 out/sig_trades_IWM.pkl：{(流键, 分钟, slip[, "cs2"]): {t0: (bt.Trade, 开仓分钟远期)}}，给逐档回测用（不入库，可重建）；
"cs2" = 加收盘 2 倍停损（rules.cs_2.0）。流 = ipaths.TIER_STREAMS + CAND_STREAMS（s7_signal 只用前者）。
用法：THETADATA_TIER=value python -B isig.py [进程数]
"""
from __future__ import annotations

import multiprocessing as mp
import os
import pickle
import sys
import time
from datetime import date, datetime, timedelta

import numpy as np
import polars as pl
from scipy.special import ndtr

import ipaths as P
import iq
import isim as I
import rules as R

MINS = tuple(iq.mi_of(f"{h:02d}:{m:02d}") for h in range(10, 16) for m in range(0, 60, 10) if (h, m) <= (15, 50))
# ISIG_MINS=1330,1550：只建这几个分钟（L 的成交只要 13:30，s7_tiers.choices 的开仓日全集要 15:50），工作量约为全量的 1/18
if os.environ.get("ISIG_MINS"):
    MINS = tuple(iq.mi_of(f"{s[:2]}:{s[2:]}") for s in os.environ["ISIG_MINS"].split(","))
DSTOP = (0.35, 0.50, 0.65)
# PR #15 改进轮的候选里新出现的 IWM 流（稳健 = wide+eff+stop2+grade 的 f1 Δ0.25 宽 20%、m1 Δ0.25 宽 8%、f2 Δ0.20 宽 2%）
CAND_STREAMS = ((4, 1, 0.25, 0.20), (0, 1, 0.25, 0.08), (4, 2, 0.20, 0.02))
STREAMS = P.TIER_STREAMS + CAND_STREAMS
CS2 = R.make("cs_2.0")


def _cached_fwd():
    f0, c = P.fwd_day, {}

    def f(day, E):
        k = (day.t, E)
        if k not in c:
            if len(c) > 64:
                c.clear()
            c[k] = f0(day, E)
        return c[k]
    return f


def spot_day(day: iq.Day) -> np.ndarray:
    for E in day.exps[:3]:
        s = P.fwd_day(day, E)
        if np.isfinite(s).sum() > 300:
            return s.astype(float)
    return np.full(iq.N_MIN, np.nan)


def feats(s: np.ndarray, mi: int, prevc: float) -> dict:
    x = s[: mi + 1]
    ok = np.isfinite(x)
    if ok.sum() < 20 or not np.isfinite(x[-1]):
        return {}
    xs = np.where(ok, x, np.nan)
    o = np.nanmedian(xs[1:6]) if np.isfinite(xs[1:6]).any() else xs[np.argmax(ok)]
    lr = np.diff(np.log(xs[ok]))
    lo_i = int(np.nanargmin(xs))

    def back(k):
        y = xs[max(mi - k, 0)]
        return x[-1] / y - 1 if np.isfinite(y) else np.nan
    return dict(r_prev=x[-1] / prevc - 1 if prevc else np.nan, r_open=x[-1] / o - 1, r_30=back(30), r_60=back(60),
                rv=float(lr.std() * np.sqrt(390 * 252)) if len(lr) > 10 else np.nan,
                dd_hi=x[-1] / np.nanmax(xs) - 1, up_lo=x[-1] / np.nanmin(xs) - 1, lo_age=mi - lo_i)


def t_left(p) -> np.ndarray:
    """路径每个数组下标到到期日 16:00 的年化时间。"""
    E16 = datetime.combine(p["E"], datetime.min.time()) + timedelta(hours=16)
    out = []
    for k, d in enumerate(p["dates"]):
        lo = p["mi0"] if k == 0 else 0
        base = datetime.combine(d, datetime.min.time()) + timedelta(hours=9, minutes=30)
        out.append(np.array([(E16 - base - timedelta(minutes=m)).total_seconds() for m in range(lo, iq.N_MIN)]))
    return np.maximum(np.concatenate(out), 60) / 86400 / 365


def dstop(p, F, sig, pth):
    """短腿 Black-76 |Δ|（开仓时的隐含波动率 sig）≥ pth 连续 R.CONFIRM 分钟就平。"""
    T = t_left(p)
    f = np.nan_to_num(np.asarray(F, float)[: len(T)], nan=np.inf)
    s = sig * np.sqrt(T)
    with np.errstate(divide="ignore", invalid="ignore"):
        d = ndtr((np.log(f / p["Ks"]) + 0.5 * s * s) / s) - 1
    mask = np.zeros(len(F), bool)
    mask[: len(T)] = np.nan_to_num(-d, nan=0.0) >= pth

    def rule(c):
        return R._first(mask, R._start(c))
    return rule


def job(idx):
    P.fwd_day = _cached_fwd()
    cal = P.calendar()
    closes = iq.closes(P.SYM)
    days = P.Days()
    rows, trades = [], {}
    for i in idx:
        t0 = cal[i]
        wd = t0.weekday()
        if wd not in P.HS or i == 0:
            continue
        prevc = closes.get(cal[i - 1])
        d0 = days(t0)
        if not d0.ok:
            continue
        s = spot_day(d0)
        for H in P.HS[wd]:
            sp = [(d, w) for (a_, h, d, w) in STREAMS if a_ == wd and h == H]
            if not sp or i + H >= len(cal):
                continue
            E = cal[i + H]
            for mi in MINS:
                fx = feats(s, mi, prevc)
                if not fx:
                    continue
                ks, pb, pa, F0, dl = d0.chain(E, mi)
                if not np.isfinite(F0):
                    continue
                iv = d0.iv_last
                j = int(np.nanargmin(np.abs(np.asarray(ks, float) - F0))) if len(ks) else None
                iv_atm = float(iv[j]) if j is not None else np.nan
                ivk = dict(zip(map(float, ks), iv))
                ts_iv = np.nan                       # 期限结构：本笔到期的平价隐含波动 / 下一个到期的
                nxt = [e for e in d0.exps if e > E]
                if nxt and np.isfinite(iv_atm):
                    k2, _, _, F2, _ = d0.chain(nxt[0], mi)
                    if np.isfinite(F2) and len(k2):
                        ts_iv = iv_atm / float(d0.iv_last[int(np.nanargmin(np.abs(np.asarray(k2, float) - F2)))])
                ps, f = P.one(days, cal, i, wd, H, mi, sp)
                if f is None:
                    continue
                for p in ps:
                    key = (wd, H, round(p["delta"], 2), round(p["width"], 2))
                    row = dict(wd=wd, H=H, delta=key[2], width=key[3], t0=t0, mi=mi, E=E, Ks=p["Ks"], Kl=p["Kl"], F0=p["F0"],
                               iv_atm=iv_atm, iv_s=float(ivk.get(p["Ks"], np.nan)), ts_iv=ts_iv, **fx)
                    for slip in (0.5, 1.0):
                        y = I.to_trade(p, f["F"], slip)
                        if y is None:
                            continue
                        trades.setdefault((key, mi, slip), {})[t0] = (y, p["F0"])
                        z = I.to_trade(p, f["F"], slip, CS2) if H >= 2 else y        # 收盘 2 倍停损（候选档用）
                        trades.setdefault((key, mi, slip, "cs2"), {})[t0] = (z, p["F0"])
                        row[f"ret{int(slip * 10):02d}"] = y.total / y.risk
                        if slip == 0.5:
                            row["cr"] = -y.cost0 / y.risk
                    if "ret05" not in row:
                        continue
                    sig = row["iv_s"]
                    for pth in DSTOP:
                        y = I.to_trade(p, f["F"], 0.5, dstop(p, f["F"], sig, pth)) if np.isfinite(sig) else None
                        row[f"ds{int(pth * 100)}"] = y.total / y.risk if y is not None else np.nan
                        row[f"ds{int(pth * 100)}_x"] = y is not None and y.exit == "i_rule"
                    rows.append(row)
    return rows, trades


def main():
    cal = P.calendar()
    have = {p.stem.split("_")[1] for p in iq.CACHE.glob(f"{P.SYM}_*.parquet")}
    idx = [i for i, t in enumerate(cal) if t.weekday() in P.HS and f"{t:%Y%m}" in have and t >= date(2021, 10, 15)]
    blocks = [idx[k:k + 6] for k in range(0, len(idx), 6)]
    t0, rows, trades = time.time(), [], {}
    with mp.get_context("spawn").Pool(int(sys.argv[1]) if len(sys.argv) > 1 else 4) as pool:
        for k, (r, tr) in enumerate(pool.imap_unordered(job, blocks)):
            rows += r
            for a, b in tr.items():
                trades.setdefault(a, {}).update(b)
            if k % 10 == 0:
                print(f"{k + 1}/{len(blocks)} 组，{len(rows)} 行，{time.time() - t0:.0f}s", flush=True)
    df = pl.DataFrame(rows).sort("wd", "H", "delta", "width", "t0", "mi")
    df.write_parquet(I.OUT / "sig_IWM.parquet")
    (I.OUT / "sig_trades_IWM.pkl").write_bytes(pickle.dumps(trades, protocol=5))
    print(f"写出 out/sig_IWM.parquet：{len(df)} 行，{time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
