"""E19：不等 FWD，用 IS / OOS 证据直接拍板记录 21 留下的两题（issue #41 记录 24 第十二轮；用户 2026-10-10："不补 FWD 数据，策略考量与 FWD 无关"）。

  vx    VIX > 30 灾难停损推到 L1 / L2 / V1 / V15 / V2 / VS1（同 VS15：除 spy_fri2 外的多天流），对照原出场。
        改 strategy.STOP_BY_TIER 之后，经 exits.hook 的结果必须与 e9_stops.py acct 的 abs_vx_30（out/e9_acct[_1m]_vx.csv）逐位相同。
  mon1  VS1 / VS15 去掉 iwm_mon1_d25_w8（比例置 0，其余不变；新出场），对照现行。E14：$1M Calmar 5.19 → 5.35；E18：slip 1.0 下每 1 美元风险只剩 0.17%。
  E20 之后（issue #41 记录 28）：iq 缓存的行权价带修正后重跑；old_exit_with_mon1 = 旧出场下把 iwm_mon1 加回，复查记录 24 的两项决定。
各段从本金起步（IS / OOS / 全段），同跌 3% / 12% 用 IS 内在场仓位（e1_account.tail_is）。
输出 out/e19_decide[_1m].csv。
用法（intraday 目录）：THETADATA_TIER=value [E19_CAP=1000000] python -B e19_decide.py
"""
import os

os.environ["U_EXEC"] = "L"
import e1_account as A  # noqa: E402

import polars as pl  # noqa: E402

import exits  # noqa: E402

LS, U, W, OUT = A.LS, A.U, A.W, A.OUT
CAP = float(os.environ.get("E19_CAP", 25_000))
A.CAP = CAP
SEGS = (("IS", W.SEGMENTS["IS"]), ("OOS", W.SEGMENTS["OOS"]), ("FULL", (W.S0, W.DATA_END)))
VX_TIERS = ("L1", "L2", "V1", "V15", "V2", "VS1", "VS15")


def row_of(tier, var, spec_fn):
    hooked = LS["cur_spec"]
    LS["cur_spec"] = spec_fn
    try:
        row = dict(tier=tier, var=var, cap=CAP)
        for seg, win in SEGS:
            (eq, _d, _), _ = A.run(tier, None, win)
            c, dd = A.stats(eq)
            row |= {f"{seg}_cagr": c, f"{seg}_dd": dd, f"{seg}_calmar": c / -dd}
        row["tail3"], row["tail12"] = A.tail_is(tier, None)
        return row
    finally:
        LS["cur_spec"] = hooked


def main():
    orig = exits.original(LS)
    exits.hook(LS)
    hooked = LS["cur_spec"]

    def old(t):
        exits.apply(None)
        return orig(t)

    def no_mon1(t):
        w, *rest = hooked(t)
        return ({**w, "iwm_mon1_d25_w8": 0.0}, *rest)

    def old_mon1(t):          # E20 修数据之后复查：旧出场下把 iwm_mon1 加回（VS1 原比例 0.22，VS15 × 1.5），放回原来 spy_fri5 之后的位置
        exits.apply(None)
        w, *rest = orig(t)
        x = 0.22 * (1.5 if t == "VS15" else 1.0)
        w = dict(sum(([(k, v), ("iwm_mon1_d25_w8", x)] if k == "spy_fri5_d20_w8" else [(k, v)] for k, v in w.items()), []))
        return (w, *rest)
    rows = []
    for tier in VX_TIERS:
        rows.append(row_of(tier, "old_exit", old))
        rows.append(row_of(tier, "vix_stop", hooked))
        if tier in ("VS1", "VS15"):
            rows.append(row_of(tier, "vix_stop_no_mon1", no_mon1))
            rows.append(row_of(tier, "old_exit_with_mon1", old_mon1))
        for r in rows[-4:]:
            if r["tier"] == tier:
                print({k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()}, flush=True)
    df = pl.DataFrame(rows)
    sfx = "_1m" if CAP >= 1e6 else ""
    df.write_csv(OUT / f"e19_decide{sfx}.csv")
    ref = pl.read_csv(OUT / f"e9_acct{sfx}_vx.csv").filter(pl.col("var") == "abs_vx_30").select("tier", ref_cagr="FULL_cagr", ref_dd="FULL_dd")
    chk = df.filter(pl.col("var") == "vix_stop").join(ref, on="tier")
    chk = chk.with_columns(same=((pl.col("FULL_cagr") - pl.col("ref_cagr")).abs() < 1e-12) & ((pl.col("FULL_dd") - pl.col("ref_dd")).abs() < 1e-12))
    pl.Config.set_tbl_rows(40); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    print(df.with_columns(pl.col(pl.Float64).round(4)))
    print(chk.select("tier", "FULL_cagr", "ref_cagr", "same"))


if __name__ == "__main__":
    main()
