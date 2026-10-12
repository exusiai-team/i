"""E6：榜单各档在 $1M 本金下的 IS / OOS / 全段年化、回撤、Calmar（issue #41 交接优先级 c）。

为什么：$25k 下整数张向下取整，SPY 大合约（周四流一张占权益 14%–27%）被动缩小敞口，回撤看起来更浅（记录 6：VS15 全段 −13.1% 对 $1M −17.5%）。
$1M 下取整几乎不起作用，代表策略本身；$25k 代表现在的账户。两者都报，排名仍按 s26 的分数。
口径同 s26_spec.seg_row（唯一口径 L、slip 0.5、各段重新起步），只把本金换成 CAPS 里的值；同一次运行里同时跑 $25k，便于和入库的 s26_spec.csv 对照。
用法（intraday 目录，先 U_EXEC=L s15_lbasis.py）：THETADATA_TIER=value python -B e6_cap1m.py → out/e6_cap1m.csv
"""
import os

os.environ["U_EXEC"] = "L"
import s26_spec as S26  # noqa: E402

import polars as pl  # noqa: E402

LS, W, OUT = S26.LS, S26.W, S26.OUT
CAPS = (25_000, 1_000_000)
SEGS = {"IS": W.SEGMENTS["IS"], "OOS": W.SEGMENTS["OOS"], "FULL": (W.S0, W.DATA_END)}

if __name__ == "__main__":
    labels = pl.read_csv(OUT / "s26_spec.csv")["label"].to_list()
    rows = []
    for t in labels:
        for cap in CAPS:
            row = dict(label=t, capital=cap)
            for s, win in SEGS.items():
                r = LS["eval_job"]((t, s, t, win, 0.5, cap))
                row |= {f"{s}_cagr": r["cagr"], f"{s}_dd": r["dd"], f"{s}_calmar": r["cagr"] / -r["dd"], f"{s}_n": r["n"]}
            rows.append(row)
            print({k: (round(v, 4) if isinstance(v, float) else v) for k, v in row.items()}, flush=True)
    df = pl.DataFrame(rows)
    df.write_csv(OUT / "e6_cap1m.csv")
    pl.Config.set_tbl_rows(60); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    print(df.select("label", "capital", *[pl.col(c).round(3) for c in df.columns if c.endswith(("cagr", "dd", "calmar"))]))
