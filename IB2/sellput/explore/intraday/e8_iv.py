"""E8：用开仓时刻期权链的隐含波动率 / 偏斜代替"权利金厚度 cr"这个粗代理（issue #41 交接优先级 e，记录 5 反问 2）。

对象：SPY 周四 15:50 开仓（E4 的同一批开仓日、同一套记账），逐笔 rr 来自 out/e4_trades.csv（Δ0.40 / 宽 16%，现行停损与不停损两种）。
特征（全部在 15:50 那一分钟、该到期的 put 链上算，iq.Day.chain 的 iv_last；Δ 用链上的 Black-76）：
  atm   |Δ| = 0.50 处的 IV（按 |Δ| 线性插值）
  iv25  |Δ| = 0.25 处的 IV；skew = iv25 − atm（put 偏斜，越大越陡）
  vrp   atm − rv20（rv20 = 前一交易日为止 20 日 SPY 已实现波动，年化）
  cr    权利金 / 每张最大亏损（E1 的代理），对照用
检验：IS 上做单变量与联合回归 rr ~ z(x)（标准化只用 IS 均值方差），按 ISO 周聚类标准误；OOS 只报同一组系数的符号与 t，不再选。
另做 cr ~ atm + skew 的分解：cr 有多少是 IV 水平、多少是偏斜。
用法（intraday 目录，先 e4_thu6.py run）：THETADATA_TIER=value python -B e8_iv.py → out/e8_feat.csv、out/e8_reg.csv
"""
from __future__ import annotations

import numpy as np
import polars as pl

import iq
import isim as I

W = I.C.W
MI = iq.mi_of("15:50")
OUT = I.OUT


def iv_at(dl, iv, target):
    ok = np.isfinite(dl) & np.isfinite(iv) & (iv > 0)
    if ok.sum() < 3:
        return np.nan
    a, v = -dl[ok], iv[ok]
    o = np.argsort(a)
    a, v = a[o], v[o]
    if not (a[0] <= target <= a[-1]):
        return np.nan
    return float(np.interp(target, a, v))


def rv20_prev():
    d = iq.data.yf_daily("SPY").sort("date")
    r = np.diff(np.log(d["adj"].to_numpy()))
    ds = d["date"].to_list()[1:]
    out = {}
    for i in range(20, len(r)):
        out[ds[i]] = float(np.std(r[i - 20:i], ddof=1) * np.sqrt(252))      # 到前一交易日为止
    return out


def features():
    t = pl.read_csv(OUT / "e4_trades.csv", try_parse_dates=True)
    days = t.select("t0").unique().sort("t0")["t0"].to_list()
    rv = rv20_prev()
    import e4_thu6 as E4
    cal = E4.calendar()
    idx = {d: i for i, d in enumerate(cal)}
    rows = []
    for t0 in days:
        E = cal[idx[t0] + E4.H]
        day = iq.Day("SPY", t0)
        if not day.ok or E not in day.exps:
            continue
        ks, pb, pa, F0, dl = day.chain(E, MI)
        iv = day.iv_last
        atm, iv25, iv10 = iv_at(dl, iv, 0.50), iv_at(dl, iv, 0.25), iv_at(dl, iv, 0.10)
        rows.append(dict(t0=t0, atm=atm, iv25=iv25, iv10=iv10, skew=iv25 - atm, skew10=iv10 - atm, rv20=rv.get(t0),
                         vrp=atm - rv[t0] if t0 in rv else None))
    return pl.DataFrame(rows)


def ols(X, y, g):
    b = np.linalg.lstsq(X, y, rcond=None)[0]
    e = y - X @ b
    XtX = np.linalg.inv(X.T @ X)
    meat = np.zeros((X.shape[1], X.shape[1]))
    for k in np.unique(g):
        s = (X[g == k] * e[g == k, None]).sum(0)
        meat += np.outer(s, s)
    se = np.sqrt(np.diag(XtX @ meat @ XtX))
    return b, b / se


def regs(df):
    out = []
    specs = {"cr": ["cr"], "atm": ["atm"], "skew": ["skew"], "vrp": ["vrp"], "atm+skew": ["atm", "skew"],
             "vrp+skew": ["vrp", "skew"], "cr+vrp+skew": ["cr", "vrp", "skew"]}
    for rule in ("cs_2.0", "none"):
        d = df.filter((pl.col("rule") == rule) & pl.col("vrp").is_not_null() & pl.col("skew").is_not_null())
        isd = d.filter(pl.col("seg") == "IS")
        for name, xs in specs.items():
            for seg in ("IS", "OOS"):
                g = d.filter(pl.col("seg") == seg)
                if g.height < 10:
                    continue
                X = np.column_stack([np.ones(g.height)] + [(g[c].to_numpy() - isd[c].mean()) / isd[c].std() for c in xs])
                wk = np.array([x.isocalendar()[0] * 100 + x.isocalendar()[1] for x in g["t0"].to_list()])
                b, tt = ols(X, g["rr"].to_numpy(), wk)
                row = dict(rule=rule, spec=name, seg=seg, n=g.height)
                for j, c in enumerate(xs):
                    row[f"b_{c}"], row[f"t_{c}"] = b[j + 1], tt[j + 1]
                out.append(row)
    return pl.DataFrame(out, infer_schema_length=None)


if __name__ == "__main__":
    pl.Config.set_tbl_rows(80); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    f = features()
    f.write_csv(OUT / "e8_feat.csv")
    t = pl.read_csv(OUT / "e4_trades.csv", try_parse_dates=True).filter(
        (pl.col("delta") == 0.40) & (pl.col("width") == 0.16) & pl.col("rule").is_in(["cs_2.0", "none"]) & pl.col("seg").is_in(["IS", "OOS"]))
    df = t.join(f, on="t0", how="inner")
    print(f.describe())
    isd = df.filter((pl.col("seg") == "IS") & (pl.col("rule") == "none"))
    print("IS 相关：", {c: round(float(np.corrcoef(isd["cr"], isd[c].fill_null(np.nan))[0, 1]), 3) for c in ("atm", "skew", "vrp", "rv20")})
    X = np.column_stack([np.ones(isd.height), isd["atm"].to_numpy(), isd["skew"].to_numpy()])
    b = np.linalg.lstsq(X, isd["cr"].to_numpy(), rcond=None)[0]
    e = isd["cr"].to_numpy() - X @ b
    print("cr ~ atm + skew：R² =", round(1 - e.var() / isd["cr"].to_numpy().var(), 3))
    r = regs(df)
    r.write_csv(OUT / "e8_reg.csv")
    print(r.with_columns(pl.col(pl.Float64).round(3)))
