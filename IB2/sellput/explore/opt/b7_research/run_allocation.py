"""方向 4 初筛：整数 FIFO 与连续松弛上界的差距（松弛不可执行，只判断理论空间）。
fractional=False 必须等于基线；fractional=True 是上界。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inventory as inv
from evaluate import evaluate

if __name__ == "__main__":
    for name, frac in (("A0", False), ("A1_relax", True)):
        def portfolio(trades, cal, rf, cap, spot, sym, scen, caps, _f=frac):
            eq, done, cut, _ = inv.portfolio_exit(trades, cal, rf, cap, spot, sym, scen, caps, fractional=_f)
            return eq, done, cut
        rows, verdict = evaluate(f"alloc_{name}", lambda off: None, notes={"fractional": frac}, portfolio=portfolio)
        print(name, json.dumps({t: {k: (round(x, 4) if isinstance(x, float) else x) for k, x in d.items() if k != "trade_count_diff"} for t, d in verdict.items()}, ensure_ascii=False))
        for r in rows:
            if r["basis"] == "readme" and r["slip"] == 0.5:
                print("  ", r["tier"], r["capital"], round(r["cagr"] * 100, 1), round(r["dd"] * 100, 2), round(r["cagr"] / -r["dd"], 2))
