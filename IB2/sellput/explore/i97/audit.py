"""#97 记录 4 的只读诊断（P1、P4–P8）：IWMW 的利润按持有时段拆段、周五开仓时刻、iwm_mon1 拿全份预算、
限价没成交、容量、统计区间。全部用框架回测的成交与真实报价（minute_path / 分钟快照 / 原始 1 分钟报价），不改策略。
在 IB2/ 下运行：python -B sellput/explore/i97/audit.py [P1 P4 P5 P6 P7 P8]，输出写到 logs/audit_<项>.log。"""
import math
import sys
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))

from paths import THETA_EXTRA  # noqa: E402
from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.engine.market import MarketView  # noqa: E402
from scripts.evaluate.metrics import summary  # noqa: E402
from scripts.evaluate.stress import parse_legs  # noqa: E402
from scripts.plugin import registry  # noqa: E402
from scripts.plugin.weekday import LISTED, WeekdaySpreads  # noqa: E402
from strategy.iwmw import VARIANTS  # noqa: E402

LOGS = Path(__file__).parent / "logs"
START = LISTED[1] - timedelta(days=4)                 # 2024-04-19：第一个能开 iwm_fri2 的周五
FRI, MON = "iwm_fri2_d25_w2", "iwm_mon1_d25_w2"
OPEN_AT, AM, PM = time(13, 30), time(9, 35), time(15, 59)


def seg(d: date) -> str:
    return "IS" if d <= spec.IS_END else "OOS"


def unit(pnl, risk) -> float:
    return float(pnl.sum() / risk.sum()) if len(pnl) else float("nan")


class Ctx:
    def __init__(self):
        self.st = registry.get("IWMW")
        self.m = load_market([self.st])
        self.cal = self.m.days()
        self.res = {}

    def run(self, cap=spec.CAPITAL, window=(START, spec.DATA_END), st=None):
        st = st or self.st
        k = (st.name, cap, window)
        if k not in self.res:
            self.res[k] = backtest(st, self.m, cap, window)
        return self.res[k]

    def trades(self, cap=spec.CAPITAL):
        r = self.run(cap)
        return (r.trades.group_by("id", maintain_order=True)
                .agg(pl.col("tag").first(), pl.col("opened").first(), pl.col("closed").max(), pl.col("qty").first(),
                     pl.col("open_net").first(), pl.col("risk").first(), pl.col("pnl").sum(), pl.col("exit").last(),
                     pl.col("expiration").first(), pl.col("legs").first())
                .with_columns((pl.col("risk") * pl.col("qty")).alias("R")))

    def mid(self, legs, day: date, at: time) -> float:
        """价差中间价（短腿 − 长腿，每股，正数 = 卖方的负债）：各腿取截至 at 的最后一笔有效报价（最多回看 15 分钟）。"""
        cons = [x.contract for x in legs]
        lo = (datetime.combine(day, at) - timedelta(minutes=15)).time()
        ts, b, a = self.m.minute_path(cons, day, lo, at)
        v = 0.0
        for i, x in enumerate(legs):
            ok = np.isfinite(b[i]) & np.isfinite(a[i]) & (a[i] > 0) & (a[i] >= b[i]) if len(ts) else np.array([], bool)
            if not ok.any():
                return float("nan")
            j = np.flatnonzero(ok)[-1]
            v += -x.ratio * (b[i, j] + a[i, j]) / 2
        return v


