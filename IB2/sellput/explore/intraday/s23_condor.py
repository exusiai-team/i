"""S23：持有到期的流在同一到期加卖一组 call 价差（铁鹰），多收权利金、不多占下跌情境的尾部预算。

问题（第 3 轮复盘）：L / V / VS 系卡住的是分级尾部上限——IWM 周五→周二一开，同跌情境的额度就用完，新加的流 2024 起几乎开不出来。
尾部情境全是下跌；同一到期的 put 价差与 call 价差到期时只可能一边亏，IBKR 的保证金和真实最大亏损都是 max(两边宽度) − 两边权利金。
所以 call 翼收的权利金不占下跌情境的预算，代价只是大涨时 call 那一边的亏损。

方法（跑之前定，看结果之后不改）：
  成交   `build`：持有到期、不止盈的开仓位（IWM 周五→周一 / 周二、周一→周二 / 周三 13:30；SPY 周五→周一 / 周二 15:50）在开仓分钟
         按当时的链选 call：短腿 = OTM call 里 Black-76 Δ 最接近 Δc 的（call 自己的 mid 反推 IV），长腿 = 行权价 ≥ 短腿 + 1% × F 的最近一档（缓存里没有就取缓存里最高的一档，翼更窄）；
         Δc ∈ {0.10, 0.15, 0.20, 0.25}，宽 1% 固定（缓存的 call 只到平值 +4%）；持有 2 天的加收盘 2 倍停损（与 put 那边同一规则，两边各自判断）；
         到期日 15:50 按 IBKR 规则（短腿价内或离短腿 < 0.25% 且长腿价外就买回短腿）。slip 0.5 / 1.0 → out/i_callwing.pkl（不入库，可重建）。
         IWM 2021-10-15 前没有 13:30 成交，那段不加翼；短腿或长腿开仓分钟没有报价也不加。
  合并   put 单是盘中成交、且同一开仓日同一到期有 call 单时，两笔并成一笔：逐日损益相加，开仓现金流相加，
         风险 = max(put 宽, call 宽) × 100 + 两边开仓现金流（真实最大亏损，主口径 condor）；对照口径 addon = 风险仍按 put 单（张数不变）。
         尾部预算只看 put 腿（下跌情境 call 归零，不计 call 的权利金，偏保守）。持有期取两边较晚的平仓日。
  基准   上一轮最佳：VS 选档（M_LS）× 1 / 1.5（VS1 / VS15）与 M_L × 2（V2），都带 V 系定仓。
  挑 Δc  wf：每折在训练段按 Calmar 从 {不加, 0.10, 0.15, 0.20, 0.25} 挑一个，用到该折测试段；终选在整个选参段上挑。
         主候选就是 wf 这一行；固定 Δc 的各行只做诊断，不拿来挑。
  进步   （第 4 轮起的新标准）同杠杆对基准：① L 全段 Calmar 更高；② 向前滚动 3 折连乘不更低、最差一折回撤不更深；
         ③ 保留段（2025-09-25 → 2026-09-23）Calmar 不更低；④ 2021–2026 至少 4 年的年收益不低于基准。
输出 out/s23_{wf,full,tail,pick}.csv。用法（intraday 目录，先 l_spy1550.py build、s12_resel.py build、VS 选档）：
  THETADATA_TIER=value python -B s23_condor.py build      # call 翼成交表
  THETADATA_TIER=value python -B s23_condor.py            # 评估
"""
from __future__ import annotations

import multiprocessing as mp
import pickle
import sys
import time
from dataclasses import replace
from datetime import date, datetime, timedelta
from functools import lru_cache

import numpy as np

import ipaths as P
import iq
import isim as I
import rules as R
from bt import Leg, Trade
from chain import implied_vol
from strategy import normal_gap

OUTP = I.OUT / "i_callwing.pkl"
WING = {"IWM": (iq.mi_of("13:30"), ((4, 1), (4, 2), (0, 1), (0, 2)), date(2021, 10, 15)),
        "SPY": (iq.mi_of("15:50"), ((4, 1), (4, 2)), date(2020, 1, 1))}
