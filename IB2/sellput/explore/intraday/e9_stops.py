"""E9：停损整体复查——每条持有 ≥ 2 天、带收盘 2 倍停损的流，去掉停损会怎样（issue #41 记录 12 的下一轮 1）。

E4 / E5 发现 SPY 周四流的收盘 2 倍停损三段都是负贡献。这里把同一检验套到现行档里所有带停损的多天流：
  iwm_fri2_d25_w2  IWM 周五 13:30 → 周二（跨周末）   iwm_mon2_d10_w8  IWM 周一 13:30 → 周三
  spy_fri5_d20_w8  SPY 周五 15:50 → 下周五（止盈 30%） spy_fri2_d15_w2  SPY 周五 15:50 → 周二
  spy_thu6_d40_w16 SPY 周四 15:50 → 第 6 个交易日（止盈 30%；E4 已做，这里一起放进账户层）
  paths  每条流按 L 的开仓分钟（IWM 13:30，2021-10-15 起；SPY 15:50，2020-01 起）各建一条路径 → out/e9_paths.pkl（不入库）
  trades 逐笔：现行（止盈 + 收盘 2 倍停损）对不停损（只留止盈；没有止盈的流持有到期）→ out/e9_trades.csv、out/e9_cell.csv
  acct   账户层：对含这些流的档，逐条去掉停损（one_<流>）、全部去掉（all）、除 spy_fri2 外全部去掉（all_but_sf2），其余不变；base_e9 用本脚本路径按现行规则重算，
         应与 base 逐位相同（核对路径与 s12_resel / l_spy1550 同源）→ out/e9_acct[_1m].csv（E9_CAP=1000000）
         abs_<模式>：除 spy_fri2 外各流去掉收盘 2 倍停损、换成 VIX 灾难停损（vx_T 当天 16:00 / vxl_T 次日 09:35，T = 25 / 30 / 35，见 vix_rule；记录 13 反问 2）；
         abs_vr_k：同上但用相对阈值 VIX / 前 20 日均值 > k（k = 1.3 / 1.5 / 1.8，记录 14 反问 2）
         → out/e9_acct[_1m]_vx.csv（E9_ONLY 选变体、E9_SFX=_vx）。账户层回测只覆盖 2020-12 起，2020 年的崩盘只能看逐笔（trades 的 PRE 段）
没有分钟数据的日子（IWM 2021-10-15 前、RUTW 补位）仍是 EOD 成交、仍带停损。
用法（intraday 目录）：THETADATA_TIER=value python -B e9_stops.py paths [进程数] | trades | acct
"""
from __future__ import annotations

import multiprocessing as mp
import os
import pickle
import sys
import time
from datetime import date
from functools import lru_cache

import numpy as np
import polars as pl

import ipaths as P
import iq
import isim as I
import rules as R

W = I.C.W
OUTP = I.OUT / "e9_paths.pkl"
# 流名 → (标的, 星期几, H, Δ, 宽, 开仓分钟, 止盈规则)
STREAMS = {
    "iwm_fri2_d25_w2": ("IWM", 4, 2, 0.25, 0.02, "13:30", None),
    "iwm_mon2_d10_w8": ("IWM", 0, 2, 0.10, 0.08, "13:30", None),
    "spy_fri5_d20_w8": ("SPY", 4, 5, 0.20, 0.08, "15:50", "ct_0.3"),
    "spy_fri2_d15_w2": ("SPY", 4, 2, 0.15, 0.02, "15:50", None),
    "spy_thu6_d40_w16": ("SPY", 3, 6, 0.40, 0.16, "15:50", "ct_0.3"),
}
IWM_START = date(2021, 10, 15)
VX_MODES = ("vx_25", "vx_30", "vx_35", "vxl_25", "vxl_30", "vxl_35", "vr_1.3", "vr_1.5", "vr_1.8")