# ---- P1：利润按持有时段拆段 ----
def p1(c: Ctx, out):
    t = c.trades()
    rows = []
    for r in t.iter_rows(named=True):
        legs = parse_legs(r["legs"])
        d0, E = r["opened"].date(), r["expiration"]
        days = [d for d in c.cal if d0 <= d <= E]
        q = r["qty"] * 100
        pts = [("open", d0, r["opened"].time())] + [("pm", d0, PM)]
        for d in days[1:]:
            pts += [("am", d, AM), ("pm", d, PM)]
        v = [c.mid(legs, d, at) for _, d, at in pts]
        S = c.m.close("IWM", E)
        ks, kl = legs[0].contract.strike, legs[1].contract.strike
        intrinsic = max(ks - S, 0) - max(kl - S, 0)
        v[-1] = intrinsic                                # 到期日：盘中段算到收盘结算的内在价值
        credit = -r["open_net"]
        row = dict(id=r["id"], tag=r["tag"], d0=d0, seg=seg(d0), R=r["R"], pnl=r["pnl"], q=r["qty"],
                   entry=(credit - v[0]) * q)              # 成交价相对开仓那一分钟中间价多收（+）/ 少收（−）
        names = ["D0 开仓→收盘"]
        for j in range(1, len(days)):
            last = j == len(days) - 1
            names += [f"D{j} 跳空", f"D{j} 盘中" + ("→结算" if last else "")]
        for n, a, b in zip(names, v[:-1], v[1:]):
            row[n] = -(b - a) * q if np.isfinite(a) and np.isfinite(b) else float("nan")
        model = (credit - intrinsic) * q
        row["出场与费用"] = r["pnl"] - model             # 买回短腿、停损与佣金相对"持有到结算"的差
        row["跳空日"] = (days[1] - d0).days if len(days) > 1 else 0
        rows.append(row)
    df = pl.DataFrame(rows)
    out(f"P1 逐笔拆段（{df.height} 笔；中间价口径，单位 $；单位风险收益 = Σ / Σ(每组最大亏损 × 张数)）")
    for tag in (FRI, MON):
        for s in ("IS", "OOS"):
            x = df.filter((pl.col("tag") == tag) & (pl.col("seg") == s))
            if not x.height:
                continue
            cols = [k for k in x.columns if k.startswith("D") or k in ("entry", "出场与费用")]
            R = x["R"].sum()
            out(f"\n{tag} {s}：{x.height} 笔，盈亏 ${x['pnl'].sum():,.0f}，单位风险收益 {x['pnl'].sum() / R:.2%}")
            for k in cols:
                col = x[k].drop_nans().drop_nulls()
                if col.len():
                    out(f"  {k:12s} ${col.sum():>10,.0f}  {col.sum() / R:>7.2%}  中位/单 {col.median():>8,.0f}  "
                        f"正的比例 {(col > 0).mean():.0%}  缺 {x.height - col.len()}")
    # 长周末（跳空 > 3 天）与平常对比（只有 fri2：周五 → 周二遇周一休市时整周跳过，这里应为 0 笔）
    out("\n按季度的单位风险收益（全部流）：")
    qt = (df.with_columns(pl.col("d0").dt.year().cast(pl.String) + "Q" + pl.col("d0").dt.quarter().cast(pl.String))
          .group_by("d0").agg().sort("d0"))
    del qt
    g = (df.with_columns((pl.col("d0").dt.year().cast(pl.String) + "Q" + pl.col("d0").dt.quarter().cast(pl.String)).alias("q"))
         .group_by("q", "tag").agg(pl.len().alias("n"), pl.col("pnl").sum(), pl.col("R").sum())
         .with_columns((pl.col("pnl") / pl.col("R")).round(4).alias("u")).sort("q", "tag"))
    for r in g.iter_rows(named=True):
        out(f"  {r['q']} {r['tag']:16s} n={r['n']:3d}  ${r['pnl']:>10,.0f}  {r['u']:>7.2%}")
    df.write_parquet(LOGS / "p1_segments.parquet")
    return df


