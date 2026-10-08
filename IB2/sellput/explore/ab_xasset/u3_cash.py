"""U3 闲置现金利息：现行默认档 C80G / B4G / B4XG 的账户现金按 IBKR 规则计息，按 README 的晋级规则验收。

为什么单独测：U 的定义是"不算利息"。卖 put 价差占用的是保证金，现金仍在账户里；IBKR 对正的现金余额付息，
保证金要求不扣减计息余额（卖出期权收到的权利金也是现金）。利息不用历史选参，也不加任何一笔新的开仓；
K1 里利息会进权益、按比例放大之后的张数，K1s 里不放大。试错表里没有这一行：U 之前各轮只在多收益源的 C0 表二里"双方计息"报过一次，没有对默认档验收。

预先登记（看结果前写死）
  K1  IBKR 现金利息（主候选）：
        年利率 = max(^IRX − 0.5%, 0)（^IRX = 13 周 T-bill，代替 IBKR 的基准利率，取上一收盘日已有的最新值）；
        计息余额 = max(权益 − $10,000, 0) × min(1, 权益 / $100,000)（IBKR：前 $10k 不计息，净值不足 $100k 按比例打折）；
        按实际天数 / 360（USD 惯例），每个交易日把上一收盘到今天的利息记进当日损益；计息基数用权益而不是现金余额（现金 ≥ 权益，偏保守）。
  K2  参照（不验收）：全部权益按 ^IRX、实际天数 / 365 计息（闲置现金买短期国债的上限，不扣 IBKR 的 $10k 与 $100k 折扣）。
  K3  压力（不验收）：K1 但 ^IRX 整体下调 2pp（降息到 2% 左右时还剩多少）。
  其余与 U 完全相同：开仓、定仓（上一日权益）、尾部预算、到期买回、整数张、6 个条件。
验收（README 晋级规则，三条都过才算）
  1. 6 个条件（slip {0.5, 1.0} × $25k / $100k / $1M）对同档 U 基线全部双优（年化更高且回撤不深）；
  2. 周五 / 周一开仓日账本在该档情景（strategy.tail_scen）下的 6 条件最坏值，任一情景不比基线深 0.1pp 以上；
  3. 邻域（robust.draws 40 次，$25k slip 0.5，同一组随机数）Calmar 中位高于基线。
看过 K1 结果之后补的两项（K1 的回撤与账本在 6 个条件里有 ±0.5pp 的来回，怀疑是整数张取整的路径噪声，不是利息本身）：
  安慰剂  U 基线本金 × 1.01（$25,250 / $101k / $1.01M），对基线报同样的三关：本金差 1% 不改变策略，它的回撤 / 账本差就是取整噪声的量级。
  K1s     U 原样交易（张数与基线逐笔相同）+ 券商按 K1 规则付的利息，利息不拿来加仓（计息余额 = 基线权益 + 已累计利息）。
          这一项的三关是由构造决定的：持仓不变、权益多一条单调不减的利息，回撤不会更深、账本占权益的比例不会更大。
          它是 K1 的下界，补进来是为了把"利息本身"与"利息放大之后的取整路径"分开，不是改验收规则。
输出 out/u3_cash.csv、logs/u3_cash.log。用法（在 ab_xasset 下）：python -B u3_cash.py
"""
from __future__ import annotations

import bisect

import numpy as np
import polars as pl

import common as C
import transfer as TR
import unified as U
import tail  # noqa: E402  （opt/，common 已加进 sys.path）

TIERS = ("C80G", "B4G", "B4XG")
CONDS = U.CONDS
LOG = C.HERE / "logs" / "u3_cash.log"


def _irx():
    d = C.yf_daily("^IRX").select("date", "close").drop_nulls().sort("date")
    return d["date"].to_list(), (d["close"] / 100).to_list()


_D, _R = _irx()


def irx(t) -> float:
    """t 当天或之前最新的 ^IRX 年化收益率（小数）。"""
    i = bisect.bisect_right(_D, t) - 1
    return _R[max(i, 0)]