DC = (0.10, 0.15, 0.20, 0.25)
WC = 0.01                 # 宽 1%：研究缓存的 call 只到平值 +4%，宽 2% 的长腿在周一开仓、持有 2 天时常落在外面
CS2 = R.make("cs_2.0")


def _call_delta(day, E, mi, F):
    """开仓分钟 OTM call 的 (行权价, Δ)；IV 用 call 自己的 mid 反推（Black-76，T、r 与 iq.Day.chain 同法）。"""
    T = max((datetime.combine(E, datetime.min.time()) + timedelta(hours=16)
             - (datetime.combine(day.t, datetime.min.time()) + timedelta(hours=9, minutes=30 + mi))).total_seconds(), 60) / 86400 / 365
    df = np.exp(-iq.rate(day.t) * T)
    ks = np.array([k for k in day.strikes(E, "C") if k > F])
    if not len(ks):
        return ks, ks
    b = np.array([day.q[(E, "C", k)][0][mi] for k in ks], float)
    a = np.array([day.q[(E, "C", k)][1][mi] for k in ks], float)
    good = (b > 0) & (a > b)
    dc = np.full(len(ks), np.nan)
    if good.any():
        iv = implied_vol((b + a)[good] / 2 / df, np.full(good.sum(), F), ks[good], np.full(good.sum(), T), np.ones(good.sum(), bool))
        s = iv * np.sqrt(T)
        from scipy.special import ndtr
        with np.errstate(divide="ignore", invalid="ignore"):
            dc[good] = ndtr((np.log(F / ks[good]) + 0.5 * s * s) / s)
    return ks, dc


def call_one(days, cal, i, wd, H, mi0):
    """开仓日 cal[i] 的 call 价差路径（各 Δc 一条），字段同 ipaths.one（right = C）。"""
    t0 = cal[i]
    if i + H >= len(cal):
        return [], None
    E = cal[i + H]
    if (E - t0).days > normal_gap(wd, H):
        return [], None
    d0 = days(t0)
    if not d0.ok or E not in d0.exps:
        return [], None
    S = iq.closes(P.SYM).get(E)
    F0 = d0.chain(E, mi0)[3]
    if S is None or not np.isfinite(F0):
        return [], None
    hold = cal[i:i + H + 1]
    dd = [days(t) for t in hold]
    if not all(x.ok for x in dd):
        return [], None
    fwd = np.concatenate([P.fwd_day(x, E)[(mi0 if k == 0 else 0):] for k, x in enumerate(dd)])
    off = np.cumsum([0] + [iq.N_MIN - mi0] + [iq.N_MIN] * (H - 1))
    ks, dc = _call_delta(d0, E, mi0, F0)
    out = []
    for delta in DC:
        ok = np.isfinite(dc)
        if not ok.any():
            continue
        j = np.where(ok)[0][np.argmin(np.abs(dc[ok] - delta))]
        Ks = float(ks[j])
        above = [k for k in d0.strikes(E, "C") if k > Ks]
        upper = [k for k in above if k >= Ks + WC * F0 - 1e-9]
        if not above:
            continue
        Kl = min(upper) if upper else max(above)        # 缓存外就退到缓存里最高的一档（翼更窄）
        if d0.quote(E, "C", Kl, mi0) is None or d0.quote(E, "C", Ks, mi0) is None:
            continue
        arr = {k: [] for k in ("bs", "as", "bl", "al")}
        last, bad = None, False
        for k, x in enumerate(dd):
            lo = mi0 if k == 0 else 0
            qs, ql = x.q.get((E, "C", Ks)), x.q.get((E, "C", Kl))
            if qs is None or ql is None:
                if last is None:
                    bad = True
                    break
                for key, v in zip(("bs", "as", "bl", "al"), last):
                    arr[key].append(np.full(iq.N_MIN - lo, v, np.float32))
                continue
            seg = (qs[0][lo:], qs[1][lo:], ql[0][lo:], ql[1][lo:])
            if last is not None:
                seg = tuple(np.where(np.isfinite(s), s, l).astype(np.float32) for s, l in zip(seg, last))
            for key, v in zip(("bs", "as", "bl", "al"), seg):
                arr[key].append(v)
            last = tuple(float(s[-1]) for s in seg)
        if bad:
            continue
        p = {k: np.concatenate(v) for k, v in arr.items()}
        if not (np.isfinite(p["bs"][0]) and np.isfinite(p["al"][0])):
            continue
        out.append(dict(t0=t0, E=E, wd=wd, H=H, delta=delta, width=WC, mi0=mi0, Ks=Ks, Kl=Kl, S=float(S), F0=float(F0),
                        dates=hold, off=off, **p))
    return out, fwd