def calendar(sym):
    d = iq.data.yf_daily("^GSPC")["date"].to_list()
    return [t for t in d if t >= (date(2021, 6, 1) if sym == "IWM" else date(2020, 1, 1))]


def _job(a):
    sym, idx = a
    P.SYM = sym
    cal = calendar(sym)
    days = P.Days(n=12)
    out = []
    for i in idx:
        for n, (s, wd, H, d, w, mi, _) in STREAMS.items():
            if s != sym or cal[i].weekday() != wd:
                continue
            ps, f = P.one(days, cal, i, wd, H, iq.mi_of(mi), [(d, w)])
            for p in ps:
                out.append((n, p, f["F"]))
    return out


def build():
    t0, paths = time.time(), []
    jobs = []
    for sym in ("IWM", "SPY"):
        cal = calendar(sym)
        have = {p.stem.split("_")[1] for p in iq.CACHE.glob(f"{sym}_*.parquet")}
        wds = {v[1] for v in STREAMS.values() if v[0] == sym}
        idx = [i for i, t in enumerate(cal) if t.weekday() in wds and f"{t:%Y%m}" in have and (sym != "IWM" or t >= IWM_START)]
        jobs += [(sym, idx[k:k + 8]) for k in range(0, len(idx), 8)]
    with mp.get_context("spawn").Pool(int(sys.argv[2]) if len(sys.argv) > 2 else 2) as pool:
        for k, r in enumerate(pool.imap_unordered(_job, jobs)):
            paths += r
            if k % 20 == 0:
                print(f"{k + 1}/{len(jobs)} 组，{len(paths)} 条路径，{time.time() - t0:.0f}s", flush=True)
    OUTP.write_bytes(pickle.dumps(paths, protocol=5))
    print(f"写出 {OUTP.name}：{len(paths)} 条路径，{time.time() - t0:.0f}s")


@lru_cache(maxsize=1)
def load():
    return pickle.loads(OUTP.read_bytes())


@lru_cache(maxsize=1)
def vix_close():
    d = iq.data.yf_daily("^VIX")
    return dict(zip(d["date"].to_list(), d["close"].to_list()))


@lru_cache(maxsize=1)
def vix_rel():
    """VIX 收盘 / 前 20 个交易日 VIX 收盘均值（不含当天）。"""
    d = iq.data.yf_daily("^VIX").sort("date")
    r = d["close"] / d["close"].shift(1).rolling_mean(20)
    return dict(zip(d["date"].to_list(), r.fill_null(0.0).to_list()))


def vix_rel_rule(k: float):
    """vr_k：持有期内开仓日之后的某天，VIX 收盘 / 前 20 日均值 > k → 当天 16:00 平（同 vx_T 的口径，记录 14 反问 2）。"""
    vr = vix_rel()

    def f(c):
        off, H, ds = c["p"]["off"], c["p"]["H"], c["p"]["dates"]
        for k_ in range(1, H):
            if vr.get(ds[k_], 0.0) > k:
                return int(off[k_ + 1]) - 1
        return None
    return f


def vix_rule(T: float, lag: bool):
    """灾难停损（记录 13 反问 2）：VIX 收盘 > T 就平。
    vx_T  持有期内开仓日之后的某天，当天 VIX 收盘 > T → 当天 16:00 平（与 cs 同一批 16:00；VIX 16:15 才收盘，是轻微未来信息）
    vxl_T 前一交易日 VIX 收盘 > T（含开仓日当天收盘）→ 下一交易日 09:35 平（实盘可执行；到期日当天也生效）"""
    vx, mi = vix_close(), iq.mi_of("09:35")

    def f(c):
        off, H, ds = c["p"]["off"], c["p"]["H"], c["p"]["dates"]
        if lag:
            for k in range(1, H + 1):
                if vx.get(ds[k - 1], 0.0) > T:
                    return int(off[k]) + mi
            return None
        for k in range(1, H):
            if vx.get(ds[k], 0.0) > T:
                return int(off[k + 1]) - 1
        return None
    return f


