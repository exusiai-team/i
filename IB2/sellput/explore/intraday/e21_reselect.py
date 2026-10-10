"""E21：修正分钟缓存缺口后原样重跑 VS 选档，候选 VS1′ / VS15′ 对现行（issue #41 记录 30 第十四轮，判定规则事先登记）。

候选 = ab_xasset/long/u_long_select_r3_wide+eff+stop2+grade+sf2_L.json 的 FINAL|稳健（L_* 名换成 strategy 名，额度顺序同 _VS1），
VS15′ = × 1.5（上限 1）；定仓、尾部上限、出场（收盘 2 倍停损）同现行，只换比例与 spy_thu6 的 Δ。
对每档、每种本金（$25k / $1M）报 IS / OOS / 全段年化、回撤、Calmar，同跌 3% / 12%（IS 在场仓位），
以及"去掉候选相对现行超额最大的一周"（那一周候选的逐日收益换成现行的）之后的全段 Calmar。
输出 out/e21_reselect.csv。用法（intraday 目录）：THETADATA_TIER=value python -B e21_reselect.py
"""
import json
import os

os.environ["U_EXEC"] = "L"
import e1_account as A  # noqa: E402

import numpy as np  # noqa: E402
import polars as pl  # noqa: E402

LS, U, W, OUT = A.LS, A.U, A.W, A.OUT
SEGS = (("IS", W.SEGMENTS["IS"]), ("OOS", W.SEGMENTS["OOS"]), ("FULL", (W.S0, W.DATA_END)))
NAME = {"L_sf5_": "spy_fri5_", "L_m1_": "iwm_mon1_", "L_m2_": "iwm_mon2_", "L_st6_": "spy_thu6_", "L_f2_": "iwm_fri2_",
        "L_sf2_": "spy_fri2_", "L_f1_": "iwm_fri1_", "L_sf1_": "spy_fri1_"}


def candidate():
    from pathlib import Path
    p = Path(__file__).resolve().parent.parent / "ab_xasset" / "long" / "u_long_select_r3_wide+eff+stop2+grade+sf2_L.json"
    w = json.loads(p.read_text())["pick"]["FINAL|稳健"]["w"]
    out = {}
    for k, v in w.items():
        pre = next(x for x in NAME if k.startswith(x))
        out[NAME[pre] + k[len(pre):]] = v
    S = U.TR._lib().S
    missing = [n for n in out if n not in S.STREAMS]
    assert not missing, f"strategy.STREAMS 缺 {missing}"
    order = [n.split("_d")[0] for n in S.TIERS["VS1"]]          # 额度顺序按现行 _VS1 的开仓位
    vs1 = dict(sorted(out.items(), key=lambda kv: order.index(kv[0].split("_d")[0])))
    return {"VS1": vs1, "VS15": {n: round(min(1.0, rf * 1.5), 4) for n, rf in vs1.items()}}


def evaluate(tier, var, cap):
    A.CAP = cap
    row = dict(tier=tier, var=var, cap=cap)
    for seg, win in SEGS:
        (eq, _d, _), _ = A.run(tier, None, win)
        c, dd = A.stats(eq)
        row |= {f"{seg}_cagr": c, f"{seg}_dd": dd, f"{seg}_calmar": c / -dd}
        if seg == "FULL":
            row["_eq"] = eq
    row["tail3"], row["tail12"] = A.tail_is(tier, None)
    return row


def no_best_week(cand, base):
    """候选相对现行超额最大的一周（按 ISO 周合计逐日收益差），那一周候选换成现行的逐日收益，重算全段年化 / 回撤。"""
    j = cand.select("date", c="equity").join(base.select("date", b="equity"), on="date")
    vc = np.concatenate([[1.0], j["c"].to_numpy()])
    vb = np.concatenate([[1.0], j["b"].to_numpy()])
    rc, rb = vc[1:] / vc[:-1] - 1, vb[1:] / vb[:-1] - 1
    wk = j["date"].dt.strftime("%G-%V").to_numpy()
    ex = pl.DataFrame({"wk": wk, "d": rc - rb}).group_by("wk").agg(pl.col("d").sum()).sort("d", descending=True)
    top = ex["wk"][0]
    r = np.where(wk == top, rb, rc)
    v = np.concatenate([[1.0], np.cumprod(1 + r)])
    yrs = (j["date"][-1] - j["date"][0]).days / 365.25
    dd = float((v / np.maximum.accumulate(v) - 1).min())
    c = v[-1] ** (1 / yrs) - 1
    return top, float(ex["d"][0]), c, dd


def main():
    cand = candidate()
    print("候选", cand, flush=True)
    orig = LS["cur_spec"]

    def spec(t):
        w, *rest = orig(t)
        return (dict(cand[t]), *rest) if t in cand else (w, *rest)
    rows = []
    for cap in (25_000.0, 1_000_000.0):
        for tier in ("VS1", "VS15"):
            LS["cur_spec"] = orig
            b = evaluate(tier, "current", cap)
            LS["cur_spec"] = spec
            c = evaluate(tier, "reselect", cap)
            LS["cur_spec"] = orig
            wk, ex, cc, dd = no_best_week(c["_eq"], b["_eq"])
            c |= dict(best_week=wk, best_week_excess=ex, FULL_calmar_nobest=cc / -dd)
            b |= dict(best_week=None, best_week_excess=None, FULL_calmar_nobest=b["FULL_calmar"])
            for r in (b, c):
                r.pop("_eq")
                rows.append(r)
                print({k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()}, flush=True)
    df = pl.DataFrame(rows)
    df.write_csv(OUT / "e21_reselect.csv")
    # 记录 30 的判定：两种本金、两档，IS / 全段年化与 Calmar 都不低、同跌 12% 不更深、去掉超额最大一周后全段 Calmar 仍不低
    ok = True
    for cap in (25_000.0, 1_000_000.0):
        for tier in ("VS1", "VS15"):
            g = {r["var"]: r for r in rows if r["tier"] == tier and r["cap"] == cap}
            b, c = g["current"], g["reselect"]
            checks = {k: c[k] >= b[k] - 1e-12 for k in ("IS_cagr", "FULL_cagr", "IS_calmar", "FULL_calmar")}
            checks["tail12"] = c["tail12"] >= b["tail12"] - 1e-9
            checks["nobest"] = c["FULL_calmar_nobest"] >= b["FULL_calmar"] - 1e-12
            ok &= all(checks.values())
            print(tier, int(cap), checks)
    print("采纳" if ok else "维持现行")


if __name__ == "__main__":
    main()