def ibkr(shift=0.0):
    def f(t_prev, t, eq):
        rate = max(irx(t_prev) + shift - 0.005, 0.0)
        bal = max(eq - 10_000, 0.0) * min(1.0, eq / 100_000)
        return bal * rate * (t - t_prev).days / 360
    return f


def tbill(t_prev, t, eq):
    return eq * irx(t_prev) * (t - t_prev).days / 365


CANDS = {"K1": ibkr(), "K2": tbill, "K3": ibkr(-0.02)}


def metrics(eq) -> dict:
    return {k: float(v) for k, v in TR._lib().metrics(eq).items()}


def tier(name: str):
    S = TR._lib().S
    return dict(S.TIERS[name]), S.tail_scen(name), S.TAIL_CAP.get(name)


def at(rows, slip=0.5, cap=25_000) -> dict:
    return next(r for r in rows if r["slip"] == slip and r["capital"] == cap)


def summ(rows, base) -> dict:
    """6 个条件对基线：双优个数（年化更高且回撤不深）、年化 / 回撤差的中位。"""
    return dict(dual=sum(a["cagr"] > b["cagr"] and a["dd"] >= b["dd"] - 1e-12 for a, b in zip(rows, base)),
                d_cagr=float(np.median([a["cagr"] - b["cagr"] for a, b in zip(rows, base)])),
                d_dd=float(np.median([a["dd"] - b["dd"] for a, b in zip(rows, base)])))


