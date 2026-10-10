"""E18：成交价敏感度——VS15 / VS1 在 slip 0.5（现行假设）与 slip 1.0（开、平都吃满半价差 = 按买卖价成交）下的账户层与逐笔（issue #41 记录 22 第十轮，只报不判）。

L 口径的成交表（s12_resel IWM 13:30、l_spy1550 SPY 15:50，VS15 的 VIX 停损版经 exits 重建）对 slip 0.5 / 1.0 各建了一份；
成交价 = mid ∓ slip × 半价差，佣金每腿 $0.65（isim）。slip 0.5 是"挂中间价往不利方向让半个半价差"，实盘挂单拿不到时往 1.0 靠。
  账户层  每档、每个 slip、IS / OOS / FWD / 全段，各段从本金起步；同跌 3% / 12%（IS）。
  逐笔    每条流每 1 美元风险的平均收益 rr（全段已平仓），两个 slip 线性外推到 rr = 0 的 slip（收支平衡滑点，越大越经得起成交变差）。
输出 out/e18_slip[_1m].csv、out/e18_slip_streams[_1m].csv。
用法（intraday 目录）：THETADATA_TIER=value [E18_CAP=1000000] python -B e18_slip.py
"""
import os

os.environ["U_EXEC"] = "L"
import e1_account as A  # noqa: E402

import polars as pl  # noqa: E402

import exits  # noqa: E402

LS, U, W, OUT = A.LS, A.U, A.W, A.OUT
CAP = float(os.environ.get("E18_CAP", 25_000))
A.CAP = CAP
TIERS = ("VS15", "VS1")
SLIPS = (0.5, 1.0)
SEGS = (("IS", W.SEGMENTS["IS"]), ("OOS", W.SEGMENTS["OOS"]), ("FWD", W.SEGMENTS["FWD"]), ("FULL", (W.S0, W.DATA_END)))


def run(tier, slip, win):
    w, scen, caps, gates = LS["cur_spec"](tier)
    cal = LS["cal_of"](*win)
    return U.run(w, scen, caps, slip, CAP, gates=gates, cal=cal, size=U.vol_size(tier), cap_scale=U.cap_scale(tier)), cal


def main():
    exits.hook(LS)
    import u_readme as UR
    rows, srows = [], []
    for tier in TIERS:
        for slip in SLIPS:
            row = dict(tier=tier, slip=slip, cap=CAP)
            for seg, win in SEGS:
                (eq, done, sym), cal = run(tier, slip, win)
                c, dd = A.stats(eq)
                row |= {f"{seg}_cagr": c, f"{seg}_dd": dd, f"{seg}_calmar": c / -dd if dd < 0 else None}
                if seg == "FULL":
                    for tr, u in done:
                        srows.append(dict(tier=tier, slip=slip, stream=tr.info["stream"].replace("~rutw", ""), rr=tr.total / tr.risk))
                if seg == "IS":
                    import numpy as np
                    v = eq["equity"].to_numpy() * CAP
                    prev = dict(zip(cal, np.concatenate([[CAP], v[:-1]])))
                    per = [UR.book_worst(done, cal, U.spot(), sym, [(x, x) for x in (0.03, 0.12)], prev, wd) for wd in (0, 3, 4)]
                    row["tail3"], row["tail12"] = min(x[0] for x in per), min(x[1] for x in per)
            rows.append(row)
            print({k: (round(v, 4) if isinstance(v, float) else v) for k, v in row.items()}, flush=True)
    df = pl.DataFrame(rows)
    st = (pl.DataFrame(srows).group_by("tier", "stream", "slip").agg(n=pl.len(), rr=pl.col("rr").mean())
          .pivot(on="slip", index=["tier", "stream"], values=["rr", "n"]))
    a, b = st["rr_0.5"], st["rr_1.0"]
    st = st.with_columns(breakeven_slip=pl.when(a > b).then(0.5 + 0.5 * a / (a - b)).otherwise(None)).sort("tier", "stream")
    sfx = "_1m" if CAP >= 1e6 else ""
    df.write_csv(OUT / f"e18_slip{sfx}.csv")
    st.write_csv(OUT / f"e18_slip_streams{sfx}.csv")
    pl.Config.set_tbl_rows(40); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    print(df.with_columns(pl.col(pl.Float64).round(4)))
    print(st.with_columns(pl.col(pl.Float64).round(4)))


if __name__ == "__main__":
    main()
