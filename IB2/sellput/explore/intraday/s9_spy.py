"""S9 SPY 周四流（spy_thu6_d20_w16：周四开、6 个交易日后周五到期、Δ0.20、宽 16%、止盈 30%、收盘 2 倍停损）在 SPY 1 分钟报价下的开仓时点。

SPY 分钟报价只有 2025-01 起（ThetaData Value 由新到旧下载），所以只做一件事：IWM 流验证过的"13:30 开仓"对 SPY 流是否也成立；
不在这段数据上挑参数。
  paths   开仓分钟 ENTRIES 各开一笔（盘中当时的链选腿，同 ipaths.one）→ out/paths_spy_SPY.pkl（不入库）
  stream  逐笔：EOD（opt 面板）对 各开仓分钟 × 平仓口径，每 1 美元风险收益 → out/s9_stream.csv
          平仓口径 close = 收盘止盈 30% + 收盘 2 倍停损（EOD 同口径）；rest = 挂单止盈（盘中任一分钟赚到 30% 就平，连续 2 分钟确认）+ 收盘 2 倍停损
  tiers   R1 / R15 / R2：IWM 流 13:30（现行实盘），SPY 流 EOD / 15:50 / 13:30 × close / rest → out/s9_tiers.csv
门槛：SPY 流开仓日按 union（开仓日或前一交易日收盘 VIX ≤ 30；持有期内有 FOMC 不开），与 IWM 流同口径。
  stops   收盘停损倍数（无 / 1.5 … 4）在盘中成交下的每笔平均 → out/s9_stops.csv
S14：SPY 分钟数据补到 2022-01 起后，同一脚本加 SPYL / SEL / F1–F3 窗口、stream 的向前滚动与按周重抽。
用法：THETADATA_TIER=value python -B s9_spy.py paths | stream | tiers [窗口,…] | stops
"""
from __future__ import annotations

import multiprocessing as mp
import os
import pickle
import sys
import time
from dataclasses import replace
from datetime import date, timedelta
from functools import lru_cache

import numpy as np
import polars as pl

import ipaths as P
import iq
import isim as I
import rules as R

SYM, STREAM = "SPY", "spy_thu6_d20_w16"
KEY = (3, 6, 0.20, 0.16)
ENTRIES = ("10:00", "11:00", "12:00", "13:00", "13:30", "14:00", "14:30", "15:00", "15:30", "15:50")
if os.environ.get("S9_ENTRIES"):                   # 例 S9_ENTRIES=15:50：只建 L 要用的开仓分钟（paths 工作量 1/10）
    ENTRIES = tuple(os.environ["S9_ENTRIES"].split(","))
RULES = {"close": R.make("ct_0.3+cs_2.0"), "rest": R.make("tp_0.3+cs_2.0")}
OUTP = I.OUT / "paths_spy_SPY.pkl"
WINS = {"SPYW": (date(2025, 1, 2), date(2026, 9, 23)), "PRE": (date(2025, 1, 2), date(2025, 9, 24)),
        "HOLD": (date(2025, 9, 25), date(2026, 9, 23)),
        # SPY 分钟数据补到 2022-01 之后（S14）：与 IWM 相同的选参段 / 3 折 / 保留段
        "SPYL": (date(2022, 1, 3), date(2026, 9, 23)), "SEL": (date(2022, 1, 3), date(2025, 9, 24)),
        "F1": (date(2022, 10, 1), date(2023, 9, 30)), "F2": (date(2023, 10, 1), date(2024, 9, 30)),
        "F3": (date(2024, 10, 1), date(2025, 9, 24))}
FOLDS = ("F1", "F2", "F3")


def _job(idx):
    P.SYM = SYM
    cal = P.calendar()
    days = P.Days(n=12)
    paths, fwds = [], {}
    for i in idx:
        if cal[i].weekday() != KEY[0]:
            continue
        for e in ENTRIES:
            ps, f = P.one(days, cal, i, KEY[0], KEY[1], iq.mi_of(e), [KEY[2:]])
            paths += ps
            if f is not None:
                fwds[(f["t0"], f["E"], f["mi0"])] = f
    return paths, fwds


def build_paths():
    P.SYM = SYM
    cal = P.calendar()
    have = {p.stem.split("_")[1] for p in iq.CACHE.glob(f"{SYM}_*.parquet")}
    idx = [i for i, t in enumerate(cal) if t.weekday() == KEY[0] and f"{t:%Y%m}" in have]
    t0, paths, fwds = time.time(), [], {}
    with mp.get_context("spawn").Pool(2) as pool:
        for k, (ps, fs) in enumerate(pool.imap_unordered(_job, [idx[k:k + 4] for k in range(0, len(idx), 4)])):
            paths += ps
            fwds.update(fs)
            print(f"{k + 1} 组，{len(paths)} 笔，{time.time() - t0:.0f}s", flush=True)
    OUTP.write_bytes(pickle.dumps(dict(paths=paths, fwd=fwds), protocol=5))
    print(f"写出 {OUTP.name}：{len(paths)} 笔")


