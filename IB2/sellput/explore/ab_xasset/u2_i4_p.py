"""U 口径重测 试错表"B4/B4X 之后"与"同日重审"两行（opt/b7_research）以及 B3 之后的"周五价外保护 put"（opt/b4_hedge）。

U 的交易（R3.build → MIN_0.25%，含 RUTW 补位）进各原研究的账户引擎：
  * 保护腿 / 对冲腿：直接作为交易进 u2_i2_lib.port（与 U 逐位相同的账户循环）。exec 口径（B7 首轮与重审）= 保护腿只占额度、
    不进尾部账本（info["nobook"]），排在当天短仓之后；计入账本（P5 / P5s、b4_hedge）= 排在当天最前，其情景赔付进账本，可释放短仓预算。
  * J1 / J1s / J3（当日新单 MILP 联合分配）、G6（旧仓替换）：原引擎 allocation.portfolio_j1、inventory.portfolio_exit 只认整数张、
    只冲击 IWM / SPY。这里把 RUTW 补位单换成"0.1 张 RUTW"的迷你合约（腿数量、权利金、风险、逐日损益同乘 0.1），整数张迷你合约
    = U 的 0.1 张取整；冲击函数换成同时给 RUTW（与 IWM 同跌）的版本。selfcheck 核对无规则时与 U 的权益曲线一致。
档位：U 现行默认 B4G / B4XG / C80G + 当年的 B4 / B4X；6 个条件。

预先登记（参数照原研究，不重选）
  prot   B7 保护 put：每个周五买 1 档 IWM put（P1 = 10–14 天 / 价外 7%、P2 = 10–14 天 / 10%、P3 = 17–25 天 / 7%、P4 = 17–25 天 / 10%），
         持有 5 个交易日后卖出；每笔借方 = 上一日权益 × 预算（0.25% / 0.5% / 1% / 2%）；exec 口径。
  p5     P3 / P4 × 4 档预算，保护腿计入尾部账本（先买）。
  p5s    P3 × 4 档预算，计入账本 + 账本级浅跌上限（SHALLOW = IWM/SPY 同跌 (1.5%,1%)、(3%,2%)、(4.5%,3%)，上限 = 同档同条件
         基线在 SHALLOW 下的历史最坏值，每天生效）。
  j3c    FIFO + 同一浅跌上限（对照）；j3 = J1 的 MILP 联合分配 + 浅跌上限。
  j1     binding 日（FIFO 被尾部 / 额度削减且当天 ≥ 2 笔新单）用 MILP 联合分配，前 12 个月一律 FIFO；j1s 再加"浅跌情景亏损不超过 FIFO"护栏。
  j1s2   j1s 过 R2 线的档位（B4XG）再过 U 晋级后两关：账本尾部、邻域 Calmar（另报 REP）。
  g6     旧仓替换诊断：多日流（iwm_fri2、spy_thu6、spy_fri5 及 RUTW 补位）当天收盘可平，只要平掉能让今天的新单多成交就平
         （按剩余可赚比例从低到高贪心），平仓价 = 当天收盘 mid − slip × 半价差 − 佣金。
  hold   旧仓净持有价值（frontier.replacement_value / walk_forward）：沿基线路径记录每个"旧仓 × binding 日"平掉它能多成交的新单的事后损益
         减去继续持有的价值（net）；报"全部替换"的 net 合计与按季度前向检验（训练标签须在检验季前成熟）的实现 net。
  hedge  b4_hedge：每个有 iwm_fri1_w4 开仓的周五，买与它同到期（周一）的 IWM / SPY 价外 5% / 7% put，权利金预算 0.1% / 0.2% / 0.4% 权益，
         排当天最前、计入尾部账本；档位权重 × k ∈ {1.00, 1.04, 1.08, 1.12, 1.16}（原 B2 × 1.14–1.32）。
判定：对同档"年化更高且回撤不深"≥ 5/6 且对同档纯杠杆前沿回撤优势 6/6 为正（R2 规则按 U 缩放）；另报 Calmar 变高的条件数与 Calmar 变化中位
（B7 原报法）。
输出 out/u2_i4_p_<stage>.csv、logs/u2_i4_p_<stage>.log。用法：python -B u2_i4_p.py <check|prot|p5|p5s|j3|j1|j1s|j1s2|g6|hold|hedge>
"""
from __future__ import annotations

