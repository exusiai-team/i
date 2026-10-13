"""#97 记录 6（第 3 轮）：IWMW 日历精细化 P2 + P3 的机制检验——IWMWC（Tier.cal）对 IWMW 多开 / 少开 / 改了张数的单。
用框架回测（FULL 窗口，$25k，两边同起点），不改策略：
  1. 逐笔列出 IWMWC 多开的单：日期、类型（长周末周五 → 周二 / 周五休市改周四开 / 半天市）、IS / OOS、张数、权利金、
     单位风险收益（盈亏 / (每组最大亏损 × 张数)）、出场方式；按类型汇总 IS / OOS，IS 独立事件 < 3 次的类型只报不判。
  2. 候选日历（10 个长周末周五、5 个周五休市周四、半天市开仓日）逐日：IWMWC 开没开，没开是为什么（VIX / 期限结构 / 限价没成交 / 张数 0）。
  3. 挤占：两边都开的单张数 / 盈亏变化、IWMW 开了而 IWMWC 没开的单；周末多出一单后，同一个周二到期的周一 iwm_mon1 拿到的预算。
  4. 半天市的行为：2024-12-24 周二到期的 12:50 检查、2025-07-03 周四 12:30 开仓、感恩节次日。
  5. 逐日收益差：领先 / 落后最多的各 10 天，是不是落在新增或改了的单的持有期里。
在 IB2/ 下运行：python -B sellput/explore/i97/cal_p2p3.py，输出同时写到 logs/cal_p2p3.log。"""
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))

from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.engine.contract import Leg  # noqa: E402
from scripts.engine.fill import executable_net  # noqa: E402
from scripts.engine.market import MarketView  # noqa: E402
from scripts.evaluate import robust  # noqa: E402
from scripts.evaluate.gate import judge  # noqa: E402
from scripts.evaluate.metrics import summary  # noqa: E402
from scripts.plugin import registry  # noqa: E402
from scripts.plugin.weekday import (HALF_DAYS, HALF_ENTRY, HALF_EXPIRY_CHECK, HALF_LIMIT_TILL, LISTED, WeekdaySpreads,  # noqa: E402
                                    entry_limit, needs_buyback, weekend_open)
from scripts.evaluate.stress import parse_legs  # noqa: E402
from strategy.iwmw import VARIANTS  # noqa: E402

LOGS = Path(__file__).parent / "logs"
START = LISTED[1] - timedelta(days=4)                 # 2024-04-19：第一个能开 iwm_fri2 的周五
FRI, MON = "iwm_fri2_d25_w2", "iwm_mon1_d25_w2"
TAGN = {FRI: "fri2", MON: "mon1"}
KINDS = ("长周末周五 → 周二", "周五休市周四开", "半天市开仓")


class _Cut(WeekdaySpreads):
    """只报不判的拆解：IWMWC 去掉某一类日历情形（_cut 返回 True 的周末不开 iwm_fri2）。不登记变体。"""
    VARIANTS = {"IWMWC": VARIANTS["IWMWC"]}

    def _cut(self, d: date) -> bool:
        raise NotImplementedError

    def _E(self, s):
        E = super()._E(s)
        return None if E is not None and s.name == FRI and self._cut(self._calendar[self._i]) else E


class NoLong(_Cut):
    """去掉长周末周五 → 周二（保留周五休市改周四开 + 半天市）。"""
    def _cut(self, d):
        return d.weekday() == 4 and (d + timedelta(days=3)) not in self._trading


class LongOnly(_Cut):
    """只留长周末周五 → 周二（去掉周四开与半天市开仓）。"""
    def _cut(self, d):
        return weekend_open(d, self._trading) or d in HALF_DAYS


AM, PM, PM_HALF = time(9, 35), time(15, 59), time(12, 59)


