"""#41 记录 28 的底线（记录 58 事先登记的判定）：新档对对照，$25k 与 $1M 下 IS 与全段的年化、Calmar 都不降；同跌 12% 不更深；
去掉最好一笔 / 最好一周后 Calmar 仍更高。另报：被跳过的单（对照里有、新档里没有的开仓）在对照里的实际盈亏，按流、IS / OOS 分开。
结果存 out/floor_<新>_<对照>.json 与 out/runs/<档>_<段>/。

用法（IB2/ 下）：python -B sellput/explore/r26/floor.py VS15PT VS15
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.evaluate import robust, stress  # noqa: E402
from scripts.evaluate.metrics import summary  # noqa: E402
from scripts.plugin import registry  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"


def runs(st, m) -> dict:
    out = {"FULL": backtest(st, m, spec.CAPITAL, "FULL"), "FULL_1M": backtest(st, m, spec.CAPITAL_BIG, "FULL"),
           "OOS": backtest(st, m, spec.CAPITAL, "OOS")}
    out["IS"] = out["FULL"].until(spec.IS_END)
    out["IS_1M"] = out["FULL_1M"].until(spec.IS_END)
    for k, r in out.items():
        r.save(OUT / "runs" / f"{st.name}_{k}")
    return out


def main(new, base):
    a_st, b_st = registry.get(new), registry.get(base)
    m = load_market([a_st, b_st])
    a, b = runs(a_st, m), runs(b_st, m)
    rep = {"new": new, "base": base, "cells": {}, "checks": {}}
    ok_all = True
    for k in ("FULL", "IS", "FULL_1M", "IS_1M", "OOS"):
        sa, sb = summary(a[k]), summary(b[k])
        rep["cells"][k] = {"new": [sa["cagr"], sa["maxdd"], sa["calmar"]], "base": [sb["cagr"], sb["maxdd"], sb["calmar"]]}
        if k != "OOS":
            ok = sa["cagr"] >= sb["cagr"] - 1e-12 and (sa["calmar"] or 0) >= (sb["calmar"] or 0) - 1e-12
            rep["checks"][f"{k} 年化与 Calmar 不降"] = ok
            ok_all &= ok
    ta = stress.same_drop(a["IS"], m.close, window=spec.WINDOWS["IS"])
    tb = stress.same_drop(b["IS"], m.close, window=spec.WINDOWS["IS"])
    rep["tail"] = {str(x): [ta[x], tb[x]] for x in ta}
    ok = ta[0.12] >= tb[0.12] - 1e-9
    rep["checks"]["同跌 12% 不更深"] = ok
    ok_all &= ok
    cb = summary(b["FULL"])["calmar"]
    for nm, fn in (("去掉最好一笔 Calmar 仍更高", robust.without_best_trade), ("去掉最好一周 Calmar 仍更高", robust.without_best_week)):
        c = summary(fn(a["FULL"]))["calmar"]
        rep["checks"][nm] = c > cb
        rep[nm] = [c, cb]
        ok_all &= c > cb
    rep["floor_all"] = ok_all
    # 被跳过的单：对照里有、新档里没有的 (流, 开仓时刻)
    key = ["tag", "opened"]
    ta_, tb_ = a["FULL"].trades, b["FULL"].trades
    sk = tb_.join(ta_.select(key), on=key, how="anti").with_columns(
        per=pl.when(pl.col("opened").dt.date() <= spec.IS_END).then(pl.lit("IS")).otherwise(pl.lit("OOS")))
    g = sk.group_by("tag", "per").agg(pl.len().alias("n"), pl.col("pnl").sum().round(0).alias("pnl"),
                                       (pl.col("pnl") < 0).sum().alias("n_loss")).sort("tag", "per")
    rep["skipped"] = g.to_dicts()
    added = ta_.join(tb_.select(key), on=key, how="anti")
    rep["added"] = added.group_by("tag").agg(pl.len().alias("n"), pl.col("pnl").sum().round(0).alias("pnl")).sort("tag").to_dicts()
    for nm, t in (("new", ta_), ("base", tb_)):
        rep[f"loss_{nm}"] = {"n_loss": int((t["pnl"] < 0).sum()), "loss_sum": float(t.filter(pl.col("pnl") < 0)["pnl"].sum()),
                             "gain_sum": float(t.filter(pl.col("pnl") > 0)["pnl"].sum()), "n": t.height}
    OUT.mkdir(exist_ok=True)
    (OUT / f"floor_{new}_{base}.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main(*sys.argv[1:])
