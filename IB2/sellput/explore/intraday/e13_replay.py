"""E13：实盘计划（opt/plan.py）与回测（L 口径）逐笔一致性——OOS + FWD 段的 VS15（issue #41 记录 16 第五轮）。

回测 L：IWM 流 13:30 分钟盘口成交、SPY 流 15:50 分钟盘口成交（门槛 union）；VS15 的出场经 exits.hook 换成 VIX 停损。
plan.py 回放：同一天用 EOD 收盘链（data.load）、当天收盘 / 前一日收盘的 VIX 与 VIX3M、前一日为止的 rv20，
  在场仓位 = 回测当天在场的仓位（开仓日 < 当天 ≤ 最后一天），权益 = 回测前一交易日收盘权益（$25k 起步）。
  所以两边的差别只来自**当天的选腿、限价与定仓**（EOD 收盘 vs 13:30 / 15:50 分钟盘口），以及计划与回测规则本身不一致的地方。
回放用 mode="all"（plan 内按开仓时刻先后抢额度，与实盘两次运行同序）。
逐日比：每条流 开 / 不开、到期日、短腿、长腿、张数；另列 plan 的 stop_close（收盘停损 / VIX 停损）与回测当天以 i_rule 平掉的仓位。
输出 out/e13_replay.csv（逐流逐日）、out/e13_replay_sum.csv（按流汇总一致率）。
用法（intraday 目录）：THETADATA_TIER=value python -B e13_replay.py
"""
from __future__ import annotations

import os
import sys
from datetime import date

os.environ["U_EXEC"] = "L"
import e1_account as A  # noqa: E402

import numpy as np  # noqa: E402
import polars as pl  # noqa: E402

import exits  # noqa: E402
import isim as I  # noqa: E402

sys.path.insert(0, str(I.C.HERE.parent / "opt"))
import data  # noqa: E402
import plan as PL  # noqa: E402
import strategy as S  # noqa: E402

W, LS, U = I.C.W, A.LS, A.U
CAP = 25_000.0
TIER = os.environ.get("E13_TIER", "VS15")
WIN = (W.OOS[0], W.DATA_END)


def backtest():
    exits.hook(LS)
    w, scen, caps, gates = LS["cur_spec"](TIER)
    cal = LS["cal_of"](*WIN)
    eq, done, sym = U.run(w, scen, caps, 0.5, CAP, gates=gates, cal=cal, size=U.vol_size(TIER), cap_scale=U.cap_scale(TIER))
    return eq, done, sym, cal


def closes(t):
    d = data.yf_daily(t).sort("date")
    return dict(zip(d["date"].to_list(), d["close"].to_list()))