@lru_cache(maxsize=None)
def panel():
    d = pickle.loads(OUTP.read_bytes())
    idx = {}
    for p in d["paths"]:
        idx.setdefault(p["mi0"], {})[p["t0"]] = p
    return idx, d["fwd"]


@lru_cache(maxsize=None)
def itrades(mi0: int, how: str, slip: float = 0.5) -> dict:
    idx, fw = panel()
    out = {}
    for t0, p in idx.get(mi0, {}).items():
        y = I.to_trade(p, fw[(p["t0"], p["E"], mi0)]["F"], slip, RULES[how])
        if y is not None:
            out[t0] = (y, p["F0"])
    return out


def eod_trades(slip=0.5) -> dict:
    lib = I.TR._lib()
    d = lib.stream_def(STREAM)
    g = lib.Gates(basis="patched", vix_max=99, fomc=False)       # 门槛在外面按 union 判
    return {x.t0: x for x in lib.trades_of(d, slip, g)}


def gate(t0, E) -> bool:
    import s7_tiers as T
    return T.gate_ok(KEY, t0, E, "union")


def stream():
    eod = eod_trades()
    rows = []
    for t0, x in eod.items():
        if not (WINS["SPYL"][0] <= t0 <= WINS["SPYL"][1]) or not gate(t0, x.legs[0].exp):
            continue
        r = dict(t0=t0, eod=x.total / x.risk, eod_exit=x.exit)
        for e in ENTRIES:
            for how in RULES:
                y = itrades(iq.mi_of(e), how).get(t0)
                r[f"{e}|{how}"] = y[0].total / y[0].risk if y else np.nan
        rows.append(r)
    df = pl.DataFrame(rows).sort("t0")
    df.write_csv(I.OUT / "s9_stream.csv")
    both = df.drop_nulls().filter(pl.all_horizontal(pl.exclude("t0", "eod_exit").is_not_nan()))
    print(f"{len(df)} 个开仓日，全部分钟都有盘中成交的 {len(both)} 个")
    cols = [c for c in both.columns if c not in ("t0", "eod_exit")]
    for w, (a, b) in WINS.items():
        z = both.filter(pl.col("t0").is_between(a, b))
        m = {c: round(float(z[c].mean()) * 100, 2) for c in cols}
        print(w, len(z), m)
    # 向前滚动：每折只用训练段（2022-01 → 测试段前一天）挑每笔平均最高的 (开仓分钟, 平仓口径)，看测试段相对 15:50 close
    s0 = WINS["SPYL"][0]
    for f in FOLDS:
        a, b = WINS[f]
        tr = both.filter(pl.col("t0").is_between(s0, a - timedelta(days=1)))
        te = both.filter(pl.col("t0").is_between(a, b))
        best = max(cols, key=lambda c: float(tr[c].mean()))
        ref = "15:50|close"
        print(f, f"训练段 {len(tr)} 笔挑 {best}（{float(tr[best].mean()) * 100:+.2f}%）",
              f"测试段 {len(te)} 笔：{best} {float(te[best].mean()) * 100:+.2f}%，13:30|close {float(te['13:30|close'].mean()) * 100:+.2f}%，"
              f"{ref} {float(te[ref].mean()) * 100:+.2f}%，EOD {float(te['eod'].mean()) * 100:+.2f}%")
    for w in ("SEL", "HOLD"):
        z = both.filter(pl.col("t0").is_between(*WINS[w]))
        for c in ("13:30|close", "13:30|rest", "eod"):
            print(w, c, "−", ref, boot_week(z, c, ref))


def boot_week(z, c, ref, n=2000, seed=0):
    """每笔差（c − ref）按开仓周重抽的均值与 95% 区间（%）。"""
    d = (z[c] - z[ref]).to_numpy()
    rng = np.random.default_rng(seed)
    b = [d[rng.integers(0, len(d), len(d))].mean() for _ in range(n)]
    return f"{d.mean() * 100:+.2f}%（{np.quantile(b, 0.025) * 100:+.2f}%, {np.quantile(b, 0.975) * 100:+.2f}%）"


def swap_spy(trades, sym, slip, mi0, how):
    """SPY 周四流换成盘中成交，开仓日按 union 门槛重定（缺盘中路径的日子保留 EOD）。"""
    it = itrades(mi0, how, slip)
    have = {x.t0 for x in trades if x.info["stream"] == STREAM}
    info0 = next(x.info for x in trades if x.info["stream"] == STREAM)
    out, st = [], {"spy_swapped": 0, "spy_kept_eod": 0, "spy_removed": 0, "spy_added": 0}
    for x in trades:
        if x.info["stream"] != STREAM:
            out.append(x)
            continue
        y = it.get(x.t0)
        if y is None:
            out.append(x)
            st["spy_kept_eod"] += 1
        elif not gate(x.t0, y[0].legs[0].exp):
            st["spy_removed"] += 1
        else:
            out.append(replace(y[0], info=dict(x.info, F0s=y[1])))
            st["spy_swapped"] += 1
    for t0 in sorted(set(it) - have):
        y = it[t0]
        if gate(t0, y[0].legs[0].exp):
            out.append(replace(y[0], info=dict(info0, F0s=y[1])))
            st["spy_added"] += 1
    order = {}
    for x in trades:
        order.setdefault(x.info["stream"], len(order))
    return sorted(out, key=lambda x: (order[x.info["stream"]])), st


