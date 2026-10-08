"""U 口径重测 试错表"B2 之后""B3 之后 / B4 之后""B4/B4X 之后"三行里能用账户钩子表达的方向（u2_i2_lib.port 的
order / size_mult / eq_basis / skip / extra_caps / frac / 逐日情景，外部流用 opt/b4_streams、opt/b5_fillers 缓存的真实原始成交）。

档位：U 下的现行默认 B4G / B4XG / C80G + 当年的父档 B4；6 个条件。每个候选只在同档上比。
判定（R2 规则按 6 个条件缩放，同 u2_i2_b_*）：对同档"年化更高且回撤不深"≥ 5/6，且对同档纯杠杆前沿（权重与上限同乘 k'）的回撤优势 6/6 为正。
因素倾斜一族一次试 12 个因素，按多重检验另看（单个因素过线不直接算改进）。

预先登记的候选（参数照原研究；原研究没写死的地方取最直接的版本，在名字里写明）
  B2 之后（opt/b2_*）
    drop_thu6            删 spy_thu6、不重配
    thu6_to_fri_full/half  spy_thu6 的 rf 全部 / 一半按比例转到周五流（iwm_fri1、iwm_fri1_w4、spy_fri1_w、spy_fri5）
    wing_8to4            同短腿换翼：iwm_fri1（8% 宽）、iwm_mon1（8% 宽）的 rf 并进同短腿的 4% 宽流（亦即 B4 之后的"8% 宽并入 4% 宽"）
    gate_half            存续且浮亏的 SPY 多日旧仓在场时，新开 iwm_mon2 × 0.5；unc_half = 无条件 iwm_mon2 × 0.5（对照）
    gate_iwm_all         同上条件，当天全部 IWM 新单 × 0.5
    loss_any_half_all    任一旧仓浮亏时全部新单 × 0.5
    equity_dd5_half      权益离前高 > 5% 时全部新单 × 0.5
    util70(k)            总占用上限 70%，权重 × k ∈ {1.0, 1.1, 1.2}
    loss_boost15         任一旧仓浮亏时全部新单 × 1.5（尾部上限照常）
    ladder_15_30         两条宽 4% 的 0.20Δ IWM 流各拆成 0.15Δ / 0.30Δ 各半（同宽度、同 rf）
    tilt_<因素>          B3 之上的市场状态倾斜：IS（开仓日 ≤ 2025-09-24）三分位切点，IS 每单位风险收益最高的一档 × 1.25、最低的一档 × 0.85
                         因素（开仓日收盘可知）：vix5（VIX 5 日变化）、vix（水平）、ts（VIX/VIX3M）、vix9（VIX9D/VIX）、skew（CBOE SKEW）、
                         ret1（IWM 当日涨跌）、gap（隔夜跳空）、intra（日内涨跌）、range（振幅）、rel5（IWM − SPY 5 日强弱）、
                         corr20（IWM-SPY 20 日相关）、trend（IWM / 20 日均线）、rv（10 日已实现 / VIX）、mexp（月度到期周）、mend（月末 5 日）
    order_eff            当天新单按 IS 每单位风险收益从高到低抢额度
  B3 之后
    volscen(k)           按隐含波动缩放的尾部情景：情景跌幅 × VIX_t / 样本中位 VIX，上限 = 同档账本在缩放情景下的 U 最坏值，权重 × k ∈ {1.0, 1.1, 1.2}
    +qqq_fri1_w4 / +spy_fri1_w4 / +qqq_mon1_w4   排最后、rf 0.10（QQQ 情景 = 1.2 × SPY 跌幅，b4_streams 的冻结假设）
  B4 之后（opt/b5_*）
    +spy_mon1_w4 / +iwm_mon3_w4 / +spy_mon1_w4+iwm_fri3_w4 / +spy_mon2 / +iwm_fri3_w4 / +iwm_thu2_w4   排最后、rf 0.10
    fri2_exitMon         iwm_fri2 改周一收盘平仓
    mon_x(1.1/1.3/1.5)   周一流 × m；thu6_x(1.5/2/3)；fri_core_x(0.9/1.1)
    eq_min5 / eq_ema10 / eq_ddprop / eq_loss20   定仓权益 = 5 日最低 / 10 日 EMA / 权益 × (1 − 离前高回撤) / 20 日前权益更高时 × 0.75
    mon2_del / mon2_half / mon2_w4                删 iwm_mon2 / 减半 / 换 4% 宽
  B4/B4X 之后（opt/b7_research 第一轮）
    relax                目标张数不取整（连续松弛，0.01 张）
    order_rev            当天新单倒序抢额度
    legsel               IWM 0.20Δ 流按开仓日在 0.15 / 0.20 / 0.25Δ 里取"净权利金 / 最大亏损"最高的一档
输出 out/u2_i4_b.csv、logs/u2_i4_b.log。用法：python -B u2_i4_b.py [候选名前缀 ...]
"""
from __future__ import annotations

