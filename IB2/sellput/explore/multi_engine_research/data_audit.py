"""S1 数据审计（只读）：15 个日线文件的覆盖、重复、OHLC 合理性、adj/close 反推分红、异常跳点、与 NYSE 日历（SPY）对齐。

PYTHONUTF8=1 .venv/Scripts/python.exe -B IB2/sellput/explore/multi_engine_research/data_audit.py
写 out/data_audit.json、out/dividends.csv。
"""
from __future__ import annotations

import csv

import numpy as np

import common as C

TRADABLE = ("SPY", "QQQ", "IWM", "TLT", "GLD", "XLE", "XLF", "EEM", "HYG", "SMH", "SLV", "FXI")
INDEX = ("^VIX", "^VIX3M", "^IRX")


def audit(tk: str, ref_dates: set) -> dict:
    d = C.daily(tk)
    o, h, lo, c, a = (d[k].to_numpy() for k in ("open", "high", "low", "close", "adj"))
    dates = d["date"].to_list()
    res = {"rows": d.height, "first": str(dates[0]), "last": str(dates[-1]),
           "nulls": int(d.null_count().sum_horizontal().item()), "dup_dates": d.height - d["date"].n_unique(),
           "sorted": bool(d["date"].is_sorted()), "nonpositive_px": int(((o <= 0) | (c <= 0) | (lo <= 0)).sum())}
    if tk.startswith("^"):
        res["close_range"] = [float(c.min()), float(c.max())]
        return res
    res["ohlc_violations"] = int(((h + 1e-6 < np.maximum(o, c)) | (lo - 1e-6 > np.minimum(o, c))).sum())
    res["zero_volume_days"] = int((d["volume"].to_numpy() == 0).sum())
    r = a / c
    m = r[:-1] / r[1:]
    res["adj_ratio_up_jumps"] = [(str(dates[i + 1]), float(m[i])) for i in np.where(m - 1 > 1e-6)[0]][:20]
    res["adj_ratio_up_jumps_n"] = int((m - 1 > 1e-6).sum())
    divs = C.dividends(tk)
    res["dividends_n"] = len(divs)
    big = {str(k): v for k, v in divs.items() if v / c[dates.index(k) - 1] > 0.03}
    res["dividends_over_3pct"] = big
    years = {}
    for k, v in divs.items():
        years.setdefault(k.year, []).append(v / c[dates.index(k) - 1])
    res["div_yield_by_year"] = {y: [len(x), round(float(sum(x)) * 100, 3)] for y, x in sorted(years.items())}
    ret = c[1:] / c[:-1] - 1
    gap = o[1:] / c[:-1] - 1
    res["close_jumps_over_15pct"] = [(str(dates[i + 1]), round(float(ret[i]) * 100, 2)) for i in np.where(np.abs(ret) > 0.15)[0]]
    res["open_gaps_over_8pct"] = [(str(dates[i + 1]), round(float(gap[i]) * 100, 2)) for i in np.where(np.abs(gap) > 0.08)[0]]
    own = set(dates)
    span = {x for x in ref_dates if dates[0] <= x <= dates[-1]}
    res["missing_vs_spy"] = sorted(str(x) for x in span - own)[:30]
    res["missing_vs_spy_n"] = len(span - own)
    res["extra_vs_spy"] = sorted(str(x) for x in own - ref_dates)[:30]
    return res, divs


def main():
    C.block_network()
    ref = set(C.daily("SPY")["date"].to_list())
    out, rows = {"files": {}}, []
    for tk in TRADABLE + INDEX:
        x = audit(tk, ref)
        if isinstance(x, tuple):
            x, divs = x
            rows += [(tk, str(k), v) for k, v in sorted(divs.items())]
        x["sha256"] = C.sha256(C.YF / f"{tk.replace('^', '_')}.parquet")
        out["files"][tk] = x
    win = C.trading_days("IWM", C.CAL_START, C.CAL_END)
    out["window_831"] = {"days": len(win), "first": str(win[0]), "last": str(win[-1]),
                         "missing": {tk: sorted(str(d) for d in set(win) - set(C.daily(tk)["date"].to_list()))
                                     for tk in ("SPY", "QQQ", "IWM", "TLT", "GLD", "XLE")}}
    irx = C.daily("^IRX")
    out["irx_note"] = ("^IRX = 13 周国库券贴现收益率（百分数），指数不可交易；计息时须按 C0 口径换算并扣券商价差，"
                       f"区间内 min/max = {float(irx.filter(irx['date'] >= C.CAL_START)['close'].min()):.3f}/"
                       f"{float(irx.filter(irx['date'] >= C.CAL_START)['close'].max()):.3f}")
    out["limitations"] = [
        "yfinance 的 open/high/low/close 已按拆股调整、未按分红调整；没有独立的拆股事件表，拆股前的整数股按拆股后单位计。",
        "分红由 adj/close 比值反推（common.dividends），只到除息日；支付日、预扣税未建模，按除息日入账。",
        "没有借券可借量/费率/召回历史：M2 的卖空无法按计划 §4 核验。",
        "没有盘中/逐笔盘口：开盘价只是成交代理，不证明可按该价成交。",
    ]
    C.write_json(C.OUT / "data_audit.json", out)
    with (C.OUT / "dividends.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["ticker", "ex_date", "cash_per_share"])
        w.writerows(rows)
    for tk, x in out["files"].items():
        print(tk, {k: v for k, v in x.items() if k in ("rows", "first", "last", "dup_dates", "ohlc_violations", "zero_volume_days",
                                                        "adj_ratio_up_jumps_n", "dividends_n", "missing_vs_spy_n",
                                                        "close_jumps_over_15pct", "open_gaps_over_8pct", "dividends_over_3pct")})
    print("window", out["window_831"])


if __name__ == "__main__":
    main()