# ---- P4：周五开仓时刻 13:30 对 15:50 ----
def p4(c: Ctx, out):
    t = c.trades().filter(pl.col("tag") == FRI)
    rows = []
    for r in t.iter_rows(named=True):
        legs = parse_legs(r["legs"])
        d0, E = r["opened"].date(), r["expiration"]
        prev = c.cal[c.cal.index(d0) - 1]
        g = {}
        for at in (OPEN_AT, time(15, 50)):
            v = MarketView(c.m, datetime.combine(d0, at))
            gr = c.st._greeks(v, "IWM", E, at, prev)
            if gr is None or isinstance(gr, str):
                break
            K, b, a, dl, F = gr
            ix = [np.flatnonzero(K == x.contract.strike) for x in legs]
            if any(len(i) == 0 for i in ix):
                break
            ix = [i[-1] for i in ix]
            V = sum(-x.ratio * (b[i] + a[i]) / 2 for x, i in zip(legs, ix))
            D = sum(-x.ratio * dl[i] for x, i in zip(legs, ix))          # 价差（卖方负债）对远期的 Δ
            # 同一时刻按同样的规则重新选腿：Δ0.25、宽 2% 的权利金厚度（对手价 / 宽度）
            pick = c.st._pick(v, "IWM", E, 0.25, 0.02, at, prev)
            cw = -pick[1] / abs(pick[0][0].contract.strike - pick[0][1].contract.strike) if pick and not isinstance(pick, str) else float("nan")
            g[at] = (V, D, F, cw)
        if len(g) < 2:
            continue
        (V0, D0, F0, cw0), (V1, _, F1, cw1) = g[OPEN_AT], g[time(15, 50)]
        width = abs(legs[0].contract.strike - legs[1].contract.strike)
        ml = width - (-r["open_net"])
        rows.append(dict(d0=d0, seg=seg(d0), hold=-(V1 - V0) / ml, resid=-(V1 - V0 - D0 * (F1 - F0)) / ml,
                         dF=(F1 / F0 - 1), cw0=cw0, cw1=cw1))
    df = pl.DataFrame(rows)
    out("P4 iwm_fri2：同一价差 13:30 → 15:50（中间价），÷ 每股最大亏损；残差 = 扣掉 Δ × 远期变动后的卖方损益")
    out("    残差 > 0：下午这段卖方在吃时间价值（早开多吃）；残差 < 0：溢价在下午变厚（晚开更好）")
    for s in ("IS", "OOS"):
        x = df.filter(pl.col("seg") == s)
        for k in ("hold", "resid"):
            a = x[k].to_numpy()
            out(f"  {s} {k:5s} n={len(a)}  均值 {a.mean():+.3%}  中位 {np.median(a):+.3%}  t = {a.mean() / a.std(ddof=1) * math.sqrt(len(a)):+.2f}"
                f"  正的比例 {(a > 0).mean():.0%}")
        out(f"  {s} 重新选腿的权利金厚度（对手价 / 宽度）中位：13:30 {x['cw0'].median():.3f}，15:50 {x['cw1'].median():.3f}")
    df.write_parquet(LOGS / "p4_entry_time.parquet")
    return df


# ---- P5：iwm_mon1 在周末没有 iwm_fri2 时 ----
def p5(c: Ctx, out):
    r = c.run()
    t = c.trades()
    eq = dict(zip(r.equity["date"].to_list(), [spec.CAPITAL] + r.equity["equity"].to_list()[:-1]))
    fri = t.filter(pl.col("tag") == FRI)
    rows = []
    for x in t.filter(pl.col("tag") == MON).iter_rows(named=True):
        d0 = x["opened"].date()
        alone = fri.filter((pl.col("opened") < x["opened"]) & (pl.col("closed") > x["opened"])).height == 0
        rows.append(dict(d0=d0, seg=seg(d0), alone=alone, pnl=x["pnl"], R=x["R"], share=x["R"] / eq[d0],
                         ret=x["pnl"] / eq[d0]))
    df = pl.DataFrame(rows)
    out("P5 iwm_mon1：周末有没有 iwm_fri2 在场（alone = 没有，拿到整份周一预算）")
    for s in ("IS", "OOS", None):
        for al in (False, True):
            x = df.filter((pl.col("alone") == al) & ((pl.col("seg") == s) if s else pl.lit(True)))
            if not x.height:
                continue
            out(f"  {s or '合计':4s} alone={al!s:5s} n={x.height:3d}  单位风险收益 {unit(x['pnl'], x['R']):+.2%}"
                f"  中位每单风险占权益 {x['share'].median():.1%}  胜率 {(x['pnl'] > 0).mean():.0%}"
                f"  最差一笔占权益 {x['ret'].min():+.2%}  合计 ${x['pnl'].sum():,.0f}")
    out("  alone 的各笔：")
    for x in df.filter(pl.col("alone")).sort("d0").iter_rows(named=True):
        out(f"    {x['d0']} {x['seg']:3s} 风险占权益 {x['share']:.1%}  盈亏占权益 {x['ret']:+.2%}")
    return df


