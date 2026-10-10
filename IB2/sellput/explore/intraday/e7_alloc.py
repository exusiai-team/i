"""E7：尾部预算分配器——同一天的新单按"预期收益 / 尾部占用"抢额度，代替"开仓时点先后"（issue #41 交接优先级 d）。

背景（记录 1 / D2）：除 SPY 多天流外，各流的张数由尾部上限决定，不由比例决定；谁先开谁先占，spy_fri2 只拿到想要张数的 7%。
这里只改抢额度的顺序（R3.portfolio 的 priority 钩子），每笔想要的张数（比例 × 定仓）、尾部上限、现金约束都不变：
  time   现行：IWM / RUTW 13:30 在前、SPY 15:50 在后（同 plan.py）
  spy    反过来，SPY 在前（看顺序本身值多少）
  er     优先级 = μ_s · risk / 最紧情景的占用，μ_s = 该流 IS 候选成交的平均 rr（每 1 美元风险的收益），
         占用 = max_i(−pay_i / cap_i)（每张在情景 i 的到期亏损 ÷ 当天该情景的上限）；μ 只用 IS（t0 ≤ IS_END）
  er_cr  同 er，但 μ 乘 clip(cr / 该流 IS 中位 cr, 0.5, 1.5)（E1：cr 对逐笔 rr 有信息，合并 IS t = 3.29）
注意：er / er_cr 在 13:30 就要知道 15:50 那笔 SPY 单的腿和权利金，是轻微的未来信息（实盘只能按 Δ 规则预估腿）；spy 同理。
各段从本金重新起步（同 s26）；同跌 3% / 12% 用 IS 内在场仓位（同 s26.tail_is）。
用法（intraday 目录）：THETADATA_TIER=value [E7_CAP=1000000] python -B e7_alloc.py → out/e7_alloc[_1m].csv
"""
import os

os.environ["U_EXEC"] = "L"
import e1_account as A  # noqa: E402

import polars as pl  # noqa: E402

LS, U, W, OUT, E = A.LS, A.U, A.W, A.OUT, A.E
CAP = float(os.environ.get("E7_CAP", 25_000))
A.CAP = CAP
TIERS = ("VS1", "VS15", "L1", "V1", "V15", "V2", "L2")
RULES = ("time", "spy", "er", "er_cr")


def stream_stats(tier):
    d = E.trades(tier).filter(pl.col("seg") == "IS").group_by("stream").agg(mu=pl.col("rr").mean(), med=pl.col("cr").median())
    return {r["stream"]: (r["mu"], r["med"]) for r in d.iter_rows(named=True)}


def priority(rule, st, sym):
    if rule == "time":
        return None
    if rule == "spy":
        return lambda tr, pay, caps: float(sym[tr.info["stream"]] == "SPY")

    def f(tr, pay, caps):
        mu, med = st[tr.info["stream"].replace("~rutw", "")]
        if rule == "er_cr":
            mu *= min(max((-tr.cost0 / tr.risk) / med, 0.5), 1.5)
        use = max([-p / c for p, c in zip(pay, caps) if p < 0] or [1e-9])
        return mu * tr.risk / use
    return f


def run(tier, pr, win):
    w, scen, caps, gates = LS["cur_spec"](tier)
    cal = LS["cal_of"](*win)
    return U.run(w, scen, caps, 0.5, CAP, gates=gates, cal=cal, size=U.vol_size(tier), cap_scale=U.cap_scale(tier),
                 priority=pr), cal


def tail_is(tier, pr):
    import u_readme as UR
    import numpy as np
    (eq, done, sym), cal = run(tier, pr, (W.S0, W.IS_END))
    v = eq["equity"].to_numpy() * CAP
    prev = dict(zip(cal, np.concatenate([[CAP], v[:-1]])))
    per = [UR.book_worst(done, cal, U.spot(), sym, [(x, x) for x in (0.03, 0.12)], prev, wd) for wd in (0, 3, 4)]
    return min(x[0] for x in per), min(x[1] for x in per)


if __name__ == "__main__":
    rows = []
    for tier in TIERS:
        st = stream_stats(tier)
        sym = U.R3.build(dict(LS["cur_spec"](tier)[0]), 0.5, U.TR._lib().Gates(basis="patched"), True)[1]
        for rule in RULES:
            pr = priority(rule, st, sym)
            row = dict(tier=tier, rule=rule, cap=CAP)
            for seg, win in (("IS", W.SEGMENTS["IS"]), ("OOS", W.SEGMENTS["OOS"]), ("FULL", (W.S0, W.DATA_END))):
                (eq, done, _), _ = run(tier, pr, win)
                c, d = A.stats(eq)
                row |= {f"{seg}_cagr": c, f"{seg}_dd": d, f"{seg}_calmar": c / -d, f"{seg}_n": len(done)}
            row["tail3"], row["tail12"] = tail_is(tier, pr)
            row["score"] = row["IS_cagr"] / -row["tail12"]
            rows.append(row)
            print({k: (round(v, 4) if isinstance(v, float) else v) for k, v in row.items()}, flush=True)
    df = pl.DataFrame(rows)
    df.write_csv(OUT / f"e7_alloc{'_1m' if CAP >= 1e6 else ''}.csv")
    pl.Config.set_tbl_rows(60); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    print(df.select("tier", "rule", *[pl.col(c).round(3) for c in df.columns if c.endswith(("cagr", "dd", "calmar")) or c in ("tail3", "tail12", "score")]))