import datetime as dt
import math
import statistics as st
import sys
from dataclasses import replace
from functools import lru_cache

import numpy as np
import polars as pl

import common as C
import u2_i2_bcommon as B
import u2_i2_lib as X
import unified as U

sys.path[:0] = [str(C.OPT / "b7_research"), str(C.OPT / "b2_gate_research"), str(C.OPT)]
import tail as TL  # noqa: E402

TIERS = ("B4G", "B4XG", "C80G", "B4", "B4X")
BUDGETS = (0.0025, 0.005, 0.01, 0.02)
SHALLOW = ((0.015, 0.01), (0.03, 0.02), (0.045, 0.03))
LOG = None


def P(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    if LOG:
        LOG.write(s + "\n")
        LOG.flush()


# ---------------------------------------------------------------- U 交易、迷你 RUTW、冲击函数
@lru_cache(maxsize=None)
def u_trades(tier, slip):
    w, scen, caps = X.tier(tier)
    tr, sym = X.build(w, slip)
    return tuple(tr), sym, scen, caps


def mini(tr, sym):
    if sym[tr.info["stream"]] != "RUTW":
        return tr
    return replace(tr, legs=[replace(l, qty=l.qty * 0.1) for l in tr.legs], cost0=tr.cost0 * 0.1, risk=tr.risk * 0.1,
                   pnl=tr.pnl * 0.1)


_CUR = [None]


class _Rec(dict):
    def __getitem__(self, k):
        _CUR[0] = k
        return dict.__getitem__(self, k)


@lru_cache(maxsize=None)
def spot_rec():
    sp = X.spot()
    return {"IWM": _Rec(sp["IWM"]), "SPY": dict(sp["SPY"]), "RUTW": dict(sp["RUTW"])}


def shocked_u(spots, scen):
    t = _CUR[0]
    r = X.spot()["RUTW"][t]
    return [{"IWM": spots["IWM"] * (1 - di), "SPY": spots["SPY"] * (1 - ds), "RUTW": r * (1 - di)} for di, ds in scen]


def patch():
    import allocation as AL
    import inventory as INV
    for m in (TL, AL, INV):
        m.shocked = shocked_u
    return AL, INV


# ---------------------------------------------------------------- 指标与判定
def met(eq_dollar, cap):
    return X.metrics(eq_dollar.with_columns(pl.col("equity") / cap))


def judge(label, rows, tier, csv, extra=None):
    j = B.report(f"{tier} {label}", rows, {tier: tier}, LOG, csv)[tier]
    base, _ = B.base(tier)
    cal_up = sum(a["calmar"] > b["calmar"] for a, b in zip(rows, base))
    dcal = st.median(a["calmar"] / b["calmar"] - 1 for a, b in zip(rows, base))
    P(f"    Calmar 变高 {cal_up}/6，Calmar 变化中位 {dcal:+.1%}" + (f"；{extra}" if extra else ""))
    csv[-1].update(cal_up=cal_up, dcal_med=dcal)
    return j


# ---------------------------------------------------------------- check
def s_check():
    AL, INV = patch()
    for tier in ("B4G", "C80G", "B4"):
        for slip, cap in X.CONDS:
            tr, sym, scen, caps = u_trades(tier, slip)
            ref = U.run(*X.tier(tier), slip, cap)[0]["equity"].to_numpy()
            mt = [mini(x, sym) for x in tr]
            e1 = AL.portfolio_j1(mt, X.lib().CAL, 0.1, cap, spot_rec(), sym, scen, caps, mode="screen")[0]["equity"].to_numpy() / cap
            e2 = INV.portfolio_exit(mt, X.lib().CAL, 0.1, cap, spot_rec(), sym, scen, caps, policy=None)[0]["equity"].to_numpy() / cap
            e3 = X.port(list(tr), sym, scen, caps, cap)[0]["equity"].to_numpy()
            P(f"{tier} slip {slip} ${cap:,}: |J1 screen − U| {np.max(np.abs(e1 - ref)):.2e}  |portfolio_exit − U| {np.max(np.abs(e2 - ref)):.2e}"
              f"  |port − U| {np.max(np.abs(e3 - ref)):.2e}")


# ---------------------------------------------------------------- 保护腿
@lru_cache(maxsize=None)
def prot_trades(var, slip):
    import gate_lib as gl
    import protection as PR
    import selection as SEL
    off = gl.Offline()
    b = SEL.load_iwm_book(off, slip)
    w, o = PR.VARIANTS[var]
    return tuple(PR.gen(b, w, o))


def with_prot(tier, slip, var, budget, in_book):
    tr, sym, scen, caps = u_trades(tier, slip)
    pr = [replace(x, info={"stream": "prot_IWM", "w": budget / 0.1, "nobook": not in_book}) for x in prot_trades(var, slip)]
    sym = {**sym, "prot_IWM": "IWM"}
    return (pr + list(tr)) if in_book else (list(tr) + pr), sym, scen, caps


def run_prot(tier, var, budget, in_book, extra=None):
    def f(slip, cap):
        trs, sym, scen, caps = with_prot(tier, slip, var, budget, in_book)
        kw = {}
        if extra is not None:
            kw["extra_caps"] = [(SHALLOW, extra[(slip, cap)])]
        return X.port(trs, sym, scen, caps, cap, **kw)[0]
    return X.run6(f)


def shallow_caps(tier):
    """每个条件的基线账本在 SHALLOW 下的历史最坏值（所有有新单的日子），作每天生效的浅跌上限。"""
    patch()
    out = {}
    for slip, cap in X.CONDS:
        tr, sym, scen, caps = u_trades(tier, slip)
        eq, done = X.port(list(tr), sym, scen, caps, cap)
        curve = dict(zip(eq["date"].to_list(), (eq["equity"] * cap).to_list()))
        prev = dict(zip(X.lib().CAL, [cap] + list(curve.values())[:-1]))
        w = TL.book_worst([(mini(x, sym), u * (10 if sym[x.info["stream"]] == "RUTW" else 1)) for x, u in done], X.lib().CAL,
                          spot_rec(), sym, SHALLOW, prev)
        out[(slip, cap)] = tuple(-v for v in w)
    return out


def s_prot():
    csv = []
    for tier in TIERS:
        for var in ("P1", "P2", "P3", "P4"):
            for b in BUDGETS:
                judge(f"{var}@{b}", run_prot(tier, var, b, False), tier, csv)
    B.write_csv(csv, C.OUT / "u2_i4_p_prot.csv")


def s_p5():
    csv = []
    for tier in TIERS:
        for var in ("P3", "P4"):
            for b in BUDGETS:
                judge(f"P5 {var}@{b}", run_prot(tier, var, b, True), tier, csv)
    B.write_csv(csv, C.OUT / "u2_i4_p_p5.csv")


def s_p5s():
    csv = []
    for tier in TIERS:
        ex = shallow_caps(tier)
        for b in BUDGETS:
            judge(f"P5s P3@{b}", run_prot(tier, "P3", b, True, ex), tier, csv)
    B.write_csv(csv, C.OUT / "u2_i4_p_p5s.csv")


# ---------------------------------------------------------------- J1 / J3 / G6（原引擎 + 迷你 RUTW）
def start_of():
    c0 = X.lib().CAL[0]
    return dt.date(c0.year + 1, c0.month, 1)


def s_j1(guard=False, label="j1"):
    AL, _ = patch()
    csv = []
    for tier in TIERS:
        stats_all = []

        def f(slip, cap):
            tr, sym, scen, caps = u_trades(tier, slip)
            mt = [mini(x, sym) for x in tr]
            eq, done, cut, stats = AL.portfolio_j1(mt, X.lib().CAL, 0.1, cap, spot_rec(), sym, scen, caps, mode="run",
                                                  start=start_of(), shallow_guard=guard)
            stats_all.append(stats)
            return eq.with_columns(pl.col("equity") / cap)
        rows = X.run6(f)
        judge(label.upper(), rows, tier, csv, "改了分配的日子 " + "/".join(str(s["changed_days"]) for s in stats_all)
              + "，回退 FIFO " + "/".join(str(s["fallback_days"]) for s in stats_all))
    B.write_csv(csv, C.OUT / f"u2_i4_p_{label}.csv")


def s_j1s():
    s_j1(True, "j1s")


def s_j3():
    AL, _ = patch()
    csv = []
    for tier in TIERS:
        ex = shallow_caps(tier)

        def fc(slip, cap):
            tr, sym, scen, caps = u_trades(tier, slip)
            return X.port(list(tr), sym, scen, caps, cap, extra_caps=[(SHALLOW, ex[(slip, cap)])])[0]

        def fj(slip, cap):
            tr, sym, scen, caps = u_trades(tier, slip)
            mt = [mini(x, sym) for x in tr]
            eq = AL.portfolio_j1(mt, X.lib().CAL, 0.1, cap, spot_rec(), sym, scen, caps, mode="run", start=start_of(),
                                 extra_scen=SHALLOW, extra_caps=ex[(slip, cap)])[0]
            return eq.with_columns(pl.col("equity") / cap)
        rc = X.run6(fc)
        judge("J3c（FIFO + 浅跌上限）", rc, tier, csv)
        rj = X.run6(fj)
        judge("J3（MILP + 浅跌上限）", rj, tier, csv,
              f"对 J3c 双优 {X.dual(rj, rc)}/6")
    B.write_csv(csv, C.OUT / "u2_i4_p_j3.csv")


def j1s_run(w, scen, caps, slip, cap):
    """J1s 在任意权重 / 上限上的一次运行（迷你 RUTW），返回 (权益 / 本金, done, sym)。"""
    AL, _ = patch()
    tr, sym = X.build(w, slip)
    mt = [mini(x, sym) for x in tr]
    eq, done = AL.portfolio_j1(mt, X.lib().CAL, 0.1, cap, spot_rec(), sym, scen, caps, mode="run", start=start_of(),
                               shallow_guard=True)[:2]
    return eq.with_columns(pl.col("equity") / cap), done, sym


def ledger_of(done, sym, eq, cap, eval_scen, out):
    """u2_i2_bcommon.ledger_worst 的同一算法，账本来自给定的 done（周一 / 周五开仓日新单下完后，内在价值 / 定仓权益的历史最坏）。"""
    sp = X.spot()
    v = eq["equity"].to_numpy() * cap
    prev = dict(zip(X.lib().CAL, np.concatenate([[cap], v[:-1]])))
    by = {}
    for tr, u in done:
        by.setdefault(tr.t0, []).append((tr, u))
    for wd in (0, 4):
        live = []
        for t_ in X.lib().CAL:
            live = [(tr, u) for tr, u in live if tr.dates[-1] > t_]
            if t_ in by:
                live += by[t_]
                if t_.weekday() != wd:
                    continue
                sh = [{"IWM": sp["IWM"][t_] * (1 - di), "SPY": sp["SPY"][t_] * (1 - ds), "RUTW": sp["RUTW"][t_] * (1 - di)}
                      for di, ds in eval_scen]
                for j, x in enumerate(sh):
                    val = sum(u * X.tail().unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym[tr.info["stream"]]])
                              for tr, u in live)
                    out[wd][j] = max(out[wd][j], -val / prev[t_])