def rule(n, stop):
    """stop：True / "cs" = 现行收盘 2 倍停损；False / "none" = 不停损；"vx_T" / "vxl_T" / "vr_k" = 只留 VIX 灾难停损（见 vix_rule、vix_rel_rule）。
    止盈（若有）始终保留，多个规则取最早触发。"""
    mode = {True: "cs", False: "none"}.get(stop, stop)
    fs = [R.make(x) for x in (STREAMS[n][6], "cs_2.0" if mode == "cs" else None) if x]
    if mode.startswith("vx"):
        kind, T = mode.split("_")
        fs.append(vix_rule(float(T), kind == "vxl"))
    elif mode.startswith("vr"):
        fs.append(vix_rel_rule(float(mode.split("_")[1])))
    if not fs:
        return None
    if len(fs) == 1:
        return fs[0]

    def first(c):
        ks = [k for k in (f(c) for f in fs) if k is not None]
        return min(ks) if ks else None
    return first


def seg_of(t):
    return "IS" if W.S0 <= t <= W.IS_END else "OOS" if W.OOS[0] <= t <= W.OOS[1] else "FWD" if W.FWD_START <= t <= W.LAST_OPEN else "PRE"


def trades():
    import s7_tiers as T
    rows = []
    modes = (True, False) + VX_MODES
    rl = {(n, s): rule(n, s) for n in STREAMS for s in modes}
    for n, p, F in load():
        key = STREAMS[n][1:5]
        if not T.gate_ok(key, p["t0"], p["E"], "union"):
            continue
        for stop in modes:
            y = I.to_trade(p, F, 0.5, rl[(n, stop)])
            if y is not None:
                rows.append(dict(stream=n, t0=p["t0"], seg=seg_of(p["t0"]), stop=str(stop), rr=y.total / y.risk, exit=y.exit,
                                 ret=p["S"] / p["F0"] - 1))
    df = pl.DataFrame(rows)
    df.write_csv(I.OUT / "e9_trades.csv")
    c = (df.filter(pl.col("seg").is_in(["IS", "OOS"])).group_by("stream", "seg", "stop")
         .agg(n=pl.len(), rr=pl.col("rr").mean(), sd=pl.col("rr").std(), loss=(pl.col("rr") < 0).mean(),
              p05=pl.col("rr").quantile(0.05), worst=pl.col("rr").min(), stopped=(pl.col("exit") == "i_rule").mean())
         .with_columns(sr=pl.col("rr") / pl.col("sd")).sort("stream", "seg", "stop"))
    c.write_csv(I.OUT / "e9_cell.csv")
    return c


