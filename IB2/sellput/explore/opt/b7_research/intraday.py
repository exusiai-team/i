"""方向 3：只做目标合约清单与缺口记录，不下载、不购数。
清单 = B4 / B4X 在 README 口径（$25k、slip 0.5、原日历）实际成交的每笔价差的两条腿 × 开仓日（15:30/15:50/15:55 三个时点）
+ 存续期内需要止盈判断的 SPY 流的持仓日。本地是否有盘中期权报价由文件扫描确认。
"""
import csv
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import baseline as B
from evaluate import OUT, gl

def main():
    off = gl.Offline()
    import strategy as S, tail
    cal = off.calendar()
    sym = {n: S.STREAMS[n].sym for n in S.STREAMS}
    spot = {s: {r["date"]: float(r["close"]) for r in off.yf_daily(s).iter_rows(named=True)} for s in ("IWM", "SPY")}
    res = {}
    rows = []
    for tier in B.TIERS:
        tr = B.replay(off, tier, "readme", 0.5, cal, spot, sym)
        _, done, _ = tail.portfolio_tail(tr, cal, gl.RISK_FRAC, 25000, spot, sym, S.tail_scen(tier), S.TAIL_CAP[tier])
        c_open, c_days = set(), set()
        for t, u in done:
            s = t.info["stream"]
            for l in t.legs:
                c_open.add((sym[s], str(t.t0), str(l.exp), l.strike, l.right))
                for d in t.dates:
                    c_days.add((sym[s], str(d), str(l.exp), l.strike, l.right))
                rows.append((tier, sym[s], s, str(t.t0), str(l.exp), l.strike, l.right, t.exit))
        res[tier] = {"filled_trades": len(done), "contracts_open_days": len(c_open), "contract_days_in_life": len(c_days),
                     "by_symbol": dict(Counter(k[0] for k in c_open)), "tp_exit_trades": sum(1 for t, u in done if t.exit == "tp")}
    root = off.root / "IB2" / "data"
    intraday = [str(p.relative_to(off.root)) for p in root.rglob("*.parquet")
                if any(k in p.name.lower() for k in ("1m", "quote", "nbbo", "minute", "5m"))]
    res["local_intraday_files"] = intraday
    res["needed_fields"] = ["contract id (sym, exp, strike, right)", "quote timestamp + timezone", "bid, ask, bid size, ask size",
                            "synchronised underlying price", "VIX / VIX3M at that time", "staleness flag"]
    res["time_points_et"] = ["15:30", "15:50", "15:55"]
    res["status"] = "BLOCKED: 无 IWM/SPY 期权盘中报价；未用股票分钟K、SPX 盘口或合成期权替代"
    OUT.mkdir(exist_ok=True)
    (OUT / "intraday_manifest.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    with (OUT / "intraday_contracts.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f); w.writerow(["tier", "sym", "stream", "open_date", "exp", "strike", "right", "exit"]); w.writerows(rows)
    print(json.dumps(res, ensure_ascii=False, indent=1))

if __name__ == "__main__":
    main()