def mid(market, legs, day: date, at: time) -> float:
    """价差中间价（短腿 − 长腿，每股，正数 = 卖方的负债）：各腿取截至 at 的最后一笔有效报价（最多回看 15 分钟）；同 audit.py。"""
    lo = (datetime.combine(day, at) - timedelta(minutes=15)).time()
    ts, b, a = market.minute_path([x.contract for x in legs], day, lo, at)
    v = 0.0
    for i, x in enumerate(legs):
        ok = np.isfinite(b[i]) & np.isfinite(a[i]) & (a[i] > 0) & (a[i] >= b[i]) if len(ts) else np.array([], bool)
        if not ok.any():
            return float("nan")
        j = np.flatnonzero(ok)[-1]
        v += -x.ratio * (b[i, j] + a[i, j]) / 2
    return v


def split_pnl(market, cal: list, x: dict) -> dict:
    """一笔按中间价拆段（$）：开仓→当日收盘 / 跳空（上一收盘→下一个交易日 09:35，含周末与长假）/ 盘中（09:35→收盘，到期日算到结算）/ 出场与费用。
    开仓价相对开仓那一分钟中间价的多收（+）/ 少收（−）单列 entry。"""
    legs = parse_legs(x["legs"])
    d0, E = x["d0"], x["expiration"]
    days = [d for d in cal if d0 <= d <= E]
    q = x["qty"] * 100
    pm = lambda d: PM_HALF if d in HALF_DAYS else PM        # noqa: E731
    pts = [("open", d0, x["opened"].time()), ("pm", d0, pm(d0))]
    for d in days[1:]:
        pts += [("am", d, AM), ("pm", d, pm(d))]
    v = [mid(market, legs, d, at) for _, d, at in pts]
    ks, kl = legs[0].contract.strike, legs[1].contract.strike
    S = market.close("IWM", E)
    intrinsic = max(ks - S, 0) - max(kl - S, 0)
    v[-1] = intrinsic
    seg_ = {"entry": (x["credit"] - v[0]) * q, "D0 开仓→收盘": -(v[1] - v[0]) * q}
    gap = intra = 0.0
    for j in range(1, len(days)):
        i = 2 * j
        gap += -(v[i] - v[i - 1]) * q
        intra += -(v[i + 1] - v[i]) * q
    seg_["跳空"], seg_["盘中"] = gap, intra
    seg_["出场与费用"] = x["pnl"] - (x["credit"] - intrinsic) * q
    return seg_


def seg(d: date) -> str:
    return "IS" if d <= spec.IS_END else "OOS"


def trades_of(r, cal: list) -> pl.DataFrame:
    """逐组一行（trades 里一组价差可能有两行：买回短腿 + 到期）。"""
    tr = (r.trades.group_by("id", maintain_order=True)
          .agg(pl.col("tag").first(), pl.col("opened").first(), pl.col("closed").max(), pl.col("qty").first(),
               pl.col("open_net").first(), pl.col("risk").first(), pl.col("pnl").sum(), pl.col("exit").last(),
               pl.col("expiration").first(), pl.col("legs").first())
          .filter(pl.col("opened") >= pl.datetime(START.year, START.month, START.day)))
    rows = []
    for x in tr.iter_rows(named=True):
        d0 = x["opened"].date()
        rows.append({**x, "d0": d0, "seg": seg(d0), "R": x["risk"] * x["qty"], "credit": -x["open_net"],
                     "prem": -x["open_net"] * 100 * x["qty"], "cw": -x["open_net"] * 100 / (x["risk"] - x["open_net"] * 100), "unit": x["pnl"] / (x["risk"] * x["qty"]),
                     "kind": kind(x["tag"], d0, x["expiration"], set(cal))})
    return pl.DataFrame(rows)


def kind(tag: str, d0: date, E: date, trading: set) -> str:
    """这笔单属于哪一类日历情形（平常 = 都不是）。"""
    if tag == FRI and d0.weekday() == 3:
        return KINDS[1]
    if tag == FRI and d0.weekday() == 4 and (d0 + timedelta(days=3)) not in trading:
        return KINDS[0]
    if d0 in HALF_DAYS:
        return KINDS[2]
    return "平常"


def line(x: dict) -> str:
    return (f"  {x['d0']} {x['opened']:%H:%M} {TAGN.get(x['tag'], x['tag']):5s} {x['seg']:3s} {x['kind']:10s} 到期 {x['expiration']}  "
            f"{x['qty']:4d} 张  权利金 ${x['credit']:.2f}/股 (${x['prem']:>7,.0f})  盈亏 ${x['pnl']:>8,.0f}  单位风险收益 {x['unit']:+7.1%}  {x['exit']}")