def to_trade_call(p, F, slip=0.5, rule=None, decide=I.DECIDE, band=I.BAND) -> Trade | None:
    """isim.to_trade 的 call 版：记账相同，到期日按 call 的内在价值；Ks·(1 − 0.25%) < F < Kl 时按盘口买回短腿。"""
    c = I._ctx(p, F, slip)
    m, cost0 = c["m"], c["cost0"]
    if not (cost0 < 0) or not np.isfinite(cost0):
        return None
    risk = (p["Kl"] - p["Ks"]) * 100 + cost0
    off, H = p["off"], p["H"]
    ends = [int(off[k + 1]) - 1 for k in range(H)]
    k_exit = None if rule is None else rule(c)
    legs = [Leg(p["E"], "C", p["Ks"], -1), Leg(p["E"], "C", p["Kl"], 1)]
    pnl, prev = [], cost0 + 2 * I.FEE
    for k in range(H):
        if k_exit is not None and k_exit <= ends[k]:
            pnl.append(c["close"][k_exit] - 2 * I.FEE - prev)
            return Trade(p["t0"], legs, cost0, risk, list(p["dates"][:k + 1]), np.array(pnl), "i_rule", {})
        pnl.append(m[ends[k]] - prev)
        prev = m[ends[k]]
    S, Ks, Kl = p["S"], p["Ks"], p["Kl"]
    i = int(off[H]) + decide
    f = float(F[i]) if i < len(F) else np.nan
    if not np.isfinite(f):
        f = S
    if Ks * (1 - band) < f < Kl and np.isfinite(c["ms"][i]):
        buy = float(c["ms"][i] + slip * c["hs_s"][i])
        final = 100 * (-buy + max(S - Kl, 0.0)) - I.FEE
        kind = "i_buyback"
    else:
        final = 100 * (-max(S - Ks, 0.0) + max(S - Kl, 0.0))
        kind = "i_expiry"
    pnl.append(final - prev)
    return Trade(p["t0"], legs, cost0, risk, list(p["dates"]), np.array(pnl), kind, {})


def _cal(sym):
    if sym == "IWM":
        return P.calendar()
    import l_spy1550
    return l_spy1550.calendar()


def _job(a):
    sym, idx = a
    P.SYM = sym
    cal = _cal(sym)
    days = P.Days(n=12)
    mi0, slots, _ = WING[sym]
    out = {}
    for i in idx:
        wd = cal[i].weekday()
        for H in [h for (w, h) in slots if w == wd]:
            ps, fwd = call_one(days, cal, i, wd, H, mi0)
            for p in ps:
                for slip in (0.5, 1.0):
                    y = to_trade_call(p, fwd, slip, CS2 if H >= 2 else None)
                    if y is not None:
                        out.setdefault((sym, wd, H, p["delta"], slip), {})[p["t0"]] = y
    return out


def build():
    out, t0 = {}, time.time()
    for sym, procs in (("IWM", 3), ("SPY", 2)):
        P.SYM = sym
        cal = _cal(sym)
        mi0, slots, start = WING[sym]
        have = {p.stem.split("_")[1] for p in iq.CACHE.glob(f"{sym}_*.parquet")}
        wds = {w for w, _ in slots}
        idx = [i for i, t in enumerate(cal) if t.weekday() in wds and f"{t:%Y%m}" in have and t >= start]
        with mp.get_context("spawn").Pool(procs) as pool:
            for k, r in enumerate(pool.imap_unordered(_job, [(sym, idx[k:k + 8]) for k in range(0, len(idx), 8)])):
                for a, b in r.items():
                    out.setdefault(a, {}).update(b)
                if k % 10 == 0:
                    print(f"{sym} {k + 1} 组，{sum(len(v) for v in out.values())} 笔，{time.time() - t0:.0f}s", flush=True)
    OUTP.write_bytes(pickle.dumps(out, protocol=5))
    print(f"写出 {OUTP.name}：{len(out)} 个 (开仓位, Δc, slip)，{sum(len(v) for v in out.values())} 笔，{time.time() - t0:.0f}s")