def P(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(s + "\n")


def path(w, sc, cp, slip, cap, capmul=1.0, pot=None, **kw):
    """一条 U 权益曲线（已除本金）、成交、标的映射、每个交易日的定仓分母（上一收盘权益）。
    pot = 利息函数时按 K1s 记账：交易与基线逐笔相同，利息单独累计、加在权益上（计息余额 = 基线权益 + 已累计利息）。"""
    c0 = cap * capmul
    eq, done, sym = U.run(w, sc, cp, slip, c0, **kw)
    cal = eq["date"].to_list()
    v = eq["equity"].to_numpy() * c0
    if pot is not None:
        acc = np.zeros(len(v))
        for i in range(1, len(v)):
            acc[i] = acc[i - 1] + pot(cal[i - 1], cal[i], v[i - 1] + acc[i - 1])
        v = v + acc
    prev = dict(zip(cal, np.concatenate([[c0], v[:-1]])))
    return pl.DataFrame({"date": cal, "equity": v / c0}), done, sym, prev


def rows6(w, sc, cp, **kw):
    return [dict(slip=s, capital=c, **metrics(path(w, sc, cp, s, c, **kw)[0])) for s, c in CONDS]


def ledger(w, sc, cp, **kw):
    """周一 / 周五开仓日新单下完后，账本在该档情景下的到期内在价值 / 上一收盘权益，6 条件最坏（正数 = 亏损占权益比例）；
    分母用 path() 的权益，好让 K1s 与安慰剂也能算。"""
    out = {0: [0.0] * len(sc), 4: [0.0] * len(sc)}
    sp = U.spot()
    unit = tail.unit_payoff
    cal = TR._lib().CAL
    for slip, cap in CONDS:
        _, done, sym, prev = path(w, sc, cp, slip, cap, **kw)
        by = {}
        for tr, u in done:
            by.setdefault(tr.t0, []).append((tr, u))
        for wd in (0, 4):
            live = []
            for t_ in cal:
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


def nb(w, sc, cp, **kw):
    """邻域：robust.draws 40 次（权重 ±10%、上限 ±5%，同一组随机数），$25k slip 0.5，Calmar 中位与 10% 分位。"""
    import robust
    cal = [metrics(path(w2, sc, robust.scale_caps(cp, k), 0.5, 25_000, **kw)[0])["calmar"]
           for w2, k in robust.draws(w, 40)[1:]]
    return dict(nb_cal=float(np.median(cal)), nb_cal_p10=float(np.quantile(cal, 0.1)))


VARIANTS = {  # 名称 → (path 关键字, 是否跑三关)
    "K1": (dict(cash=CANDS["K1"]), True),
    "K2": (dict(cash=CANDS["K2"]), False),
    "K3": (dict(cash=CANDS["K3"]), False),
    "安慰剂": (dict(capmul=1.01), True),
    "K1s": (dict(pot=CANDS["K1"]), True),
}


def main():
    LOG.write_text("", encoding="utf-8")
    out = []
    for T in TIERS:
        w, sc, cp = tier(T)
        base = rows6(w, sc, cp)
        nb0 = nb(w, sc, cp)
        lw0 = ledger(w, sc, cp)
        mb = at(base)
        P(f"[{T} U 基线] {mb['cagr']:.1%} / {mb['dd']:.1%} Cal {mb['calmar']:.2f} Sharpe {mb['sharpe']:.2f} | "
          f"P0 {mb['P0']:.0%} DEV {mb['DEV']:.0%} REP {mb['REP']:.0%} | 邻域 Cal 中位 {nb0['nb_cal']:.2f}")
        for k, (kw, gate) in VARIANTS.items():
            rows = rows6(w, sc, cp, **kw)
            o = summ(rows, base)
            m = at(rows)
            line = dict(tier=T, cand=k, cagr=m["cagr"], dd=m["dd"], calmar=m["calmar"], sharpe=m["sharpe"],
                        P0=m["P0"], DEV=m["DEV"], REP=m["REP"], REP_dd=m["REP_dd"], worst_m=m["worst_m"],
                        dual=o["dual"], d_cagr=o["d_cagr"], d_dd=o["d_dd"],
                        d_dd_min=min(a["dd"] - b["dd"] for a, b in zip(rows, base)),
                        **{f"cagr_{s}_{c}": r["cagr"] for (s, c), r in zip(CONDS, rows)},
                        **{f"dd_{s}_{c}": r["dd"] for (s, c), r in zip(CONDS, rows)})
            P(f"  {k} {m['cagr']:.1%} / {m['dd']:.1%} Cal {m['calmar']:.2f} Sharpe {m['sharpe']:.2f} | "
              f"P0 {m['P0']:.0%} DEV {m['DEV']:.0%} REP {m['REP']:.0%} | 双优 {o['dual']}/6 "
              f"ΔCAGR 中位 {o['d_cagr'] * 100:+.1f}pp ΔDD 中位 {o['d_dd'] * 100:+.2f}pp 最深 {line['d_dd_min'] * 100:+.2f}pp")
            P("     " + " ".join(f"{s}/{c // 1000}k {r['cagr']:.1%}/{r['dd']:.1%} (基线 {b['cagr']:.1%}/{b['dd']:.1%})"
                                 for (s, c), r, b in zip(CONDS, rows, base)))
            if gate:
                n1 = nb(w, sc, cp, **kw)
                lw = ledger(w, sc, cp, **kw)
                deeper = max(max(np.array(lw[wd]) - np.array(lw0[wd])) for wd in (0, 4))
                ok = o["dual"] == 6 and deeper <= 0.001 and n1["nb_cal"] > nb0["nb_cal"]
                line.update(nb_cal=n1["nb_cal"], nb_cal_base=nb0["nb_cal"], ledger_deeper_max=deeper, promote=ok)
                for wd, lab in ((4, "周五"), (0, "周一")):
                    P(f"     账本{lab} 最坏（同跌 2/3/4.7/6/8/12%）：" +
                      " ".join(f"{lw[wd][j]:.1%}(基线 {lw0[wd][j]:.1%})" for j in (0, 1, 2, 3, 4, 6)))
                P(f"     邻域 Cal 中位 {n1['nb_cal']:.2f}（基线 {nb0['nb_cal']:.2f}），10% 分位 {n1['nb_cal_p10']:.2f}"
                  f"（基线 {nb0['nb_cal_p10']:.2f}）；账本最多深 {deeper * 100:+.2f}pp → {'过三关' if ok else '不过'}")
            out.append(line)
    pl.DataFrame(out).write_csv(C.OUT / "u3_cash.csv")


if __name__ == "__main__":
    main()