def main():
    eq, done, sym, cal = backtest()
    ev = dict(zip(eq["date"].to_list(), (eq["equity"].to_numpy() * CAP).tolist()))
    vix, v3 = closes("^VIX"), closes("^VIX3M")
    px = {s: data.yf_daily(s).sort("date") for s in ("IWM", "SPY")}
    rows = []
    prev_t = None
    for t in cal:
        if t > W.LAST_OPEN:
            break
        eq_prev = CAP if prev_t is None else ev[prev_t]
        todays = [n for n in S.TIERS[TIER] if S.STREAMS[n].weekday == t.weekday()]
        live = [(tr, u) for tr, u in done if tr.t0 < t <= tr.dates[-1]]
        opened = {tr.info["stream"]: (tr, u) for tr, u in done if tr.t0 == t}
        rule_exit = [(tr, u) for tr, u in done if tr.t0 < t and tr.dates[-1] == t and tr.exit == "i_rule" and tr.legs[0].exp > t
                     and tr.total <= 0]       # 止盈（i_rule 且赚钱）由 plan 的 GTC 止盈单处理，不在 stop_close 里
        if not todays and not live:
            prev_t = t
            continue
        chains = {s: data.load(s, 50, start=t, end=t).drop("date") for s in ("IWM", "SPY")}
        pos = [dict(stream=tr.info["stream"], sym=sym[tr.info["stream"]], expiration=tr.legs[0].exp,
                    short=max(l.strike for l in tr.legs), long=min(l.strike for l in tr.legs), qty=int(u),
                    credit=-tr.cost0, max_loss=tr.risk, opened=tr.t0) for tr, u in live]
        rv = S.rv20({s: px[s].filter(pl.col("date") < t)["close"].to_list() for s in ("IWM", "SPY")})
        spots = {s: float(px[s].filter(pl.col("date") == t)["close"][0]) for s in ("IWM", "SPY")}
        pv = vix.get(cal[cal.index(t) - 1]) if cal.index(t) else None
        pv3 = v3.get(cal[cal.index(t) - 1]) if cal.index(t) else None
        r = PL.plan(TIER, t, chains, vix.get(t, float("nan")), eq_prev, pos, vix3m=v3.get(t), spots=spots, vix_prev=pv,
                    vix3m_prev=pv3, mode="all", rv20=rv)
        pl_open = {o["stream"]: o for o in r["open"]}
        for n in todays:
            b, p = opened.get(n), pl_open.get(n)
            bt = None if b is None else b[0]
            rows.append(dict(date=t, stream=n, kind="open", bt=b is not None, plan=p is not None,
                             bt_E=None if bt is None else bt.legs[0].exp, plan_E=None if p is None else p["expiration"],
                             bt_short=None if bt is None else max(l.strike for l in bt.legs), plan_short=None if p is None else p["short"],
                             bt_long=None if bt is None else min(l.strike for l in bt.legs), plan_long=None if p is None else p["long"],
                             bt_qty=None if b is None else int(b[1]), plan_qty=None if p is None else p["qty"],
                             bt_credit=None if bt is None else -bt.cost0 / 100, plan_credit=None if p is None else p["limit_credit_per_share"],
                             note="; ".join(x for x in r["skip"] if x.startswith(n))[:200]))
        plan_stop = {(x["stream"], x["opened"]) for x in r["stop_close"]}
        bt_stop = {(tr.info["stream"], tr.t0) for tr, _ in rule_exit}
        for k in plan_stop | bt_stop:
            rows.append(dict(date=t, stream=k[0], kind="stop", bt=k in bt_stop, plan=k in plan_stop, note=str(k[1])))
        prev_t = t
    df = pl.DataFrame(rows, infer_schema_length=None)
    df.write_csv(I.OUT / "e13_replay.csv")
    o = df.filter(pl.col("kind") == "open")
    both = pl.col("bt") & pl.col("plan")
    s = o.group_by("stream").agg(
        days=pl.len(), bt_n=pl.col("bt").sum(), plan_n=pl.col("plan").sum(), both=both.sum(),
        same_E=(both & (pl.col("bt_E") == pl.col("plan_E"))).sum(),
        same_short=(both & (pl.col("bt_short") == pl.col("plan_short"))).sum(),
        same_long=(both & (pl.col("bt_long") == pl.col("plan_long"))).sum(),
        same_qty=(both & (pl.col("bt_qty") == pl.col("plan_qty"))).sum(),
        qty_ratio=(pl.col("plan_qty") / pl.col("bt_qty")).filter(both).median(),
        credit_ratio=(pl.col("plan_credit") / pl.col("bt_credit")).filter(both).median()).sort("stream")
    s.write_csv(I.OUT / "e13_replay_sum.csv")
    st = df.filter(pl.col("kind") == "stop")
    pl.Config.set_tbl_rows(60); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    print(s)
    print(st.group_by("stream", "bt", "plan").len().sort("stream"))
    print(o.filter(pl.col("bt") != pl.col("plan")).select("date", "stream", "bt", "plan", "note").head(40))


if __name__ == "__main__":
    main()