# ---------------------------------------------------------------- 账户层
def acct():
    os.environ["U_EXEC"] = "L"
    import e1_account as A
    import l_spy1550 as L
    import s12_resel as S12
    cap = float(os.environ.get("E9_CAP", 25_000))
    A.CAP = cap
    LS, U = A.LS, A.U
    tabs = {"IWM": S12.table(), "SPY": L.table()}
    orig = {}
    for n, (s, wd, H, d, w, *_r) in STREAMS.items():
        for slip in (0.5, 1.0):
            k = ((wd, H, d, w), slip)
            orig[(s, k)] = tabs[s].get(k)

    def rebuilt(n, stop):
        s, wd, H, d, w, *_r = STREAMS[n]
        rl = rule(n, stop)
        out = {}
        for slip in (0.5, 1.0):
            m = {}
            for nn, p, F in load():
                if nn == n:
                    y = I.to_trade(p, F, slip, rl)
                    if y is not None:
                        m[p["t0"]] = (y, p["F0"])
            out[((wd, H, d, w), slip)] = m
        return out
    cache = {}

    def install(nostop, recompute: bool):
        """nostop 里的流换成本脚本路径按"不停损"重算的成交（nostop 是 dict 时按 {流: 模式} 换成该模式，见 rule）；
        recompute 时其余流也按现行规则重算（核对用）；其余恢复原表。只覆盖本脚本有路径的开仓日，成交表里其余日子保持原样。"""
        for n, (s, *_r) in STREAMS.items():
            stop = nostop.get(n, True) if isinstance(nostop, dict) else n not in nostop
            new = None
            if stop is not True or recompute:
                if (n, stop) not in cache:
                    cache[(n, stop)] = rebuilt(n, stop)
                new = cache[(n, stop)]
            for slip in (0.5, 1.0):
                k = (STREAMS[n][1:5], slip)
                tabs[s][k] = orig[(s, k)] if new is None else {**(orig[(s, k)] or {}), **new[k]}
        S12._union.cache_clear()
        L._union.cache_clear()

    S = U.TR._lib().S
    tiers = [t for t in ("VS1", "VS15", "L1", "V1", "V15", "V2", "L2") if any(n in S.TIERS.get(t, {}) for n in STREAMS)]
    rows = []
    for tier in tiers:
        names = [n for n in STREAMS if n in S.TIERS[tier]]
        variants = [("base", set(), False), ("base_e9", set(), True), ("all", set(names), False)] + \
                   [(f"one_{n}", {n}, False) for n in names]
        if "spy_fri2_d15_w2" in names:       # 第一遍发现只有这条流去掉停损变差（宽 2%、跨周末），另跑"除它之外全去掉"
            variants.append(("all_but_sf2", set(names) - {"spy_fri2_d15_w2"}, False))
        x = [n for n in names if n != "spy_fri2_d15_w2"]      # 灾难停损：这些流换成 VIX 停损，spy_fri2 仍是现行停损
        variants += [(f"abs_{m}", {n: m for n in x}, False) for m in VX_MODES]
        if os.environ.get("E9_ONLY"):
            variants = [v for v in variants if v[0] in os.environ["E9_ONLY"].split(",")]
        for var, nostop, rec in variants:
            install(nostop, rec)
            row = dict(tier=tier, var=var, cap=cap)
            for seg, win in (("IS", W.SEGMENTS["IS"]), ("OOS", W.SEGMENTS["OOS"]), ("FULL", (W.S0, W.DATA_END))):
                (eq, done, _), _ = A.run(tier, None, win)
                c, dd = A.stats(eq)
                row |= {f"{seg}_cagr": c, f"{seg}_dd": dd, f"{seg}_calmar": c / -dd, f"{seg}_n": len(done)}
                if seg == "FULL":          # 全段曲线的逐年收益（看改进是不是集中在某一年）
                    y = eq.with_columns(yr=pl.col("date").dt.year()).group_by("yr").agg(pl.col("equity").last()).sort("yr")
                    prev = 1.0
                    for yr, v in y.iter_rows():
                        row[f"y{yr}"] = v / prev - 1
                        prev = v
            row["tail3"], row["tail12"] = A.tail_is(tier, None)
            row["score"] = row["IS_cagr"] / -row["tail12"]
            rows.append(row)
            print({k: (round(v, 4) if isinstance(v, float) else v) for k, v in row.items()}, flush=True)
    install(set(), False)
    df = pl.DataFrame(rows)
    df.write_csv(I.OUT / f"e9_acct{'_1m' if cap >= 1e6 else ''}{os.environ.get('E9_SFX', '')}.csv")
    return df


if __name__ == "__main__":
    pl.Config.set_tbl_rows(100); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    cmd = sys.argv[1]
    if cmd == "paths":
        build()
    elif cmd == "trades":
        print(trades().with_columns(pl.col(pl.Float64).round(4)))
    else:
        d = acct()
        print(d.select("tier", "var", *[pl.col(c).round(3) for c in d.columns if c.endswith(("cagr", "dd", "calmar")) or c in ("tail3", "tail12")]))
