"""方向 2 补测：退出规则推广到全部多日流（iwm_fri2、spy_thu6/fri5/thu8）、任意开仓日；加 E5 替换规则。
G1 = E1 监测（全流）；G2/G3 = E2/E3 推广；G4 = E4 推广；G6 = 诊断（不限剩余可赚）；G5 = 替换：候选剩余可赚 ≤50% 权利金，且平掉它能让今天的新单多成交（试排张数增加）。
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 .venv/Scripts/python.exe -B IB2/sellput/explore/opt/b7_research/run_inventory2.py [G1 ...]
"""
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inventory as inv
from evaluate import evaluate

LOG: list = []
EXITS: list = []
STREAMS = ("iwm_fri2", "spy_thu6", "spy_fri5", "spy_thu8")


def ratio_of(tr, P, j):
    return -P["mark"][j] / -tr.cost0


def thin(x, need_binding):
    def policy(ctx):
        out = set()
        for i, tr, u, P, j in ctx["cands"]:
            r = ratio_of(tr, P, j)
            LOG.append((ctx["t"].weekday(), tr.info["stream"], r, ctx["binding"]))
            if r <= x and (ctx["binding"] or not need_binding):
                out.add(i)
        return out
    return policy


def replace_rule(ctx, limit=0.5):
    out, base = set(), ctx["trial"](set())
    for i, tr, u, P, j in sorted(ctx["cands"], key=lambda c: ratio_of(c[1], c[3], c[4])):
        r = ratio_of(tr, P, j)
        LOG.append((ctx["t"].weekday(), tr.info["stream"], r, ctx["binding"]))
        if r > limit or not ctx["binding"]:
            continue
        c, units = ctx["trial"](out | {i})
        if units > base[1] + 1e-9:
            out.add(i)
            base = (c, units)
    return out


POLICIES = {"G1": thin(-1.0, False), "G2": thin(0.15, True), "G3": thin(0.30, True), "G4": thin(0.15, False), "G5": replace_rule,
            "G6": lambda ctx: replace_rule(ctx, 1e9)}      # 诊断：不限剩余可赚，只要能让新单多成交就平（超出 4 个预注册变体，不参与晋级）


def main(names):
    for name in names:
        pol = POLICIES[name]
        LOG.clear(); EXITS.clear()

        def portfolio(trades, cal, rf, cap, spot, sym, scen, caps, slip=0.5, _p=pol):
            eq, done, cut, ex = inv.portfolio_exit(trades, cal, rf, cap, spot, sym, scen, caps, policy=_p, slip=slip)
            EXITS.append(ex)
            return eq, done, cut

        rows, verdict = evaluate(f"inv2_{name}", lambda off: setattr(off, "gen_trades_cached", inv.provider(off, STREAMS)),
                                 notes={"policy": name}, portfolio=portfolio, portfolio_kw=lambda slip: {"slip": slip})
        print(name, json.dumps({t: {k: (round(x, 4) if isinstance(x, float) else x) for k, x in d.items()
                                    if k != "trade_count_diff"} for t, d in verdict.items()}, ensure_ascii=False))
        print("  exits/condition", EXITS[:12], "..." , "sum", sum(EXITS))
        if name == "G1":
            g = defaultdict(list)
            for wd, st, r, b in LOG:
                g[(wd, st)].append((r, b))
            for k, v in sorted(g.items()):
                print("  ", k, "n", len(v), "binding", round(sum(b for _, b in v) / len(v), 3), "thin<=15%", round(sum(r <= .15 for r, _ in v) / len(v), 3),
                      "thin<=30%&bind", round(sum(r <= .3 and b for r, b in v) / len(v), 3))


if __name__ == "__main__":
    main(sys.argv[1:] or list(POLICIES))
