"""U3 CPI 公布后一天的 put 价差：作为新流加到 C80G / B4G / B4XG 上，按 README 的晋级规则验收。

为什么：逐笔快筛（[头脑风暴](../../../../.agents/notes/proposed/feature/2026-10-08-brainstorm-beyond-weekday-put-spreads.md)）里，
CPI 公布当天收盘开、次日到期的 1 天 put 价差在 IWM / SPY / RUTW / SPXW 上每 1 美元最大亏损 +1.5% 到 +2.1%（t 2.7–12），
最差一笔 −1% 到 −12%；同期其余平日 1 天单约为 0。它开在周二到周四，持仓不过周末，不进周五 / 周一账本——
试错表里过了 R2 线又卡在账本的候选，都是多开了周五或周一的单。

预先登记（看账户层结果前写死）
  新流   CPI 公布当天（cpi_dates.csv；周一到周四，落在周五的跳过：那一笔会持有过周末、进周五账本）收盘开，下一个交易日到期，
         0.20Δ、宽 4%（与快筛相同），持有到期，到期按 U 的 IBKR 规则买回短腿；门槛与其他流相同（VIX ≤ 30；h = 1 不受 FOMC 规则）。
    S    SPY（全段每天都有到期，不用补位）。
    I    IWM；该星期几的 IWM 次日到期挂牌之前用 RUTW 同参数的真实成交补位（与 U 的补缺口做法相同，0.1 张取整）。
  单笔比例 r ∈ {2%, 4%, 6%}，排在所有流最后（只用剩下的额度与尾部预算），其余流、上限、情景不变。
验收（README 晋级规则，三条都过）：6 条件对同档 U 基线全部双优；周五 / 周一账本任一情景不深 0.1pp 以上；邻域（robust.draws 40 次）Calmar 中位更高。
  过关的 r 里取邻域 Calmar 中位最高的一个作为推荐。
只报不判（稳健性）：
  - 去掉新流收益最高的 3 笔之后的 6 条件双优；
  - 新流逐笔按年份（2023 / 2024 / 2025 / 2026）的每 1 美元风险收益；
  - 同一假设换事件：FOMC 决议日收盘开、次日到期（同参数，SPY），看"事件后一天"是不是 CPI 特有；
  - 安慰剂噪声带见 u3_cash.py（本金 × 1.01：回撤约 ±0.4pp、账本约 +0.3pp）。
输出 out/u3_cpi.csv、logs/u3_cpi.log。用法（在 ab_xasset 下）：python -B u3_cpi.py
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import polars as pl

import common as C
import expiry_rule as ER
import u2_i2_bcommon as B
import u2_i2_lib as X
import unified as U

TIERS = ("C80G", "B4G", "B4XG")
RS = (0.02, 0.04, 0.06)
DELTA, WIDTH = 0.20, 0.04
LOG = C.HERE / "logs" / "u3_cpi.log"
CPI = B.cpi_days()


def P(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(s + "\n")


def event_trades(kind: str, slip: float, days=CPI) -> tuple[list, dict]:
    """事件后一天的成交（未带权重）：[(trade, sym)]。kind = "S"（SPY）| "I"（IWM，挂牌前 RUTW 补位）。"""
    L = X.lib()
    g = L.Gates(basis="patched")
    out = []
    for wd in (0, 1, 2, 3):
        if kind == "S":
            src = [(x, "SPY") for x in L._trades("SPY", wd, 1, DELTA, WIDTH, None, slip, g)]
        else:
            iwm = L._trades("IWM", wd, 1, DELTA, WIDTH, None, slip, g)
            t1 = min((x.t0 for x in iwm), default=None)
            src = [(x, "IWM") for x in iwm]
            src += [(x, "RUTW") for x in L._trades("RUTW", wd, 1, DELTA, WIDTH, None, slip, g) if t1 is None or x.t0 < t1]
        out += [(x, s) for x, s in src if x.t0 in days]
    return out


def build(w: dict, slip: float, extra: dict | None):
    """U 的成交 + 新流。extra = {"name": 流名, "kind": "S" | "I", "r": 单笔比例, "days": 事件日, "drop": 剔除的开仓日}。"""
    base = {k: v for k, v in w.items() if not k.startswith("evt_")}
    tr, sym = X.build(base, slip)
    c0 = set(X.lib().CAL)
    tr = [x for x in tr if x.t0 in c0]          # U 里开仓日不在 lib.CAL 的单从来不开；扩展日历后保持这一点，基线才不变
    if extra:
        name = extra["name"]
        r = w.get(name, extra["r"])
        ev = []
        for x, s in event_trades(extra["kind"], slip, extra.get("days", CPI)):
            if x.t0 in extra.get("drop", ()):
                continue
            n = name if s != "RUTW" else name + "~rutw"
            sym[n] = s
            ev.append(replace(x, info={"w": r / 0.1, "stream": n}))
        tr = tr + ER.adjust(ev, sym, slip, U.EXPIRY)
    return tr, sym


_CAL = None


def cal():
    """lib.CAL（B2 各流成交日的并集）并上事件流的开仓 / 盯市 / 到期日，起止日不变。基线也用这份日历：
    没有成交的日子只多一行不变的权益，年化与回撤不变；不并进来的话，开仓日不在 lib.CAL 里的事件单会被静默跳过。"""
    global _CAL
    if _CAL is None:
        c0 = X.lib().CAL
        days = set(c0)
        for slip in (0.5, 1.0):
            for k in ("S", "I"):
                for dd in (CPI, X.lib().FOMC_PATCHED):
                    for x, _ in event_trades(k, slip, dd):
                        days.update(x.dates)
        _CAL = [d for d in sorted(days) if c0[0] <= d <= c0[-1]]
    return _CAL


def path(w, sc, cp, slip, cap, extra=None):
    tr, sym = build(w, slip, extra)
    eq, done = X.port(tr, sym, sc, cp, cap, cal=cal())
    v = eq["equity"].to_numpy() * cap
    prev = dict(zip(eq["date"].to_list(), np.concatenate([[cap], v[:-1]])))
    return eq, done, sym, prev


def rows6(w, sc, cp, extra=None):
    return [dict(slip=s, capital=c, **X.metrics(path(w, sc, cp, s, c, extra)[0])) for s, c in X.CONDS]


def ledger(w, sc, cp, extra=None):
    """与 u2_i2_bcommon.ledger_worst 同口径：周一 / 周五开仓日新单下完后，账本在该档情景下的内在价值 / 上一收盘权益，6 条件最坏。"""
    out = {0: [0.0] * len(sc), 4: [0.0] * len(sc)}
    sp = X.spot()
    unit = X.tail().unit_payoff
    for slip, cap in X.CONDS:
        _, done, sym, prev = path(w, sc, cp, slip, cap, extra)
        by = {}
        for tr, u in done:
            by.setdefault(tr.t0, []).append((tr, u))
        for wd in (0, 4):
            live = []
            for t_ in cal():
                live = [(tr, u) for tr, u in live if tr.dates[-1] > t_]
                if t_ not in by:
                    continue
                live += by[t_]
                if t_.weekday() != wd:
                    continue
                for j, (di, ds) in enumerate(sc):
                    x = {"IWM": sp["IWM"][t_] * (1 - di), "SPY": sp["SPY"][t_] * (1 - ds), "RUTW": sp["RUTW"][t_] * (1 - di)}
                    val = sum(u * unit([(l.strike, l.qty) for l in tr.legs], x[sym[tr.info["stream"]]]) for tr, u in live)
                    out[wd][j] = max(out[wd][j], -val / prev[t_])
    return out


def nb(w, sc, cp, extra=None):
    import robust
    cal = [X.metrics(path(w2, sc, robust.scale_caps(cp, k), 0.5, 25_000, extra)[0])["calmar"]
           for w2, k in robust.draws(w, 40)[1:]]
    return dict(nb_cal=float(np.median(cal)), nb_cal_p10=float(np.quantile(cal, 0.1)))


def per_trade(kind, days=CPI):
    """新流逐笔每 1 美元最大亏损的收益（slip 0.5，含到期买回），按年份。"""
    ev = event_trades(kind, 0.5, days)
    sym = {"e": "SPY"}
    rows = []
    for x, s in ev:
        sym["e"] = s
        y = ER.adjust([replace(x, info={"w": 1.0, "stream": "e"})], sym, 0.5, U.EXPIRY)[0]
        rows.append((x.t0, float(y.pnl.sum()) / y.risk))
    return rows


def fmt_rows(rows, base):
    o = X.summ(rows, base)
    m = X.at(rows)
    return o, m, (f"{m['cagr']:.1%} / {m['dd']:.1%} Cal {m['calmar']:.2f} | P0 {m['P0']:.0%} DEV {m['DEV']:.0%} REP {m['REP']:.0%} | "
                  f"双优 {o['dual']}/6 ΔCAGR 中位 {o['d_cagr'] * 100:+.1f}pp ΔDD 中位 {o['d_dd'] * 100:+.2f}pp "
                  f"最深 {min(a['dd'] - b['dd'] for a, b in zip(rows, base)) * 100:+.2f}pp")


def main():
    LOG.write_text("", encoding="utf-8")
    for kind in ("S", "I"):
        pt = per_trade(kind)
        r = np.array([x[1] for x in pt])
        P(f"[逐笔 {kind}] n {len(r)} 均值 {r.mean():+.2%} t {r.mean() / r.std(ddof=1) * np.sqrt(len(r)):+.1f} 胜率 {(r > 0).mean():.0%} "
          f"最差 {r.min():+.1%}（{pt[int(r.argmin())][0]}）")
        for y in (2023, 2024, 2025, 2026):
            ry = np.array([x[1] for x in pt if x[0].year == y])
            if len(ry):
                P(f"    {y}: n {len(ry)} 均值 {ry.mean():+.2%} 最差 {ry.min():+.1%}")
    pf = per_trade("S", X.lib().FOMC_PATCHED)
    rf = np.array([x[1] for x in pf])
    P(f"[逐笔 FOMC 会后一天 SPY] n {len(rf)} 均值 {rf.mean():+.2%} t {rf.mean() / rf.std(ddof=1) * np.sqrt(len(rf)):+.1f} 最差 {rf.min():+.1%}")

    out = []
    for T in TIERS:
        w, sc, cp = X.tier(T)
        base = rows6(w, sc, cp)
        nb0 = nb(w, sc, cp)
        lw0 = ledger(w, sc, cp)
        lwb = B.ledger_worst(w, sc, cp, sc)          # 扩展日历上"上一收盘"可能是新插入的日子，分母差 < 0.01pp
        assert all(abs(a - b) < 1e-4 for wd in (0, 4) for a, b in zip(lw0[wd], lwb[wd])), "ledger() 与 ledger_worst 不一致"
        dif = [(a["cagr"] - b["cagr"], a["dd"] - b["dd"]) for a, b in zip(base, X.tier6(T))]
        P(f"[{T}] 扩展日历上的基线 vs U 原日历：年化差最大 {max(abs(x) for x, _ in dif) * 100:.3f}pp，回撤差最大 "
          f"{max(abs(y) for _, y in dif) * 100:.3f}pp（候选都与扩展日历上的基线比）")
        mb = X.at(base)
        P(f"\n[{T} U 基线] {mb['cagr']:.1%} / {mb['dd']:.1%} Cal {mb['calmar']:.2f} | REP {mb['REP']:.0%} | 邻域 Cal 中位 {nb0['nb_cal']:.2f}")
        for kind in ("S", "I"):
            for r in RS:
                name = f"evt_cpi_{kind}"
                ex = dict(name=name, kind=kind, r=r)
                w1 = {**w, name: r}
                rows = rows6(w1, sc, cp, ex)
                o, m, s = fmt_rows(rows, base)
                n1 = nb(w1, sc, cp, ex)
                lw = ledger(w1, sc, cp, ex)
                deeper = max(max(np.array(lw[wd]) - np.array(lw0[wd])) for wd in (0, 4))
                ok = o["dual"] == 6 and deeper <= 0.001 and n1["nb_cal"] > nb0["nb_cal"]
                P(f"  {kind} r={r:.0%} {s}")
                P(f"     账本最多深 {deeper * 100:+.2f}pp；邻域 Cal 中位 {n1['nb_cal']:.2f}（基线 {nb0['nb_cal']:.2f}）→ {'过三关' if ok else '不过'}")
                # 稳健性：去掉新流收益最高的 3 笔
                pt = sorted(per_trade(kind), key=lambda z: -z[1])[:3]
                ex2 = {**ex, "drop": frozenset(d for d, _ in pt)}
                o2, _, s2 = fmt_rows(rows6(w1, sc, cp, ex2), base)
                P(f"     去掉最好 3 笔（{', '.join(str(d) for d, _ in pt)}）：{s2}")
                out.append(dict(tier=T, kind=kind, r=r, cagr=m["cagr"], dd=m["dd"], calmar=m["calmar"], REP=m["REP"],
                                dual=o["dual"], d_cagr=o["d_cagr"], d_dd=o["d_dd"], ledger_deeper=deeper,
                                nb_cal=n1["nb_cal"], nb_cal_base=nb0["nb_cal"], promote=ok, dual_drop3=o2["dual"],
                                d_cagr_drop3=o2["d_cagr"]))
        # 同一假设换事件：FOMC 会后一天（SPY，r = 4%）
        ex = dict(name="evt_fomc_S", kind="S", r=0.04, days=X.lib().FOMC_PATCHED)
        _, _, s = fmt_rows(rows6({**w, "evt_fomc_S": 0.04}, sc, cp, ex), base)
        P(f"  FOMC 会后一天 SPY r=4%：{s}")
    pl.DataFrame(out).write_csv(C.OUT / "u3_cpi.csv")


if __name__ == "__main__":
    main()