def unit(df: pl.DataFrame) -> float:
    return float(df["pnl"].sum() / df["R"].sum()) if df.height else float("nan")


def main():
    LOGS.mkdir(exist_ok=True)
    f = (LOGS / "cal_p2p3.log").open("w", encoding="utf-8")

    def out(s=""):
        print(s, flush=True)
        f.write(s + "\n")

    pl.Config.set_tbl_rows(80)
    pl.Config.set_tbl_width_chars(220)
    sts = {n: registry.get(n) for n in ("IWMW", "IWMWC")}
    market = load_market(list(sts.values()))
    cal = market.days()
    res = {n: backtest(st, market, spec.CAPITAL, "FULL") for n, st in sts.items()}
    tr = {n: trades_of(r, cal) for n, r in res.items()}
    for n in res:
        s = summary(res[n])
        out(f"{n}（FULL，$25k）：年化 {s['cagr']:.2%} / 回撤 {s['maxdd']:.2%} / Calmar {s['calmar']:.2f}，{tr[n].height} 笔（挂牌起）")
    key = lambda d: {(x["tag"], x["d0"]): x for x in d.iter_rows(named=True)}      # noqa: E731
    kb, kc = key(tr["IWMW"]), key(tr["IWMWC"])
    extra = tr["IWMWC"].filter(pl.Series([(t, d) not in kb for t, d in zip(tr["IWMWC"]["tag"], tr["IWMWC"]["d0"])]))
    lost = tr["IWMW"].filter(pl.Series([(t, d) not in kc for t, d in zip(tr["IWMW"]["tag"], tr["IWMW"]["d0"])]))
    both = [(kb[k], kc[k]) for k in kb if k in kc]

    # ---- 1. 多开的单 ----
    out(f"\n== 1. IWMWC 多开的单（{extra.height} 笔）==")
    for x in extra.sort("d0").iter_rows(named=True):
        out(line(x))
    out("\n按类型汇总（单位风险收益 = Σ盈亏 / Σ(每组最大亏损 × 张数)；独立事件 = 周末数）：")
    for k in KINDS:
        for s in ("IS", "OOS"):
            x = extra.filter((pl.col("kind") == k) & (pl.col("seg") == s))
            if x.height:
                note = "（IS 独立事件 < 3，只报不判）" if s == "IS" and x.height < 3 else ""
                out(f"  {k:10s} {s:3s} {x.height:2d} 笔  盈亏 ${x['pnl'].sum():>8,.0f}  单位风险收益 {unit(x):+7.2%}  胜率 {(x['pnl'] > 0).mean():.0%}  "
                    f"最差一笔 ${x['pnl'].min():,.0f} ({x.sort('pnl')['unit'][0]:+.1%}){note}")
    out("\n权利金厚度（权利金 / 宽度，按每组算）与结果（记录 4 的预期：长周末每单位风险的溢价应更厚）：")
    ref0 = tr["IWMW"].filter(pl.col("tag") == FRI)
    for s in ("IS", "OOS"):
        for nm, x in ((KINDS[0], extra.filter(pl.col("kind") == KINDS[0])), ("周四开 + 半天市", extra.filter(pl.col("kind").is_in(list(KINDS[1:])))),
                      ("IWMW 平常周五", ref0)):
            x = x.filter(pl.col("seg") == s)
            if x.height:
                out(f"  {s:3s} {nm:14s} {x.height:3d} 笔  权利金 / 宽度 中位 {x['cw'].median():.3f}  均值 {x['cw'].mean():.3f}  "
                    f"单位风险收益 {unit(x):+7.2%}  亏损单 {int((x['pnl'] < 0).sum())} 笔  赢的单位风险收益均值 {x.filter(pl.col('pnl') > 0)['unit'].mean():+.1%}")
    for s in ("IS", "OOS", "合计"):
        x = extra.filter(pl.col("seg") == s) if s != "合计" else extra
        out(f"  多开合计 {s:3s} {x.height:2d} 笔  盈亏 ${x['pnl'].sum():>8,.0f}  单位风险收益 {unit(x):+7.2%}")
    ref = tr["IWMW"].filter(pl.col("tag") == FRI)
    for s in ("IS", "OOS"):
        x = ref.filter(pl.col("seg") == s)
        out(f"  对照：IWMW 的 iwm_fri2 {s:3s} {x.height:3d} 笔  单位风险收益 {unit(x):+7.2%}  胜率 {(x['pnl'] > 0).mean():.0%}")

    # ---- 1b. 按持有时段拆（中间价口径）----
    out("\n按持有时段拆（中间价口径，$；括号内是 Σ / Σ(每组最大亏损 × 张数)）：entry = 成交价相对开仓分钟中间价的多收；跳空 = 收盘 → 下一个交易日 09:35（含周末与长假）；"
        "盘中 = 09:35 → 收盘（到期日算到结算）；出场与费用 = 买回短腿、佣金相对持有到结算的差")
    cache = {}
    rowsplit = []
    pool = [("IWMWC", x) for x in tr["IWMWC"].iter_rows(named=True) if x["tag"] == FRI and x["kind"] != "平常"] + \
           [("IWMW", x) for x in tr["IWMW"].iter_rows(named=True) if x["tag"] == FRI]
    for n, x in pool:
        sp = split_pnl(market, cal, x)
        rowsplit.append({"n": n, "kind": x["kind"], "seg": x["seg"], "R": x["R"], "pnl": x["pnl"], **sp})
    ds = pl.DataFrame(rowsplit)
    cols = ["entry", "D0 开仓→收盘", "跳空", "盘中", "出场与费用"]
    for n, k in (("IWMWC", KINDS[0]), ("IWMWC", KINDS[1]), ("IWMWC", KINDS[2]), ("IWMW", "平常")):
        for s_ in ("IS", "OOS"):
            x = ds.filter((pl.col("n") == n) & (pl.col("kind") == k) & (pl.col("seg") == s_))
            if x.height:
                R = x["R"].sum()
                out(f"  {k if n == 'IWMWC' else 'IWMW 平常周五':14s} {s_:3s} {x.height:3d} 笔  盈亏 ${x['pnl'].sum():>8,.0f} ({x['pnl'].sum() / R:+6.2%})  "
                    + "  ".join(f"{c} ${x[c].drop_nans().sum():>7,.0f} ({x[c].drop_nans().sum() / R:+6.2%})" for c in cols))
    del cache

    # ---- 1c. 最大亏损的 10 笔（IWMWC）----
    out("\n== 最大亏损的 10 笔（IWMWC）：路径与卡点 ==")
    w = VARIANTS["IWMWC"].weights
    eq = res["IWMWC"].equity
    prev_eq = dict(zip(eq["date"].to_list(), [spec.CAPITAL] + eq["equity"].to_list()[:-1]))
    for x in tr["IWMWC"].sort("pnl").head(10).iter_rows(named=True):
        sp = split_pnl(market, cal, x)
        pe = prev_eq[x["d0"]]
        prop = int(w[x["tag"]] * pe / x["risk"] + 1e-9)
        b = kb.get((x["tag"], x["d0"]))
        out(f"  {x['d0']} {TAGN[x['tag']]:5s} {x['seg']:3s} {x['kind']:10s} {x['qty']:4d} 张（比例张数 {prop}，{'比例' if x['qty'] >= prop else '尾部预算 / 上限'}卡住；风险占权益 {x['R'] / pe:.1%}）"
            f" 盈亏 ${x['pnl']:>8,.0f}（权益 {x['pnl'] / pe:+.1%}，风险 {x['unit']:+.0%}）{x['exit']}；开仓 {sp['D0 开仓→收盘']:+,.0f} 跳空 {sp['跳空']:+,.0f} 盘中 {sp['盘中']:+,.0f} "
            f"出场与费用 {sp['出场与费用']:+,.0f}；IWMW 同日：{'${:,.0f}（{} 张）'.format(b['pnl'], b['qty']) if b else '没开'}")

    # ---- 2. 候选日历逐日 ----
    out("\n== 2. 候选日历逐日（IWMWC 开没开；没开的原因）==")
    trading = set(cal)
    cands = []
    for d in cal:
        if d < START:
            continue
        nxt = d + timedelta(days=1)
        if d.weekday() == 4 and (d + timedelta(days=3)) not in trading:
            cands.append((d, KINDS[0]))
        elif d.weekday() == 3 and nxt not in trading and (d + timedelta(days=5)) in trading:
            cands.append((d, KINDS[1]))
        elif d in HALF_DAYS and d.weekday() in (3, 4):
            cands.append((d, "半天市（周四 / 周五）"))
    evs = res["IWMWC"].events
    for d, k in cands:
        c, b = kc.get((FRI, d)), kb.get((FRI, d))
        prev = cal[cal.index(d) - 1]
        v, v3 = market.close("^VIX", prev), market.close("^VIX3M", prev)
        if c:
            what = f"开 {c['qty']} 张 {c['opened']:%H:%M} 到期 {c['expiration']} 盈亏 ${c['pnl']:,.0f}（{c['exit']}）"
        else:
            e = evs.filter(pl.col("at").dt.date() == d)
            why = "、".join(f"{x['kind']}" for x in e.iter_rows(named=True)) or ("VIX > 30" if v and v > 30 else
                  "VIX / VIX3M ≥ 1" if v and v3 and v / v3 >= 1 else "其它（张数 0 / 门槛）")
            what = f"没开：{why}"
        out(f"  {d} {k:14s} {seg(d):3s} VIX {v:5.1f} 比 {v / v3 if v and v3 else float('nan'):.3f}  IWMW {'开' if b else '没开'}  IWMWC {what}")

    # ---- 3. 挤占 ----
    out("\n== 3. 挤占：两边都开的单张数 / 盈亏有变化的，和 IWMW 开了而 IWMWC 没开的 ==")
    ch = [(a, b) for a, b in both if a["qty"] != b["qty"]]
    out(f"  两边都开 {len(both)} 笔，张数不同 {len(ch)} 笔，IWMW 开了而 IWMWC 没开 {lost.height} 笔")
    for a, b in sorted(ch, key=lambda p: p[0]["d0"]):
        out(f"  {a['d0']} {TAGN[a['tag']]:5s} {a['seg']:3s} 张数 {a['qty']:4d} → {b['qty']:4d}  盈亏 ${a['pnl']:>8,.0f} → ${b['pnl']:>8,.0f}  "
            f"{a['exit']} → {b['exit']}  {b['kind']}")
    for x in lost.sort("d0").iter_rows(named=True):
        out(f"  IWMW 有、IWMWC 没有：{line(x).strip()}")
    sx = pl.DataFrame([{"seg": a["seg"], "tag": a["tag"], "dq": b["qty"] - a["qty"], "dp": b["pnl"] - a["pnl"]} for a, b in both])
    for s in ("IS", "OOS"):
        for t in (FRI, MON):
            x = sx.filter((pl.col("seg") == s) & (pl.col("tag") == t))
            out(f"  共有单 {s:3s} {TAGN[t]}: {x.height:3d} 笔，盈亏差合计 ${x['dp'].sum():>8,.0f}（IWMWC − IWMW，路径分叉：权益不同带来张数不同）")
    out("\n  周末多出一单时，同一个周二到期的周一 iwm_mon1（IWMW → IWMWC）：")
    for d, k in cands:
        mon = next((m for m in cal if m > d and m.weekday() == 0), None)
        if mon is None or mon not in trading:
            continue
        a, b = kb.get((MON, mon)), kc.get((MON, mon))
        sa = f"{a['qty']} 张 ${a['pnl']:,.0f}" if a else "没开"
        sb = f"{b['qty']} 张 ${b['pnl']:,.0f}" if b else "没开"
        out(f"    {mon} 周一（周五 {d} {k}）：{sa} → {sb}")

    # ---- 4. 半天市行为 ----
    out("\n== 4. 半天市的行为 ==")
    for n in ("IWMW", "IWMWC"):
        t = tr[n]
        for d in sorted(x for x in HALF_DAYS if START <= x <= spec.DATA_END):
            op = t.filter(pl.col("d0") == d)
            ex = t.filter(pl.col("expiration") == d)
            for x in op.iter_rows(named=True):
                out(f"  [{n}] {d} 开仓：{line(x).strip()}")
            for x in ex.iter_rows(named=True):
                out(f"  [{n}] {d} 到期：{TAGN[x['tag']]} {x['qty']} 张，{x['d0']} 开，平仓 {x['closed']:%H:%M} {x['exit']}，盈亏 ${x['pnl']:,.0f}")
            if not len(op) and not len(ex):
                out(f"  [{n}] {d} 无开仓、无到期")
    raw = res["IWMWC"].trades.filter(pl.col("expiration") == date(2024, 12, 24))
    out("  2024-12-24 到期的成交明细（IWMWC，逐行）：")
    for x in raw.iter_rows(named=True):
        out(f"    id {x['id']} {x['tag']} 开 {x['opened']} 平 {x['closed']} {x['exit']} 张 {x['qty']} 盈亏 ${x['pnl']:,.0f}")
    out("  半天市前后的事件（IWMW / IWMWC）：")
    for n in ("IWMW", "IWMWC"):
        e = res[n].events.filter(pl.col("at").dt.date().is_in([d for d in HALF_DAYS if d >= START]))
        for x in e.sort("at").iter_rows(named=True):
            out(f"    [{n}] {x['at']} {x['kind']} {x['tag']} {x['detail']}")

    # ---- 5. 逐日收益差 ----
    out("\n== 5. 逐日收益差（IWMWC − IWMW，对数收益）：领先 / 落后最多的各 10 天 ==")
    j = (robust._daily(res["IWMWC"]).join(robust._daily(res["IWMW"]), on="date", suffix="_b", how="left")
         .with_columns(pl.col("r_b").fill_null(1.0)))
    j = j.with_columns((pl.col("r").log() - pl.col("r_b").log()).alias("lead")).filter(pl.col("date") >= START)
    changed = [(x["opened"].date(), x["closed"].date(), "多开" if (x["tag"], x["d0"]) not in kb else "张数不同")
               for x in tr["IWMWC"].iter_rows(named=True)
               if (x["tag"], x["d0"]) not in kb or kb[(x["tag"], x["d0"])]["qty"] != x["qty"]]

    def why(d):
        w = [f"{t} 持有中({a}→{b})" for a, b, t in changed if a <= d <= b]
        return "；".join(w[:2]) if w else "无多开 / 改张数的单在场"
    for title, o in (("领先最多", j.sort("lead", descending=True).head(10)), ("落后最多", j.sort("lead").head(10))):
        out(f"  {title}：")
        for x in o.iter_rows(named=True):
            out(f"    {x['date']} {seg(x['date']):3s} {x['lead']:+8.3%}  IWMWC {x['r'] - 1:+7.2%} / IWMW {x['r_b'] - 1:+7.2%}  {why(x['date'])}")
    tot = j["lead"].sum()
    inn = sum(x["lead"] for x in j.iter_rows(named=True) if any(a <= x["date"] <= b for a, b, _ in changed))
    out(f"  全部日子对数收益差合计 {tot:+.3%}，其中落在 多开 / 改张数的单持有期内的日子 {inn:+.3%}")
    for s in ("IS", "OOS"):
        x = j.filter(pl.col("date") <= spec.IS_END) if s == "IS" else j.filter(pl.col("date") > spec.IS_END)
        out(f"  {s} 对数收益差合计 {x['lead'].sum():+.3%}")

    # ---- 6. 半天市的限价单：2024-11-29 为什么没成交 ----
    out("\n== 6. 半天市限价单核对（IWMWC 的 12:30 挂单、挂到 12:59）==")
    st = sts["IWMWC"]
    for d in (date(2024, 11, 29), date(2025, 11, 28), date(2025, 7, 3)):
        at = HALF_ENTRY
        v = MarketView(market, datetime.combine(d, at))
        prev = cal[cal.index(d) - 1]
        E = next(x for x in cal if x > d and x.weekday() == 1)
        pick = st._pick(v, "IWM", E, 0.25, 0.02, at, prev)
        if pick is None or isinstance(pick, str):
            out(f"  {d}：选腿 {pick}")
            continue
        legs, net = pick
        bid, ask = v.quotes([x.contract for x in legs], at)
        lim = entry_limit(legs, bid, ask, 0.5)
        ts, b, a = market.minute_path([x.contract for x in legs], d, at, HALF_LIMIT_TILL)
        cr = [-float(executable_net(legs, b[:, i], a[:, i])) for i in range(len(ts))]
        best = max((c for c in cr if np.isfinite(c)), default=float("nan"))
        out(f"  {d} 到期 {E}：12:30 对手价权利金 ${-net:.2f}，限价 ${-lim:.2f}；12:30–12:59 有报价的 {len(ts)} 分钟里最好的对手价权利金 ${best:.2f}"
            f"（{'触及' if best >= -lim - 1e-9 else '没触及'}限价），{[f'{t:%H:%M}' for t in ts][:1]} …")
    out("  2024-12-24 周二到期的 12:50 检查：")
    t = tr["IWMWC"].filter(pl.col("expiration") == date(2024, 12, 24))
    v = MarketView(market, datetime(2024, 12, 24, 12, 50))
    F = WeekdaySpreads._expiry_forward(v, "IWM", HALF_EXPIRY_CHECK)
    for x in res["IWMWC"].trades.filter(pl.col("expiration") == date(2024, 12, 24)).iter_rows(named=True):
        legs = parse_legs(x["legs"])
        sh = next(l for l in legs if l.ratio < 0).contract.strike
        lo = next(l for l in legs if l.ratio > 0).contract.strike
        out(f"    12:50 远期 F = {F}，短腿 {sh}、长腿 {lo}，离短腿 {(F / sh - 1):+.3%}，needs_buyback = {needs_buyback(sh, lo, F)}；实际 {x['exit']}（{t.height} 笔）")
    out(f"  半天市的链：{HALF_ENTRY} / {HALF_EXPIRY_CHECK} 的 IWM 快照在 2024-12-24 是否存在：{market.chain_arrays('IWM', date(2024, 12, 24), HALF_EXPIRY_CHECK) is not None}")

    # ---- 7. 拆解（只报不判：看过结果后拆的，不登记）----
    out("\n== 7. 拆解（只报不判，不登记）：IWMWC 的三类日历情形各自的贡献 ==")
    cuts = {"IWMW": sts["IWMW"], "IWMWC": sts["IWMWC"], "去掉长周末（只留周四开 + 半天市）": NoLong("IWMWC"),
            "只留长周末（去掉周四开 + 半天市）": LongOnly("IWMWC")}
    wins = {"挂牌起": (START, spec.DATA_END), "挂牌起 IS": (START, spec.IS_END), "OOS": spec.OOS}
    for n, s_ in cuts.items():
        row = []
        for w, win in wins.items():
            m = summary(backtest(s_, market, spec.CAPITAL, win))
            row.append(f"{w} {m['cagr']:.1%} / {m['maxdd']:.1%} / {m['calmar']:.2f}")
        r = backtest(s_, market, spec.CAPITAL, "FULL")
        m = summary(r)
        mb = summary(backtest(s_, market, spec.CAPITAL_BIG, (START, spec.DATA_END)))
        row.append(f"挂牌起 $1M {mb['cagr']:.1%} / {mb['maxdd']:.1%} / {mb['calmar']:.2f}")
        row.insert(0, f"全段 {m['cagr']:.1%} / {m['maxdd']:.1%} / {m['calmar']:.2f}")
        out(f"  {n:34s} " + "  |  ".join(row))
        if n.startswith(("去掉", "只留")):
            ok, why_ = judge(r, res["IWMW"])
            out(f"    对 IWMW 的硬规矩（只报不判，拆解是看过结果后拆的）：{'成立' if ok else '不成立'}；{why_}")
    f.close()


if __name__ == "__main__":
    main()
