"""方向 4 补测：同日新单的抢额度顺序（决策当时可得：每张权利金 / 最大亏损）。FIFO（TIERS 顺序）为基线。
A2 权利金/风险 从高到低；A3 最大亏损从小到大；A4 TIERS 顺序反转。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inventory as inv
from evaluate import evaluate

ORDERS = {"A2": lambda ts: sorted(ts, key=lambda x: -(-x.cost0 / x.risk)),
          "A3": lambda ts: sorted(ts, key=lambda x: x.risk),
          "A4": lambda ts: list(reversed(ts))}

if __name__ == "__main__":
    for name in (sys.argv[1:] or ORDERS):
        def portfolio(trades, cal, rf, cap, spot, sym, scen, caps, _o=ORDERS[name]):
            eq, done, cut, _ = inv.portfolio_exit(trades, cal, rf, cap, spot, sym, scen, caps, order=_o)
            return eq, done, cut
        rows, verdict = evaluate(f"alloc_{name}", lambda off: None, notes={"order": name}, portfolio=portfolio)
        print(name, json.dumps({t: {k: (round(x, 4) if isinstance(x, float) else x) for k, x in d.items() if k != "trade_count_diff"} for t, d in verdict.items()}, ensure_ascii=False))
