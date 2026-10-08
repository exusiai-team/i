"""Steps 0-1: B4 reproduction, bit-for-bit net=False, mark consistency test."""
from __future__ import annotations

import numpy as np

import r2lib as R
from r2lib import Gates, S, lib, metrics, tail, tier_defs


def main():
    d, w = tier_defs("B4")
    eq, done, cut = lib.b4()
    m = metrics(eq)
    print("B4 repro", lib.fmt(m), "cuts", cut)
    # bit-for-bit
    for basis, slip, cap in R.COND12:
        g = Gates(basis=basis)
        e1, d1, c1 = lib.run(d, w, slip, cap, g, S.tail_scen("B4"), S.TAIL_CAP["B4"])
        e2, d2, c2 = R.run_net(d, w, slip, cap, g, R.SCEN, S.TAIL_CAP["B4"], net=False)
        assert e1["equity"].to_list() == e2["equity"].to_list() and e1["util"].to_list() == e2["util"].to_list(), (basis, slip, cap)
        assert c1 == c2 and [(t.t0, u) for t, u in d1] == [(t.t0, u) for t, u in d2]
        prev = R.prev_equity(e1, cap)
        sym = {n: S.STREAMS[n].sym for n in w}
        for wd in (0, 4):
            a = tail.book_worst(d1, R.CAL, R.SPOT, sym, R.SCEN, prev, weekdays={wd})
            b = R.book_worst_net(d2, R.CAL, R.SPOT, sym, R.SCEN, prev, weekdays={wd}, net=False)
            assert a == b
        print("bit-for-bit OK", basis, slip, cap, "cuts", c1)
    # mark consistency: V[0] + ... : m0 + sum(pnl[1:]) == settlement (expiry) / close value (rule exit); pnl[0] == -slip*h0 - fee
    n = bad = nrule = 0
    maxd = 0.0
    seen = set()
    for name, dd in d.items():
        for slip in (0.5, 1.0):
            for basis in ("readme", "patched"):
                for x in R._trades_m(dd["sym"], dd["wd"], dd["H"], dd["delta"], dd["width"], dd["tp"], slip, Gates(basis=basis)):
                    key = (id(x))
                    if key in seen:
                        continue
                    seen.add(key)
                    p = x.info["p"]
                    m0 = -x.info["V"][0]
                    assert abs(x.pnl[0] - (-slip * p["h"][0] - p["fee"])) < 1e-9
                    assert abs(m0 - p["m"][0]) < 1e-12
                    tot = m0 + x.pnl[1:].sum()
                    if x.exit == "expiry":
                        ref = p["final"]
                    else:
                        k = len(x.dates) - 1
                        ref = p["m"][k] - slip * p["h"][k] - p["fee"]
                        nrule += 1
                    # also running consistency: mark at index k-1 + remaining pnl == end value
                    for k in range(1, len(x.dates)):
                        mk = -x.info["V"][k - 1]
                        assert abs(mk + x.pnl[k:].sum() - ref) < 1e-6
                    maxd = max(maxd, abs(tot - ref))
                    n += 1
                    bad += abs(tot - ref) > 1e-6
    print(f"mark consistency: {n} trades ({nrule} rule exits), mismatches {bad}, max |diff| {maxd:.2e}")
    # settlement vs intrinsic at spot close
    diffs = []
    for name, dd in d.items():
        for x in R._trades_m(dd["sym"], dd["wd"], dd["H"], dd["delta"], dd["width"], dd["tp"], 0.5, Gates()):
            if x.exit == "expiry" and x.dates[-1] in R.SPOT[dd["sym"]]:
                diffs.append(x.info["p"]["final"] - tail.unit_payoff([(l.strike, l.qty) for l in x.legs], R.SPOT[dd["sym"]][x.dates[-1]]) + 0.0)
    diffs = np.array(diffs)
    print("settle vs intrinsic@close: n", len(diffs), "max|diff|", np.abs(diffs).max(), "mean", diffs.mean(),
          "frac >0.5$", float((np.abs(diffs) > 0.5).mean()), "(final is net of fee? see value)")
    assert bad == 0


if __name__ == "__main__":
    main()