def s_j1s2():
    """j1s 按 R2 规则过线的档位（B4XG）再过 U 晋级的后两关：账本尾部不深（TAIL_SCEN，6 条件取最差，> 0.1pp 记更深）、
    邻域 Calmar 中位更高（robust.draws 40 次，$25k slip 0.5，同一组随机数）；另报 REP 段 6 条件中位。"""
    import robust
    S = X.S()
    for tier in ("B4XG",):
        w, scen, caps = X.tier(tier)
        rows, lw = [], {0: [0.0] * len(S.TAIL_SCEN), 4: [0.0] * len(S.TAIL_SCEN)}
        for slip, cap in X.CONDS:
            eq, done, sym = j1s_run(w, scen, caps, slip, cap)
            rows.append(dict(slip=slip, capital=cap, **X.metrics(eq)))
            ledger_of(done, sym, eq, cap, S.TAIL_SCEN, lw)
        lw_b = B.ledger_worst(w, scen, caps, S.TAIL_SCEN)
        deeper = {wd: max((c - b) * 100 for c, b in zip(lw[wd], lw_b[wd])) for wd in (4, 0)}
        nb = [X.metrics(j1s_run(wi, scen, robust.scale_caps(caps, k), 0.5, 25_000)[0])["calmar"]
              for wi, k in robust.draws(w, 40)[1:]]
        nb_b = X.nb_cal(w, scen, caps)
        base, _ = B.base(tier)
        rep = float(np.median([r["REP"] for r in rows]))
        rep_b = float(np.median([r["REP"] for r in base]))
        ok = max(deeper.values()) <= 0.1 and float(np.median(nb)) > nb_b["nb_cal"] and X.dual(rows, base) == 6
        P(f"{tier} J1S：双优 {X.dual(rows, base)}/6 | 尾部最深多 周五 {deeper[4]:+.2f}pp 周一 {deeper[0]:+.2f}pp | 邻域 Calmar {np.median(nb):.2f} 对 "
          f"{nb_b['nb_cal']:.2f}（p10 {np.quantile(nb, 0.1):.2f} 对 {nb_b['nb_cal_p10']:.2f}）| REP 中位 {rep:.1%} 对 {rep_b:.1%} | U 晋级 {'过' if ok else '不过'}")