@lru_cache(maxsize=None)
def table():
    return pickle.loads(OUTP.read_bytes())


CFG = {"dc": None, "mode": "condor", "stats": {}}


def merge(x: Trade, y: Trade, mode: str) -> Trade:
    """put 单 x + 同到期 call 单 y → 一笔铁鹰（legs 只留 put 腿给尾部预算用）。"""
    dates = sorted(set(x.dates) | set(y.dates))
    at = {d: k for k, d in enumerate(dates)}
    pnl = np.zeros(len(dates))
    for t, v in zip(x.dates, x.pnl):
        pnl[at[t]] += v
    for t, v in zip(y.dates, y.pnl):
        pnl[at[t]] += v
    cost0 = x.cost0 + y.cost0
    risk = max(x.risk - x.cost0, y.risk - y.cost0) + cost0 if mode == "condor" else x.risk
    return replace(x, cost0=cost0, risk=risk, dates=dates, pnl=pnl, info=dict(x.info, wing=y.legs[0].strike, wing_pnl=float(y.pnl.sum())))


def wing(trades, slip):
    """给盘中成交的持有到期 put 单加 call 翼（CFG["dc"] 为 None 时原样返回）。"""
    dc = CFG["dc"]
    if dc is None:
        return trades
    import transfer as TR
    lib = TR._lib()
    tb = table()
    out, st = [], CFG["stats"]
    for x in trades:
        n = x.info["stream"]
        if "~" in n or not x.exit.startswith("i_"):
            out.append(x)
            continue
        d = lib.stream_def(n)
        if d["tp"] is not None or (d["wd"], d["H"]) not in WING.get(d["sym"], (0, ()))[1]:
            out.append(x)
            continue
        y = tb.get((d["sym"], d["wd"], d["H"], dc, slip), {}).get(x.t0)
        if y is None or y.legs[0].exp != x.legs[0].exp:
            st["miss"] = st.get("miss", 0) + 1
            out.append(x)
            continue
        st["wing"] = st.get("wing", 0) + 1
        out.append(merge(x, y, CFG["mode"]))
    return out


def patch(R3):
    orig = R3.build
    if getattr(orig, "_wing", False):
        return

    def build(weights, slip, gates, *a, **k):
        tr, sym = orig(weights, slip, gates, *a, **k)
        return wing(tr, slip), sym
    build._wing = True
    R3.build = build


# ---------------------------------------------------------------- 评估

OPTS = (None,) + DC


