"""E22：现行档的周集中度自检（issue #41 记录 32 第十五轮，口径事先登记，只报不判）。

范围 VS1 / VS15 / L2 / V2 × $25k / $1M，L 口径、slip 0.5、全段（S0 → DATA_END），定仓与出场全同现行（e1_account.run，rule = base）。
做法：全段逐日收益按 ISO 周加总，取收益最高的 1 / 3 / 5 周，把这些周的逐日收益置 0，重算全段年化、最大回撤、Calmar。
报告：最好 5 周是哪几周及各自周收益；去掉前 1 / 3 / 5 周后的 Calmar；这 5 周占全段对数收益的比例。
复现核对（记录 34）：全段 Calmar 与入库的 out/s26_spec.csv（$25k）、out/e21_reselect.csv（VS 系 current 行，两种本金）比对。
输出 out/e22_weekconc.csv。用法（intraday 目录）：THETADATA_TIER=value python -B e22_weekconc.py
"""
import os

os.environ["U_EXEC"] = "L"
import e1_account as A  # noqa: E402

import numpy as np  # noqa: E402
import polars as pl  # noqa: E402

W, OUT = A.W, A.OUT
TIERS = ("VS1", "VS15", "L2", "V2")
CAPS = (25_000.0, 1_000_000.0)
KS = (1, 3, 5)


def cagr_dd(r, yrs):
    v = np.concatenate([[1.0], np.cumprod(1 + r)])
    return v[-1] ** (1 / yrs) - 1, float((v / np.maximum.accumulate(v) - 1).min())


def conc(eq):
    v = np.concatenate([[1.0], eq["equity"].to_numpy()])
    r = v[1:] / v[:-1] - 1
    yrs = (eq["date"][-1] - eq["date"][0]).days / 365.25
    wk = eq["date"].dt.strftime("%G-W%V").to_numpy()
    lr = np.log1p(r)
    weeks = pl.DataFrame({"wk": wk, "lr": lr}).group_by("wk").agg(pl.col("lr").sum()).sort(["lr", "wk"], descending=[True, False])
    c0, d0 = cagr_dd(r, yrs)
    row = dict(FULL_cagr=c0, FULL_dd=d0, FULL_calmar=c0 / -d0, n_weeks=weeks.height)
    top = weeks["wk"].to_list()[:max(KS)]
    for i, w in enumerate(top, 1):
        row[f"wk{i}"] = w
        row[f"wk{i}_ret"] = float(np.expm1(weeks["lr"][i - 1]))
    for k in KS:
        rk = np.where(np.isin(wk, top[:k]), 0.0, r)
        c, d = cagr_dd(rk, yrs)
        row |= {f"no{k}_cagr": c, f"no{k}_dd": d, f"no{k}_calmar": c / -d}
    row["top5_logshare"] = float(weeks["lr"][:5].sum() / lr.sum())
    return row


def reference():
    s26 = pl.read_csv(OUT / "s26_spec.csv").select("label", "full_calmar")
    ref = {(r["label"], 25_000.0): r["full_calmar"] for r in s26.iter_rows(named=True)}
    e21 = pl.read_csv(OUT / "e21_reselect.csv").filter(pl.col("var") == "current")
    ref |= {(r["tier"], float(r["cap"])): r["FULL_calmar"] for r in e21.iter_rows(named=True)}
    return ref


def main():
    ref = reference()
    rows = []
    for cap in CAPS:
        A.CAP = cap
        for tier in TIERS:
            (eq, _d, _), _ = A.run(tier, None, (W.S0, W.DATA_END))
            row = dict(tier=tier, cap=cap) | conc(eq)
            row["ref_calmar"] = ref.get((tier, cap))
            rows.append(row)
            print({k: (round(v, 4) if isinstance(v, float) else v) for k, v in row.items()}, flush=True)
    df = pl.DataFrame(rows)
    df.write_csv(OUT / "e22_weekconc.csv")
    pl.Config.set_tbl_rows(20); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    print(df.select("tier", "cap", *[pl.col(c).round(3) for c in ("FULL_calmar", "ref_calmar", "no1_calmar", "no3_calmar",
                                                                    "no5_calmar", "top5_logshare")], "wk1", "wk2", "wk3", "wk4", "wk5"))


if __name__ == "__main__":
    main()
