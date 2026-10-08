"""G04：A/B 的亏损从哪来——逐笔最差、回撤段、以及开仓当天的状态（VIX、期限结构、IWM 涨跌、短腿离行权价几个 σ）。"""
from __future__ import annotations

import numpy as np
import polars as pl

from data import yf_daily
from final import _sig
from g_lib import STREAMS, TIERS, panel, tier

iwm = yf_daily("IWM").select("date", "close").sort("date").with_columns(
    (pl.col("close") / pl.col("close").shift(1) - 1).alias("iwm_r1"),
    (pl.col("close").log().diff().rolling_std(20) * np.sqrt(252)).alias("iwm_rv20"))
IW = {r["date"]: r for r in iwm.iter_rows(named=True)}

for name in ("A", "B"):
    eq, done = tier(name)
    rows = []
    for tr, u in done:
        n = tr.info["stream"]
        sym, wd, H, dl, w, _ = STREAMS[n]
        p = panel(sym)[(wd, H, dl, w)][tr.t0]
        s, iw = _sig()[tr.t0], IW.get(tr.t0, {})
        sd = p["iv"][0] * np.sqrt(H / 252)
        rows.append(dict(stream=n, t0=tr.t0, E=p["E"], units=u, pnl=u * tr.total, ror=tr.total / tr.risk,
                         vix=s["vix"], ts=s["ts"], vvix=s["vvix"], spx_r1=s["ret1"], iwm_r1=iw.get("iwm_r1"),
                         iwm_rv20=iw.get("iwm_rv20"), iv0=p["iv"][0], z0=np.log(p["F"][0] / p["Ks"]) / sd,
                         move=p["S"] / p["F"][0] - 1, credit_w=-(p["m"][0] + 0.5 * p["h"][0]) / ((p["Ks"] - p["Kl"]) * 100)))
    d = pl.DataFrame(rows)
    e = eq.with_columns((pl.col("equity") / pl.col("equity").cum_max() - 1).alias("dd"))
    print(f"\n===== 档位 {name}：最差 12 笔（按账户 $ 亏损）")
    with pl.Config(tbl_rows=20, tbl_width_chars=220, float_precision=3):
        print(d.sort("pnl").head(12).select("stream", "t0", "E", "ror", "pnl", "vix", "ts", "vvix", "spx_r1", "iwm_r1", "iwm_rv20", "iv0", "z0", "move", "credit_w"))
        worst_day = e.sort("dd").head(1)
        print("最大回撤谷底：", worst_day.select("date", "dd").row(0))
        # 回撤段：从前高到谷底
        v, dd = e["equity"].to_numpy(), e["dd"].to_numpy()
        i = int(np.argmin(dd)); j = int(np.argmax(v[:i + 1]))
        print("回撤段", e["date"][j], "→", e["date"][i])
        print(d.filter((pl.col("t0") >= e["date"][j]) & (pl.col("t0") <= e["date"][i])).sort("t0")
              .select("stream", "t0", "E", "ror", "pnl", "vix", "ts", "iwm_r1", "z0", "move"))
    d.write_parquet(f"out/g04_{name}.parquet")