G6_STREAMS = ("iwm_fri2", "spy_thu6", "spy_fri5")


def paths_for(trs, sym, slip):
    import transfer as TR
    L = X.lib()
    out = {}
    for tr in trs:
        st_ = tr.info["stream"].split("~")[0]
        if st_ not in G6_STREAMS:
            continue
        d = L.stream_def(st_)
        p = TR.panel(sym[tr.info["stream"]]).get((d["wd"], d["H"], d["delta"], d["width"]), {}).get(tr.t0)
        if p is None:
            continue
        f = 0.1 if sym[tr.info["stream"]] == "RUTW" else 1.0
        m, h = np.asarray(p["m"], float), np.asarray(p["h"], float)
        out[(slip, tr.t0, tr.legs[0].exp, tr.legs[0].strike, tr.legs[1].strike)] = {"mark": m * f, "close": (m - slip * h) * f}
    return out


def s_g6():
    _, INV = patch()
    import run_inventory2 as RI
    csv = []
    for tier in TIERS:
        nex = []

        def f(slip, cap):
            tr, sym, scen, caps = u_trades(tier, slip)
            mt = [mini(x, sym) for x in tr]
            INV.PATHS.clear()
            INV.PATHS.update(paths_for(mt, sym, slip))
            INV.FEE_LEG = 0.65
            eq, done, cut, ex = INV.portfolio_exit(mt, X.lib().CAL, 0.1, cap, spot_rec(), sym, scen, caps, policy=RI.POLICIES["G6"],
                                                   slip=slip)
            nex.append(ex)
            return eq.with_columns(pl.col("equity") / cap)
        rows = X.run6(f)
        judge("G6（旧仓替换）", rows, tier, csv, "提前平仓笔数 " + "/".join(map(str, nex)))
    B.write_csv(csv, C.OUT / "u2_i4_p_g6.csv")