import math
import sys
from bisect import bisect_left
import numpy as np

import common as C
import u2_i2_bcommon as B
import u2_i2_lib as X

TIERS = ("B4G", "B4XG", "C80G", "B4")
FRI = ("iwm_fri1", "iwm_fri1_w4", "spy_fri1_w", "spy_fri5")
MON = ("iwm_mon1", "iwm_mon1_w4", "iwm_mon2")
LOG = None


def P(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    if LOG:
        LOG.write(s + "\n")
        LOG.flush()


def sdef(n):
    return X.lib().stream_def(n)


def base_stream(n):
    return n.split("~")[0]


# ---------------------------------------------------------------- 市场数据（开仓日收盘可知）
def _yf(t):
    d = C.yf_daily(t)
    return {r["date"]: r for r in d.iter_rows(named=True)}


_F = {}


def factors() -> dict:
    """{因素: {日期: 值}}。"""
    if _F:
        return _F
    iwm, spy, vx, v3, v9, sk = (_yf(t) for t in ("IWM", "SPY", "^VIX", "^VIX3M", "^VIX9D", "^SKEW"))
    days = sorted(iwm)
    ci = np.array([iwm[d]["close"] for d in days])
    cs = np.array([spy[d]["close"] if d in spy else np.nan for d in days])
    ri, rs = np.diff(np.log(ci), prepend=np.nan), np.diff(np.log(cs), prepend=np.nan)
    out = {k: {} for k in ("vix5", "vix", "ts", "vix9", "skew", "ret1", "gap", "intra", "range", "rel5", "corr20", "trend", "rv",
                           "mexp", "mend")}
    vdays = sorted(vx)
    vpos = {d: i for i, d in enumerate(vdays)}
    for i, d in enumerate(days):
        if i < 25:
            continue
        r = iwm[d]
        if d in vx:
            j = vpos[d]
            out["vix"][d] = vx[d]["close"]
            if j >= 5:
                out["vix5"][d] = vx[d]["close"] / vx[vdays[j - 5]]["close"] - 1
            if d in v3:
                out["ts"][d] = vx[d]["close"] / v3[d]["close"]
            if d in v9:
                out["vix9"][d] = v9[d]["close"] / vx[d]["close"]
            out["rv"][d] = float(np.std(ri[i - 9:i + 1], ddof=1) * math.sqrt(252) * 100 / vx[d]["close"])
        if d in sk:
            out["skew"][d] = sk[d]["close"]
        out["ret1"][d] = ci[i] / ci[i - 1] - 1
        out["gap"][d] = r["open"] / ci[i - 1] - 1
        out["intra"][d] = r["close"] / r["open"] - 1
        out["range"][d] = (r["high"] - r["low"]) / r["close"]
        out["rel5"][d] = (ci[i] / ci[i - 5] - 1) - (cs[i] / cs[i - 5] - 1)
        a, b = ri[i - 19:i + 1], rs[i - 19:i + 1]
        if np.all(np.isfinite(a)) and np.all(np.isfinite(b)):
            out["corr20"][d] = float(np.corrcoef(a, b)[0, 1])
        out["trend"][d] = ci[i] / ci[i - 19:i + 1].mean() - 1
        out["mexp"][d] = 1.0 if 15 <= d.day <= 21 else 0.0          # 月度到期周（第三个周五所在周的近似）
        nxt = days[i + 1:i + 6]
        out["mend"][d] = 1.0 if any(x.month != d.month for x in nxt[:5]) or not nxt else 0.0
    _F.update(out)
    return _F


# ---------------------------------------------------------------- 钩子
def unreal(tr, k) -> float:
    return float(tr.pnl[:k].sum())


def is_spy_multi(tr):
    d = sdef(base_stream(tr.info["stream"]))
    return d["sym"] == "SPY" and d["H"] >= 2


def mult_if(cond, scope, m):
    def f(tr, ctx):
        if scope(tr) and cond(ctx):
            return m
        return 1.0
    return f


def any_losing(pred=lambda tr: True):
    return lambda ctx: any(unreal(tr, k) < 0 for tr, _, k in ctx["open_pos"] if pred(tr))


def eq_dd(ctx):
    h = ctx["hist"]
    return 1 - h[-1] / max(h)


def tilt(fname, trades_is):
    """IS 三分位切点与方向；返回 size_mult。"""
    fv = factors()[fname]
    xs = [(fv[tr.t0], tr.pnl.sum() / tr.risk) for tr in trades_is if tr.t0 in fv]
    if len(xs) < 30:
        return None
    v = np.array([a for a, _ in xs])
    r = np.array([b for _, b in xs])
    if len(set(v.tolist())) <= 2:                                    # 0/1 因素：两档
        cuts = [0.5]
        groups = [r[v < 0.5].mean(), r[v >= 0.5].mean()]
    else:
        cuts = list(np.quantile(v, [1 / 3, 2 / 3]))
        groups = [r[v <= cuts[0]].mean(), r[(v > cuts[0]) & (v <= cuts[1])].mean(), r[v > cuts[1]].mean()]
    hi, lo = int(np.argmax(groups)), int(np.argmin(groups))

    def f(tr, ctx):
        x = fv.get(tr.t0)
        if x is None:
            return 1.0
        g = bisect_left(cuts, x) if len(cuts) == 2 else int(x >= 0.5)
        return 1.25 if g == hi else (0.85 if g == lo else 1.0)
    return f


def vol_factor():
    vx = {d: r["close"] for d, r in _yf("^VIX").items()}
    med = float(np.median([vx[t] for t in X.lib().CAL if t in vx]))
    return lambda t: vx.get(t, med) / med


def worst_book_fn(done, sym, scen_fn, eq, cap):
    T = X.tail()
    sp = X.spot()
    cal = X.lib().CAL
    v = eq["equity"].to_numpy() * cap
    prev = dict(zip(cal, np.concatenate([[cap], v[:-1]])))
    by, live = {}, []
    for tr, u in done:
        by.setdefault(tr.t0, []).append((tr, u))
    n = len(scen_fn(cal[0]))
    out = {0: [0.0] * n, 4: [0.0] * n}
    for t in cal:
        live = [(tr, u) for tr, u in live if tr.dates[-1] > t]
        if t not in by:
            continue
        live += by[t]
        if t.weekday() not in out:
            continue
        for j, (di, ds) in enumerate(scen_fn(t)):
            x = {"IWM": sp["IWM"][t] * (1 - di), "SPY": sp["SPY"][t] * (1 - ds), "RUTW": sp["RUTW"][t] * (1 - di),
                 "QQQ": sp["QQQ"].get(t, sp["SPY"][t]) * (1 - X.QQQ_BETA * ds)}
            val = sum(u * T.unit_payoff([(l.strike, l.qty) for l in tr.legs], x[sym[tr.info["stream"]]]) for tr, u in live)
            out[t.weekday()][j] = min(out[t.weekday()][j], val / prev[t])
    return {wd: tuple(float(math.floor(-x * 1e4) / 1e4 + 1e-4) for x in v) for wd, v in out.items()}


# ---------------------------------------------------------------- 候选
def reg_variant(n, **kw):
    d = dict(sdef(n))
    d.update(kw)
    tag = "~" + "_".join(f"{k}{v}" for k, v in kw.items())
    X.register(n + tag, d["sym"], d["wd"], d["H"], d["delta"], d["width"], d["tp"])
    return n + tag


def candidates(tier):
    """yield (名, weights, scen, caps, run_kwargs)。"""
    w0, scen, caps = X.tier(tier)
    yield "drop_thu6", {n: v for n, v in w0.items() if n != "spy_thu6"}, scen, caps, {}
    fri_sum = sum(w0.get(n, 0) for n in FRI)
    for lab, share in (("full", 1.0), ("half", 0.5)):
        if "spy_thu6" in w0 and fri_sum > 0:
            m = 1 + share * w0["spy_thu6"] / fri_sum
            w = {n: (v * m if n in FRI else v) for n, v in w0.items() if n != "spy_thu6"}
            if share < 1:
                w["spy_thu6"] = w0["spy_thu6"] * (1 - share)
            yield f"thu6_to_fri_{lab}", w, scen, caps, {}
    if any(n in w0 for n in ("iwm_fri1", "iwm_mon1")):
        w = dict(w0)
        for a, b in (("iwm_fri1", "iwm_fri1_w4"), ("iwm_mon1", "iwm_mon1_w4")):
            if a in w:
                w[b] = w.get(b, 0) + w.pop(a)
        yield "wing_8to4", w, scen, caps, {}
    mon2 = lambda tr: base_stream(tr.info["stream"]) == "iwm_mon2"  # noqa: E731
    iwm = lambda tr: sdef(base_stream(tr.info["stream"]))["sym"] == "IWM"  # noqa: E731
    yield "gate_half", w0, scen, caps, dict(size_mult=mult_if(any_losing(is_spy_multi), mon2, 0.5))
    yield "unc_half", w0, scen, caps, dict(size_mult=mult_if(lambda c: True, mon2, 0.5))
    yield "gate_iwm_all", w0, scen, caps, dict(size_mult=mult_if(any_losing(is_spy_multi), iwm, 0.5))
    yield "loss_any_half_all", w0, scen, caps, dict(size_mult=mult_if(any_losing(), lambda tr: True, 0.5))
    yield "equity_dd5_half", w0, scen, caps, dict(size_mult=mult_if(lambda c: eq_dd(c) > 0.05, lambda tr: True, 0.5))
    for k in (1.0, 1.1, 1.2):
        yield f"util70(k={k})", {n: v * k for n, v in w0.items()}, scen, caps, dict(max_util=0.7)
    yield "loss_boost15", w0, scen, caps, dict(size_mult=mult_if(any_losing(), lambda tr: True, 1.5))
    w = {}
    for n, v in w0.items():
        d = sdef(n)
        if d["sym"] == "IWM" and abs(d["width"] - 0.04) < 1e-9 and abs(d["delta"] - 0.20) < 1e-9:
            w[reg_variant(n, delta=0.15)] = v / 2
            w[reg_variant(n, delta=0.30)] = v / 2
        else:
            w[n] = v
    yield "ladder_15_30", w, scen, caps, {}
    # 因素倾斜：IS 交易 = 该档位 slip 0.5 的全部候选成交（不经账户）
    trs, _ = X.build(w0, 0.5)
    tis = [tr for tr in trs if tr.t0 <= C.CUT]
    for f in ("vix5", "vix", "ts", "vix9", "skew", "ret1", "gap", "intra", "range", "rel5", "corr20", "trend", "rv", "mexp", "mend"):
        sm = tilt(f, tis)
        if sm is not None:
            yield f"tilt_{f}", w0, scen, caps, dict(size_mult=sm)
    eff = {}
    for tr in tis:
        eff.setdefault(base_stream(tr.info["stream"]), []).append(tr.pnl.sum() / tr.risk)
    eff = {n: float(np.mean(v)) for n, v in eff.items()}
    yield "order_eff", w0, scen, caps, dict(order=lambda todays, ctx: sorted(todays, key=lambda tr: -eff.get(base_stream(tr.info["stream"]), 0)))
    # B3 之后
    if caps is not None:
        vf = vol_factor()
        sfn = lambda t: [(di * vf(t), ds * vf(t)) for di, ds in scen]  # noqa: E731
        ws = []
        for slip, cap in X.CONDS:
            eq, done, sym = X.run(w0, scen, caps, slip, cap)
            ws.append(worst_book_fn(done, sym, sfn, eq, cap))
        vcaps = {wd: tuple(max(x[wd][j] for x in ws) for j in range(len(scen))) for wd in (0, 4)}
        for k in (1.0, 1.1, 1.2):
            yield f"volscen(k={k})", {n: v * k for n, v in w0.items()}, sfn, vcaps, {}
    for ext in ("qqq_fri1_w4", "spy_fri1_w4", "qqq_mon1_w4"):
        yield f"+{ext}", {**w0, ext: 0.10}, scen, caps, {}
    # B4 之后
    for ext in ("spy_mon1_w4", "iwm_mon3_w4", "spy_mon2_b5", "iwm_fri3_w4", "iwm_thu2_w4"):
        yield f"+{ext}", {**w0, ext: 0.10}, scen, caps, {}
    yield "+spy_mon1_w4+iwm_fri3_w4", {**w0, "spy_mon1_w4": 0.10, "iwm_fri3_w4": 0.10}, scen, caps, {}
    if "iwm_fri2" in w0:
        w = {(n if n != "iwm_fri2" else "iwm_fri2_exitMon"): v for n, v in w0.items()}
        yield "fri2_exitMon", w, scen, caps, {}
    for m in (1.1, 1.3, 1.5):
        yield f"mon_x{m}", {n: (v * m if n in MON else v) for n, v in w0.items()}, scen, caps, {}
    if "spy_thu6" in w0:
        for m in (1.5, 2.0, 3.0):
            yield f"thu6_x{m}", {n: (v * m if n == "spy_thu6" else v) for n, v in w0.items()}, scen, caps, {}
    for m in (0.9, 1.1):
        yield f"fri_core_x{m}", {n: (v * m if n in FRI else v) for n, v in w0.items()}, scen, caps, {}
    yield "eq_min5", w0, scen, caps, dict(eq_basis=lambda c: min(c["hist"][-5:]))

    def ema10(c):
        a, e = 2 / 11, c["hist"][0]
        for x in c["hist"][1:]:
            e = a * x + (1 - a) * e
        return e
    yield "eq_ema10", w0, scen, caps, dict(eq_basis=ema10)
    yield "eq_ddprop", w0, scen, caps, dict(eq_basis=lambda c: c["eq"] * (1 - eq_dd(c)))
    yield "eq_loss20", w0, scen, caps, dict(eq_basis=lambda c: c["eq"] * (0.75 if len(c["hist"]) > 20 and c["hist"][-21] > c["eq"] else 1.0))
    if "iwm_mon2" in w0:
        yield "mon2_del", {n: v for n, v in w0.items() if n != "iwm_mon2"}, scen, caps, {}
        yield "mon2_half", {n: (v * 0.5 if n == "iwm_mon2" else v) for n, v in w0.items()}, scen, caps, {}
        yield "mon2_w4", {(n if n != "iwm_mon2" else reg_variant("iwm_mon2", width=0.04)): v for n, v in w0.items()}, scen, caps, {}
    # B4/B4X 之后（b7 第一轮）
    yield "relax", w0, scen, caps, dict(frac=0.01)
    yield "order_rev", w0, scen, caps, dict(order=lambda todays, ctx: list(reversed(todays)))
    w, groups = {}, {}
    for n, v in w0.items():
        d = sdef(n)
        if d["sym"] == "IWM" and abs(d["delta"] - 0.20) < 1e-9:
            names = [reg_variant(n, delta=dl) if dl != 0.20 else n for dl in (0.15, 0.20, 0.25)]
            for x in names:
                w[x] = v
                groups[x] = n
        else:
            w[n] = v
    yield "legsel", w, scen, caps, dict(_legsel=groups)


def legsel_filter(trs):
    """每个 (原流, 开仓日) 只留净权利金 / 最大亏损最高的一档（RUTW 补位单按同样规则在自己的组里选）。"""
    best = {}
    for tr in trs:
        st = tr.info["stream"]
        g = (st.split("~")[0], "~rutw" in st, tr.t0)
        sc = -tr.cost0 / tr.risk
        if g not in best or sc > best[g][0]:
            best[g] = (sc, id(tr))
    keep = {v[1] for v in best.values()}
    return lambda tr: id(tr) in keep


def run_cand(w, scen, caps, slip, cap, kw):
    kw = dict(kw)
    if kw.pop("_legsel", None) is not None:
        trs, sym = X.build(w, slip)
        f = legsel_filter(trs)
        trs = [t for t in trs if f(t)]
        return X.port(trs, sym, scen, caps, cap, **kw)[0]
    return X.run(w, scen, caps, slip, cap, **kw)[0]


def main(prefixes):
    csv = []
    for tier in TIERS:
        base_rows, _ = B.base(tier)
        P(f"===== {tier}：{X.fmt(X.summ(base_rows))}")
        for name, w, scen, caps, kw in candidates(tier):
            if prefixes and not any(name.startswith(p) for p in prefixes):
                continue
            try:
                rows = X.run6(lambda s, c: run_cand(w, scen, caps, s, c, kw))
            except Exception as e:                                       # 缺缓存的外部流等：照报，不中断
                P(f"{tier} {name}: 失败 {type(e).__name__}: {e}")
                continue
            B.report(f"{tier} {name}", rows, {tier: tier}, LOG, csv)
    B.write_csv(csv, C.OUT / ("u2_i4_b.csv" if not prefixes else f"u2_i4_b_{'_'.join(prefixes)}.csv"))


if __name__ == "__main__":
    LOG = open(C.HERE / "logs" / "u2_i4_b.log", "a", encoding="utf-8")
    main(sys.argv[1:])