def main():
    import polars as pl
    import r3_gapaware as R3
    import s22_sf2 as S22          # 载入 VS 选档并补登记 sf2 的流
    V, B, LS, U = S22.V, S22.B, S22.LS, S22.U
    patch(R3)
    BAND = (0.5, 1.5)
    vs = {f: B.picks("+sf2_L")[f"{f}|稳健"]["w"] for f in B.ORDER}
    ml = {f: B.picks("_L")[f"{f}|稳健"]["w"] for f in B.ORDER}
    bases = (("VS1", vs, 1.0, "surv_0.35"), ("VS15", vs, 1.5, "surv_0.5"), ("V2", ml, 2.0, "surv_0.65"))
    full_cal, hold_cal = LS["cal_of"](*B.FULL), LS["cal_of"](*LS["HOLD"])

    def go(w, mode, cal, f, dc, slip=0.5, cap=25_000, wmode="condor"):
        CFG.update(dc=dc, mode=wmode)
        return V.run(w, mode, cal, V.sizer("rv", BAND, V.TRAIN[f]), slip, cap)

    wf, full, tl, picks = [], [], [], []
    for base, per, k, mode in bases:
        chosen = {}
        for f in B.ORDER:
            w = B.scaled(per[f], k)
            sc = {dc: V.stats(go(w, mode, LS["cal_of"](*V.TRAIN[f]), f, dc)[0])["calmar"] for dc in OPTS}
            chosen[f] = max(OPTS, key=lambda x: sc[x])
            picks.append(dict(base=base, fold=f, pick=str(chosen[f]), **{f"train_{x}": v for x, v in sc.items()}))
            print(base, f, "训练段挑", chosen[f], {str(a): round(b, 2) for a, b in sc.items()}, flush=True)
        rows = [(str(dc), {f: dc for f in B.ORDER}, "condor") for dc in OPTS] + [("wf", chosen, "condor"), ("wf_addon", chosen, "addon")]
        for lab, dcs, wmode in rows:
            name = f"{base}+{lab}"
            g, worst = 1.0, 0.0
            for f in ("F1", "F2", "F3"):
                eq, done, _ = go(B.scaled(per[f], k), mode, LS["cal_of"](*B.FOLDS[f][1]), f, dcs[f], wmode=wmode)
                s = V.stats(eq)
                wf.append(dict(label=name, fold=f, dc=str(dcs[f]), n=len(done), **s))
                g, worst = g * (1 + s["ret"]), min(worst, s["dd"])
            w = B.scaled(per["FINAL"], k)
            CFG["stats"] = {}
            eq, done, _ = go(w, mode, full_cal, "FINAL", dcs["FINAL"], wmode=wmode)
            ws = dict(CFG["stats"])
            s = V.stats(eq)
            h = V.stats(go(w, mode, hold_cal, "FINAL", dcs["FINAL"], wmode=wmode)[0])
            yr = eq.with_columns(y=pl.col("date").dt.year()).group_by("y", maintain_order=True).agg(pl.col("equity").last())
            yv = [1.0] + yr["equity"].to_list()
            wpnl = sum(q * x.info.get("wing_pnl", 0.0) for x, q in done)
            sz = V.sizer("rv", BAND, V.TRAIN["FINAL"])
            CFG.update(dc=dcs["FINAL"], mode=wmode)
            row = dict(label=name, dc=str(dcs["FINAL"]), n=len(done), **s, hold_cagr=h["cagr"], hold_dd=h["dd"],
                       hold_calmar=h["calmar"], wf_growth=g, wf_worst_dd=worst, wing_n=ws.get("wing", 0), wing_miss=ws.get("miss", 0),
                       wing_pnl=wpnl, **V.robust(w, mode, sz, eq, done),
                       **{f"y{a}": yv[i + 1] / yv[i] - 1 for i, a in enumerate(yr["y"])})
            if lab.startswith("wf"):
                row.update({f"calmar_{sl:g}_{cp // 1000}k": V.stats(go(w, mode, full_cal, "FINAL", dcs["FINAL"], sl, cp, wmode)[0])["calmar"]
                            for sl, cp in U.CONDS})
                CFG.update(dc=dcs["FINAL"], mode=wmode)
                tl += V.tails(name, w, mode, sz)
            full.append(row)
            print(f"{name:16s} L {s['cagr'] * 100:6.1f}% / {s['dd'] * 100:6.1f}%  Calmar {s['calmar']:.2f}  Sharpe {s['sharpe']:.2f}"
                  f"  保留 {h['cagr'] * 100:6.1f}% / {h['dd'] * 100:5.1f}% ({h['calmar']:.2f})  滚动 ×{g:.2f} / {worst * 100:.1f}%"
                  f"  翼 {ws.get('wing', 0)} 笔 ${wpnl:,.0f}（缺 {ws.get('miss', 0)}）  去一笔 {row['drop_trade']:.2f} 一周 {row['drop_week']:.2f}"
                  f"  {len(done)} 笔", flush=True)
    out = iq.HERE / "out"
    pl.DataFrame(wf).write_csv(out / "s23_wf.csv")
    pl.DataFrame(full).write_csv(out / "s23_full.csv")
    pl.DataFrame(picks).write_csv(out / "s23_pick.csv")
    if tl:
        pl.DataFrame(tl).write_csv(out / "s23_tail.csv")


if __name__ == "__main__":
    if sys.argv[1:2] == ["build"]:
        build()
    else:
        main()