def s_hold():
    _, INV = patch()
    import frontier as FR
    rows = []
    for tier in ("B4G", "B4XG", "B4", "B4X"):
        for slip, cap in X.CONDS:
            tr, sym, scen, caps = u_trades(tier, slip)
            mt = [mini(x, sym) for x in tr]
            INV.PATHS.clear()
            INV.PATHS.update(paths_for(mt, sym, slip))
            log = []
            eq, _, _, ex = INV.portfolio_exit(mt, X.lib().CAL, 0.1, cap, spot_rec(), sym, scen, caps,
                                              policy=lambda ctx: FR.replacement_value(ctx, log), slip=slip)
            bind = [r for r in log if r["binding"]]
            pos = [r for r in bind if r["dunits_new"] > 0]
            wf = FR.walk_forward(log)
            r = dict(tier=tier, slip=slip, capital=cap, obs=len(log), binding=len(bind), frees=len(pos),
                     hold_adv_pos_share=float(np.mean([r["hold_adv"] > 0 for r in log])) if log else float("nan"),
                     net_pos_share=float(np.mean([r["net"] > 0 for r in pos])) if pos else float("nan"),
                     net_all_pct=float(sum(r["net"] / r["equity"] for r in pos) * 100),
                     wf_chosen=wf.get("chosen", 0), wf_net_pct=wf.get("realized_net_sum_pct_equity", 0.0),
                     wf_q_pos=wf.get("quarters_positive", 0), wf_q_neg=wf.get("quarters_negative", 0))
            rows.append(r)
            P(" ".join(f"{k}={v:.4g}" if isinstance(v, float) else f"{k}={v}" for k, v in r.items()))
    B.write_csv(rows, C.OUT / "u2_i4_p_hold.csv")


