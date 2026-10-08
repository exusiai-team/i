"""G19：alpha 漏在哪——A 的每一笔把"短腿毛权利金"拆成：长腿保险、开仓滑点（slip 0.5）、佣金、到期赔付、净利。
全部来自真实 EOD 盘口（开仓日两腿的 bid / ask / mid）与结算价。按流汇总，单位：美元 / 张价差，和占毛权利金的比例。"""
from __future__ import annotations

import numpy as np
import polars as pl

from books import book
from g08_richness import ts_ok
from g_lib import STREAMS, panel, vix_ok
from strategy import STREAMS as S2, fomc_ok

rows = []
for name in ("iwm_fri1", "iwm_mon1", "iwm_mon2"):
    sym, wd, H, dl, w, tp = STREAMS[name]
    b = book(sym, 50)
    for t0, p in panel(sym)[(wd, H, dl, w)].items():
        if not vix_ok(t0) or (wd == 4 and not ts_ok(t0, p)) or not fomc_ok(S2[name], t0, p["E"]):
            continue
        day = b.by_date[t0]
        leg = lambda k: day.filter((day["expiration"] == p["E"]) & (day["right"] == "P") & (day["strike"] == k)).row(0, named=True)
        s, l = leg(p["Ks"]), leg(p["Kl"])
        gross = s["mid"] * 100
        ins = l["mid"] * 100
        slip = 0.5 * ((s["ask"] - s["bid"]) + (l["ask"] - l["bid"])) / 2 * 100
        fee = p["fee"]
        payout = -p["final"]                     # 到期赔付（≥ 0）
        net = gross - ins - slip - fee - payout
        rows.append(dict(stream=name, t0=t0, gross=gross, ins=ins, slip=slip, fee=fee, payout=payout, net=net,
                         s_hs=(s["ask"] - s["bid"]) / 2 * 100, l_ask=l["ask"] * 100, l_bid=l["bid"] * 100))
d = pl.DataFrame(rows)
d.write_parquet("out/g19_leak.parquet")
with pl.Config(tbl_width_chars=200, float_precision=2):
    agg = d.group_by("stream").agg(pl.len().alias("笔"), *[pl.col(c).mean() for c in ("gross", "ins", "slip", "fee", "payout", "net")],
                                   (pl.col("l_bid") == 0).mean().alias("长腿 bid=0 比例"), pl.col("l_ask").median().alias("长腿 ask 中位"))
    print("== 每张价差平均（美元）")
    print(agg.sort("stream"))
    print("\n== 占短腿毛权利金的比例")
    print(agg.select("stream", *[(pl.col(c) / pl.col("gross")).alias(c) for c in ("ins", "slip", "fee", "payout", "net")]).sort("stream"))
