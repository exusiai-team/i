"""E1：权利金厚度（权利金 / 每张最大亏损）能不能预测单位风险收益——逐笔检验（issue #41 的探索轮）。

对象：VS15 六条流在完整 L 执行下的全部候选成交（R3.build + 到期处理，组合定仓之前，每个可开日一笔，与仓位无关）。
  cr  = 开仓净权利金 / 每张最大亏损（开仓时已知，实盘 plan.py 下单前就有）
  rr  = 每张总盈亏 / 每张最大亏损
  rv  = 开仓日前一交易日为止的 rv20（V 系定仓同一个输入）
分段：IS 定每条流的 cr 三分位阈值，原样用到 OOS（OOS 只看一次）；另做每条流内 rr ~ cr_z + rv_z 的回归，看 cr 在控制波动后是否还有信息。
用法（intraday 目录）：THETADATA_TIER=value python -B e1_richness.py → out/e1_trades.csv、out/e1_tercile.csv、out/e1_reg.csv
"""
import os

os.environ["U_EXEC"] = "L"
import s15_lbasis as B  # noqa: E402

import numpy as np  # noqa: E402
import polars as pl  # noqa: E402

LS, U = B.LS, B.U
C = LS["C"]
W = C.W
OUT = B.iq.HERE / "out"
TIER = "VS15"


def trades(tier=TIER, slip=0.5):
    lib = U.TR._lib()
    w, *_ = LS["cur_spec"](tier)
    tr, sym = U.R3.build(dict(w), slip, lib.Gates(basis="patched"), True)
    tr = U.ER.adjust(tr, sym, slip, U.EXPIRY)
    rv = U.rv_prev()
    rows = [dict(t0=x.t0, stream=x.info["stream"].replace("~rutw", ""), rutw="~rutw" in x.info["stream"], cr=-x.cost0 / x.risk,
                 rr=x.total / x.risk, rv=rv.get(x.t0), exit=x.exit) for x in tr if x.t0 <= W.LAST_OPEN]
    df = pl.DataFrame(rows).with_columns(
        seg=pl.when(pl.col("t0") <= W.IS_END).then(pl.lit("IS")).when(pl.col("t0") <= W.SEGMENTS["OOS"][1]).then(pl.lit("OOS"))
        .otherwise(pl.lit("FWD")))
    return df


def terciles(df):
    q = df.filter(pl.col("seg") == "IS").group_by("stream").agg(q1=pl.col("cr").quantile(1 / 3), q2=pl.col("cr").quantile(2 / 3))
    d = df.join(q, on="stream").with_columns(
        bin=pl.when(pl.col("cr") <= pl.col("q1")).then(pl.lit("1薄")).when(pl.col("cr") <= pl.col("q2")).then(pl.lit("2中"))
        .otherwise(pl.lit("3厚")))
    return (d.filter(pl.col("seg") != "FWD").group_by("stream", "seg", "bin")
            .agg(n=pl.len(), cr=pl.col("cr").mean(), rr=pl.col("rr").mean(), se=pl.col("rr").std() / pl.len().sqrt(),
                 p05=pl.col("rr").quantile(0.05), win=(pl.col("rr") > 0).mean())
            .sort("stream", "seg", "bin"))


def reg(df):
    out = []
    for (s, seg), g in df.filter(pl.col("rv").is_not_null() & (pl.col("seg") != "FWD")).group_by("stream", "seg"):
        if g.height < 20:
            continue
        isg = df.filter((pl.col("stream") == s) & (pl.col("seg") == "IS") & pl.col("rv").is_not_null())
        z = lambda c: (g[c].to_numpy() - isg[c].mean()) / isg[c].std()   # noqa: E731  标准化只用 IS 的均值方差
        X = np.column_stack([np.ones(g.height), z("cr"), z("rv")])
        y = g["rr"].to_numpy()
        b, *_ = np.linalg.lstsq(X, y, rcond=None)
        e = y - X @ b
        cov = np.linalg.inv(X.T @ X) * (e @ e) / (len(y) - 3)
        t = b / np.sqrt(np.diag(cov))
        out.append(dict(stream=s, seg=seg, n=g.height, b_cr=b[1], t_cr=t[1], b_rv=b[2], t_rv=t[2],
                        corr_cr_rv=float(np.corrcoef(g["cr"], g["rv"])[0, 1])))
    return pl.DataFrame(out).sort("stream", "seg")


if __name__ == "__main__":
    pl.Config.set_tbl_rows(80); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    df = trades()
    df.write_csv(OUT / "e1_trades.csv")
    print(df.group_by("stream", "seg").len().sort("stream", "seg"))
    t = terciles(df)
    t.write_csv(OUT / "e1_tercile.csv")
    print(t.with_columns(pl.col("cr", "rr", "se", "p05", "win").round(4)))
    r = reg(df)
    r.write_csv(OUT / "e1_reg.csv")
    print(r.with_columns(pl.col("b_cr", "t_cr", "b_rv", "t_rv", "corr_cr_rv").round(3)))
