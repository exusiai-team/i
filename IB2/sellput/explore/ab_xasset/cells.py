"""面板 → 逐笔表 out/trades.parquet：每笔的每 1 美元风险收益（ror）与三道门槛的标记。

口径与 opt/g_lib.to_trade 相同：开仓 = 中间价往对手方让 slip × 半价差（slip 0.5），开仓佣金 $0.65/张/腿，
持有到期按结算价内在价值（不收平仓佣金）；止盈在收盘按 mid − slip × 半价差 检查，平仓再收佣金。
ror = 这一笔的损益 / 每组最大亏损（宽度 − 净权利金）。

门槛标记（不在这里过滤，分析时再选）：
  vix_ok   开仓当天收盘 VIX ≤ 30
  ts_ok    周五开仓时 VIX / VIX3M < 1（其余星期恒为真）
  fomc_ok  h ≥ 2 时持有期 (t0, E] 内没有 FOMC 决议日
  earn_ok  个股：t0 ≤ 财报日 ≤ E 的单剔除（ETF 恒为真）
"""
from __future__ import annotations

import numpy as np
import polars as pl

import common as C
import panel_io
from g_lib import to_trade, tp_rule

TPS = (0.3, 0.5)


def rows(sym: str):
    sg, fomc, earn = C.sig(), C.fomc_days(), C.earnings().get(sym, [])
    for p in panel_io.rows(C.OUT / f"panel_{sym}.pkl"):
        t0, E = p["t0"], p["E"]
        if t0 > C.END:
            continue
        cost0 = p["m"][0] + 0.5 * p["h"][0]
        if cost0 >= 0:
            continue
        W = (p["Ks"] - p["Kl"]) * 100
        risk = W + cost0
        s = sg.get(t0) or {}
        vix, ts = s.get("vix"), s.get("ts")
        F0, iv0 = p["F"][0], p["iv"][0]
        T = max((E - t0).days, 0.5) / 365
        r = dict(sym=sym, group=C.GROUP[sym], t0=t0, E=E, wd=p["wd"], H=p["H"], delta=p["delta"], width=p["width"],
                 seg=C.seg(t0), risk=risk, credit_w=-cost0 / W, half_spread=p["h"][0] / -cost0,
                 ror=(p["final"] - cost0 - p["fee"]) / risk,
                 ret=p["S"] / F0 - 1 if np.isfinite(F0) else np.nan,
                 otm=np.log(F0 / p["Ks"]) if np.isfinite(F0) else np.nan,
                 wsig=(W / 100 / F0) / (iv0 * np.sqrt(T)) if np.isfinite(F0) and np.isfinite(iv0) and iv0 > 0 else np.nan,
                 iv=iv0, vix=vix, ts=ts,
                 vix_ok=vix is not None and vix <= S_VIX,
                 ts_ok=p["wd"] != 4 or (ts is not None and ts < S_TS),
                 fomc_ok=p["H"] < 2 or not any(t0 < d <= E for d in fomc),
                 earn_ok=not any(t0 <= d <= E for d in earn))
        for tp in TPS:
            r[f"ror_tp{int(tp * 100)}"] = (to_trade(p, tp_rule(tp), 0.5).total / risk) if p["H"] >= 2 else r["ror"]
        yield r


S_VIX, S_TS = C.S.VIX_MAX, C.S.TS_MAX


def main(syms):
    out = C.OUT / "trades.parquet"
    old = pl.read_parquet(out).filter(~pl.col("sym").is_in(syms)) if out.exists() else None
    new = pl.DataFrame([r for s in syms for r in rows(s)], infer_schema_length=None)
    df = new if old is None else pl.concat([old, new], how="diagonal_relaxed")
    df = df.with_columns(gate_ok=pl.col("vix_ok") & pl.col("ts_ok") & pl.col("fomc_ok") & pl.col("earn_ok"))
    df.sort("sym", "wd", "H", "delta", "width", "t0").write_parquet(out)
    print(df.group_by("sym").len().sort("sym"))


if __name__ == "__main__":
    import sys
    main(sys.argv[1:] or [s for s in C.UNIVERSE if any((C.OUT / f"panel_{s}{x}").exists() for x in (".pkl", ".parquet"))])