# ---- P6：限价没成交 ----
def p6(c: Ctx, out):
    r = c.run()
    ev = r.events.filter(pl.col("tag").is_in([FRI, MON]))
    out("P6 事件（限价没成交、没报价等）：")
    for e in ev.sort("at").iter_rows(named=True):
        out(f"  {e['at']} {e['kind']:15s} {e['tag']} {e['detail']}")
    tier = VARIANTS["IWMW"]
    chase = type("IWMWC", (WeekdaySpreads,), {"VARIANTS": {"IWMW+chase": replace(tier, entry=(0.5, True))}})()
    rc = c.run(st=chase)
    days = {e.date() for e in ev.filter(pl.col("kind") == "limit_unfilled")["at"].to_list()}
    tc = rc.trades.filter(pl.col("opened").dt.date().is_in(list(days)))
    out(f"  反事实：没成交就在 14:00 按对手价补单（Tier.entry = (0.5, True)），这些天补到的单：")
    for x in tc.iter_rows(named=True):
        out(f"    {x['opened']} {x['tag']} {x['qty']} 张  盈亏 ${x['pnl']:,.0f}  单位风险 {x['pnl'] / (x['risk'] * x['qty']):+.2%}  {x['exit']}")
    s0, s1 = summary(r), summary(rc)
    out(f"  挂牌起 $25k：IWMW {s0['cagr']:.1%} / {s0['maxdd']:.1%}；补单 {s1['cagr']:.1%} / {s1['maxdd']:.1%}（只报不判）")


# ---- P7：容量 ----
def p7(c: Ctx, out):
    out("P7 每笔张数 ÷ 开仓那一分钟的盘口量（卖短腿看 bid_size、买长腿看 ask_size，取两腿较小的那个）")
    for cap in (spec.CAPITAL, spec.CAPITAL_BIG):
        t = c.trades(cap)
        rows = []
        for r in t.iter_rows(named=True):
            legs = parse_legs(r["legs"])
            at = r["opened"]
            f = THETA_EXTRA / "IWM"
            fs = sorted(f.glob(f"IWM_quote_1m_0930-1600_dte10_{at:%Y%m}*.parquet"))
            if not fs:
                continue
            ts = datetime(at.year, at.month, at.day, at.hour, at.minute)
            q = (pl.scan_parquet(fs).filter(pl.col("timestamp").dt.replace_time_zone(None).dt.truncate("1m") == ts)
                 .filter(pl.col("right") == "PUT")
                 .filter(pl.col("expiration") == f"{r['expiration']:%Y-%m-%d}")
                 .filter(pl.col("strike").is_in([x.contract.strike for x in legs]))
                 .select("strike", "bid_size", "ask_size").collect())
            sz = []
            for x in legs:
                y = q.filter(pl.col("strike") == x.contract.strike)
                if y.height:
                    sz.append(int(y["bid_size" if x.ratio < 0 else "ask_size"][-1]))
            if len(sz) == 2:
                rows.append(dict(tag=r["tag"], d0=at.date(), qty=r["qty"], size=min(sz), ratio=r["qty"] / max(min(sz), 1)))
        df = pl.DataFrame(rows)
        out(f"  本金 ${cap:,.0f}：{df.height} 笔，张数中位 {df['qty'].median():.0f}、最大 {df['qty'].max()}；"
            f"盘口量中位 {df['size'].median():.0f}；张数 / 盘口量 中位 {df['ratio'].median():.1f}、"
            f"90 分位 {df['ratio'].quantile(0.9):.1f}、超过 1 倍的 {(df['ratio'] > 1).mean():.0%}")
        for tag in (FRI, MON):
            x = df.filter(pl.col("tag") == tag)
            out(f"    {tag}：张数中位 {x['qty'].median():.0f}，盘口量中位 {x['size'].median():.0f}，比值中位 {x['ratio'].median():.1f}")
        df.write_parquet(LOGS / f"p7_capacity_{cap}.parquet")