def run(t, spy, slip=0.5, capital=25_000, win="SPYW", iwm="fix_1330", keep=None):
    """spy = "eod" 或 (开仓 HH:MM, close | rest)。IWM 流照现行实盘（13:30、收盘 2 倍停损）。
    keep(trade, {stream: sym}) → False 的单在定仓前去掉（s10 的开仓过滤）；win 取 WINS 或 s6_midday.WINS。"""
    import s1_exec as S1
    import s6_midday as S6
    import s7_tiers as T
    w, scen, caps, gates = I.tier_spec(t)
    lib = I.TR._lib()
    tr, sym = I.R3.build(w, slip, lib.Gates(basis="patched", **(gates or {})), True)
    st = {}
    if iwm != "eod":
        tr, st = T.swap_pick(tr, sym, slip, iwm, rule="cs2")
    if spy != "eod":
        tr, s2 = swap_spy(tr, sym, slip, iq.mi_of(spy[0]), spy[1])
        st.update(s2)
    if keep is not None:
        n0 = len(tr)
        tr = [x for x in tr if keep(x, sym)]
        st["filtered"] = n0 - len(tr)
    tr = I.ER.adjust(tr, sym, slip, I.U.EXPIRY)
    spot = dict(I.U.spot())
    for s, k in (("IWM", "F0"), ("SPY", "F0s")):
        f0 = {x.t0: x.info[k] for x in tr if k in x.info and sym[x.info["stream"]] == s}
        if f0:
            spot[s] = {**spot[s], **f0}
    eq, done = I.R3.portfolio(tr, S1.cal_of(*{**S6.WINS, **WINS}[win]), capital, spot, sym, scen, caps, I.U.LOT)
    eq = eq.with_columns(pl.col("equity") / capital)
    v = eq["equity"].to_numpy()
    return dict(tier=t, spy="eod" if spy == "eod" else "|".join(spy), iwm=iwm, slip=slip, capital=capital, window=win,
                n=len(done), ret=float(v[-1] - 1), **I.LS.stats_of(eq), **st)


def stops():
    """SPY 周四流在 15:50 / 13:30 开仓下换收盘停损倍数（ct_0.3 + cs_k，k 无 / 1.5 … 4）的每笔平均（%）→ out/s9_stops.csv。"""
    idx, fw = panel()
    eod = eod_trades()
    rows = []
    for e in ("15:50", "13:30"):
        mi = iq.mi_of(e)
        for rn in ("ct_0.3", "ct_0.3+cs_1.5", "ct_0.3+cs_2.0", "ct_0.3+cs_2.5", "ct_0.3+cs_3.0", "ct_0.3+cs_4.0"):
            rule = R.make(rn)
            for t0, p in idx.get(mi, {}).items():
                if t0 not in eod or not gate(t0, p["E"]) or not (WINS["SPYL"][0] <= t0 <= WINS["SPYL"][1]):
                    continue
                y = I.to_trade(p, fw[(p["t0"], p["E"], mi)]["F"], 0.5, rule)
                if y is not None:
                    rows.append(dict(t0=t0, entry=e, rule=rn, r=y.total / y.risk))
    d = pl.DataFrame(rows)
    m = None
    for w in ("SEL", "F1", "F2", "F3", "HOLD", "SPYL"):
        z = d.filter(pl.col("t0").is_between(*WINS[w])).group_by("entry", "rule").agg((pl.col("r").mean() * 100).round(2).alias(w))
        m = z if m is None else m.join(z, on=["entry", "rule"])
    m = m.sort("entry", "rule")
    m.write_csv(I.OUT / "s9_stops.csv")
    pl.Config.set_tbl_rows(50); pl.Config.set_tbl_cols(-1)
    print(m)


def _tjob(a):
    return run(*a)


def tiers():
    spys = ["eod"] + [(e, h) for e in ("15:50", "13:30") for h in RULES]
    wins = sys.argv[2].split(",") if len(sys.argv) > 2 else list(WINS)
    jobs = [(t, s, 0.5, 25_000, w) for t in ("R1", "R15", "R2") for s in spys for w in wins]
    jobs += [(t, s, 1.0, 25_000, w) for t in ("R1",) for s in spys for w in wins[:1]]
    with mp.get_context("spawn").Pool(3) as pool:
        df = pl.DataFrame(pool.map(_tjob, jobs, chunksize=1))
    df.write_csv(I.OUT / "s9_tiers.csv")
    m = df.with_columns(((pl.col("cagr") * 100).round(1).cast(str) + "/" + (pl.col("dd") * 100).round(1).cast(str)).alias("v"))
    pl.Config.set_tbl_rows(100); pl.Config.set_tbl_width_chars(220)
    print(m.pivot(on="spy", index=["tier", "slip", "window"], values="v").sort("tier", "slip", "window"))


if __name__ == "__main__":
    {"paths": build_paths, "stream": stream, "tiers": tiers, "stops": stops}[sys.argv[1]]()