# ---------------------------------------------------------------- b4_hedge
_Q = {}


def quotes(sym):
    if sym not in _Q:
        q = pl.read_parquet(C.OPT / "_enriched" / f"{sym}_dte50.parquet",
                            columns=["date", "expiration", "strike", "right", "bid", "ask", "mid", "F"])
        _Q[sym] = q.filter(pl.col("right") == "P")
    return _Q[sym]


@lru_cache(maxsize=None)
def hedges(tier, slip, sym, m):
    """同 b4_hedge.build_hedges：每个有 iwm_fri1_w4（含 RUTW 补位）开仓的周五，买与它同到期的 sym put，行权价最接近 F × (1 − m)。"""
    tr, _, _, _ = u_trades(tier, slip)
    fri = {}
    for x in tr:
        if x.t0.weekday() == 4 and x.info["stream"] == "iwm_fri1_w4":
            fri[x.t0] = x.legs[0].exp
    q = quotes(sym)
    settle = X.spot()[sym]
    from bt import Leg, Trade
    out = []
    for t, E in sorted(fri.items()):
        d = q.filter((pl.col("date") == t) & (pl.col("expiration") == E))
        if d.is_empty() or settle.get(E) is None:
            continue
        F = float(d["F"][0])
        s = d["strike"].to_numpy()
        r = d.row(int(np.argmin(np.abs(s - F * (1 - m)))), named=True)
        if r["bid"] == 0 and r["ask"] == 0:
            continue
        entry = r["mid"] + slip * (r["ask"] - r["bid"]) / 2
        intr = max(r["strike"] - settle[E], 0.0)
        p0 = (r["mid"] - entry) * 100 - 0.65
        p1 = (intr - r["mid"]) * 100 - (0.65 if intr > 0 else 0.0)
        out.append(Trade(t, [Leg(E, "P", float(r["strike"]), 1)], entry * 100, entry * 100 + 0.65, [t, E], np.array([p0, p1]),
                         "expiry", {}))
    return tuple(out)


def s_hedge():
    csv = []
    for tier in ("B4G", "B4XG", "B4"):
        w0, scen, caps = X.tier(tier)
        for hs in ("IWM", "SPY"):
            for m in (0.05, 0.07):
                for p in (0.001, 0.002, 0.004):
                    for k in (1.00, 1.04, 1.08, 1.12, 1.16):
                        def f(slip, cap):
                            wk = {n: v * k for n, v in w0.items()}
                            tr, sym = X.build(wk, slip)
                            hd = [replace(x, info={"stream": f"hedge_{hs}", "w": p / 0.1}) for x in hedges(tier, slip, hs, m)]
                            return X.port(hd + tr, {**sym, f"hedge_{hs}": hs}, scen, caps, cap)[0]
                        judge(f"hedge {hs} m{m} p{p} k{k:.2f}", X.run6(f), tier, csv)
    B.write_csv(csv, C.OUT / "u2_i4_p_hedge.csv")


if __name__ == "__main__":
    it = sys.argv[1]
    LOG = open(C.HERE / "logs" / f"u2_i4_p_{it}.log", "w", encoding="utf-8")
    globals()["s_" + it]()
