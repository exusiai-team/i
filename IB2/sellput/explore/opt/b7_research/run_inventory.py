"""方向 2 入口：E0（policy=None，必须等于基线）、E1–E4。
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 .venv/Scripts/python.exe -B IB2/sellput/explore/opt/b7_research/run_inventory.py [E1 ...]
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inventory as inv
from evaluate import evaluate

LOG: list = []
EXITS: list = []


def thin_policy(x, need_binding, monday_only=True):
    def policy(ctx):
        if monday_only and ctx["t"].weekday() != 0:
            return set()
        out = set()
        for i, tr, u, P, j in ctx["cands"]:
            ratio = -P["mark"][j] / -tr.cost0                 # 剩余可赚 / 开仓权利金
            LOG.append((str(ctx["t"]), ratio, ctx["binding"]))
            if ratio <= x and (ctx["binding"] or not need_binding):
                out.add(i)
        return out
    return policy


POLICIES = {"E0": None, "E1": thin_policy(-1.0, False), "E2": thin_policy(0.15, True),
            "E3": thin_policy(0.30, True), "E4": thin_policy(0.15, False)}


def main(names):
    for name in names:
        pol = POLICIES[name]
        LOG.clear(); EXITS.clear()

        def portfolio(trades, cal, rf, cap, spot, sym, scen, caps, slip=0.5, _p=pol):
            eq, done, cut, ex = inv.portfolio_exit(trades, cal, rf, cap, spot, sym, scen, caps, policy=_p, slip=slip)
            EXITS.append(ex)
            return eq, done, cut

        rows, verdict = evaluate(f"inv_{name}", lambda off: setattr(off, "gen_trades_cached", inv.provider(off)),
                                 notes={"policy": name}, portfolio=portfolio, portfolio_kw=lambda slip: {"slip": slip})
        print(name, json.dumps({t: {k: (round(x, 4) if isinstance(x, float) else x) for k, x in d.items()
                                    if k != "trade_count_diff"} for t, d in verdict.items()}, ensure_ascii=False))
        print("  exits per condition", EXITS, "log", len(LOG))
    return


if __name__ == "__main__":
    main(sys.argv[1:] or list(POLICIES))