# ---- P8：统计区间 ----
def p8(c: Ctx, out):
    r = c.run()
    eq = r.equity
    v = np.concatenate([[spec.CAPITAL], eq["equity"].to_numpy()])
    d = v[1:] / v[:-1]
    wk = eq["date"].dt.strftime("%G-%V").to_list()
    weeks = list(dict.fromkeys(wk))
    blocks = [d[[w == x for w in wk]] for x in weeks]
    yrs = ((eq["date"][-1] - eq["date"][0]).days + 1) / spec.YEAR_DAYS

    def stats(rr):
        p = np.cumprod(rr)
        cagr = p[-1] ** (1 / yrs) - 1
        dd = float(np.min(np.concatenate([[1], p]) / np.maximum.accumulate(np.concatenate([[1], p])) - 1))
        return cagr, dd, cagr / -dd if dd < 0 else float("inf")

    rng = np.random.default_rng(spec.SEED)
    nb = len(blocks)
    B = spec.BOOT_BLOCK
    out_ = []
    for _ in range(spec.BOOT_N):
        idx = []
        while len(idx) < nb:
            s = int(rng.integers(0, nb))
            idx += [(s + i) % nb for i in range(B)]
        out_.append(stats(np.concatenate([blocks[i] for i in idx[:nb]])))
    a = np.array(out_)
    base = stats(d)
    out(f"P8 挂牌起（{eq['date'][0]} → {eq['date'][-1]}，{nb} 周）按周循环分块自助抽样（块长 {B} 周，{spec.BOOT_N} 次）")
    out(f"  原样：年化 {base[0]:.1%} / 回撤 {base[1]:.1%} / Calmar {base[2]:.2f}")
    for i, n in enumerate(("年化", "回撤", "Calmar")):
        lo, mid, hi = np.quantile(a[:, i], [0.05, 0.5, 0.95])
        out(f"  {n}：5% {lo:.3g}  中位 {mid:.3g}  95% {hi:.3g}")
    wret = np.array([np.prod(b) - 1 for b in blocks])
    order = np.argsort(-wret)
    for k in (1, 5):
        rr = d.copy()
        for i in order[:k]:
            rr[[w == weeks[i] for w in wk]] = 1.0
        s = stats(rr)
        out(f"  去掉最好的 {k} 周（{', '.join(weeks[i] for i in order[:k])}）：年化 {s[0]:.1%} / 回撤 {s[1]:.1%} / Calmar {s[2]:.2f}")


def main():
    want = sys.argv[1:] or ["P1", "P4", "P5", "P6", "P7", "P8"]
    LOGS.mkdir(exist_ok=True)
    c = Ctx()
    for p in want:
        f = (LOGS / f"audit_{p}.log").open("w", encoding="utf-8")

        def out(s, f=f):
            print(s, flush=True)
            f.write(s + "\n")
        {"P1": p1, "P4": p4, "P5": p5, "P6": p6, "P7": p7, "P8": p8}[p](c, out)
        f.close()


if __name__ == "__main__":
    main()
