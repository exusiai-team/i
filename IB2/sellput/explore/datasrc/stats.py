"""No ground truth: estimate each daily-bar source's error from pairwise disagreements.

1. Discrete error rate per field (three raters): if a source is wrong w.p. e and wrong values never
   coincide, P(a != b) = ea + eb - ea*eb, so ea ~= (d_ab + d_ac - d_bc) / 2. Weekly block bootstrap CI.
   Paired test: among days where exactly one source is the odd one out, counts are Binomial(n, 1/2)
   under "equal error rates" (exact two-sided sign test).
2. Size of errors (three-cornered hat): with independent errors Var(a-b) = s_a^2 + s_b^2, so
   s_a^2 = (V_ab + V_ac - V_bc) / 2, on log-price differences in bp; mean-square and robust (MAD) versions.
3. Volume: bias = median log ratio vs the 3-source median; noise by the same hat on demeaned log volume.
SOXL also has IB: four sources, the six pairwise disagreement rates are fit by least squares.
"""

import numpy as np
import polars as pl
import tdcmp
from scipy.stats import binomtest

SRC = ["td", "yf", "fu"]
OHLC = tdcmp.OHLC
TICK = tdcmp.TICK
RNG = np.random.default_rng(0)
NB = 2000


def panel():
    rows = []
    for sym in tdcmp.SYMS:
        s = tdcmp.sources(sym)
        j = s["td"].join(s["yf"], on="date", suffix="_yf").join(s["fu"], on="date", suffix="_fu")
        if "ib" in s:
            j = j.join(s["ib"], on="date", suffix="_ib", how="left")
        rows.append(j.rename({c: f"{c}_td" for c in OHLC + ["volume"]}).with_columns(pl.lit(sym).alias("sym")))
    d = pl.concat(rows, how="diagonal")
    return d.with_columns((pl.col("date").dt.truncate("1w").cast(pl.Utf8) + pl.col("sym")).alias("blk"))


def block_boot(d, stat):
    codes = d["blk"].cast(pl.Categorical).to_physical().to_numpy()
    blocks = [np.flatnonzero(codes == k) for k in np.unique(codes)]
    est = stat(d)
    reps = np.array([stat(d[np.concatenate([blocks[i] for i in RNG.integers(0, len(blocks), len(blocks))])])
                     for _ in range(NB)])
    return est, np.percentile(reps, 2.5, axis=0), np.percentile(reps, 97.5, axis=0)


def disagree(d, c, a, b):
    return ((d[f"{c}_{a}"] - d[f"{c}_{b}"]).abs() >= TICK).mean()


def err_rates(c):
    def stat(d):
        dab, dac, dbc = disagree(d, c, "td", "yf"), disagree(d, c, "td", "fu"), disagree(d, c, "yf", "fu")
        return np.array([(dab + dac - dbc) / 2, (dab + dbc - dac) / 2, (dac + dbc - dab) / 2])
    return stat


def hat(c, robust):
    def var(x):
        x = x.drop_nulls().to_numpy()
        if robust:
            return (1.4826 * np.median(np.abs(x - np.median(x)))) ** 2
        return np.mean(x ** 2)

    def stat(d):
        lg = {s: d[f"{c}_{s}"].log() * 1e4 for s in SRC}
        v = {(a, b): var(lg[a] - lg[b]) for a, b in [("td", "yf"), ("td", "fu"), ("yf", "fu")]}
        s2 = np.array([(v["td", "yf"] + v["td", "fu"] - v["yf", "fu"]) / 2,
                       (v["td", "yf"] + v["yf", "fu"] - v["td", "fu"]) / 2,
                       (v["td", "fu"] + v["yf", "fu"] - v["td", "yf"]) / 2])
        return np.sqrt(np.clip(s2, 0, None))
    return stat


def sign_tests(d, c):
    t, y, f = (d[f"{c}_{s}"] for s in SRC)
    ty, tf, yf = (t - y).abs() < TICK, (t - f).abs() < TICK, (y - f).abs() < TICK
    odd = {"td": int((~ty & ~tf & yf).sum()), "yf": int((~ty & tf & ~yf).sum()),
           "fu": int((ty & ~tf & ~yf).sum())}
    out = []
    for a, b in [("td", "yf"), ("td", "fu"), ("yf", "fu")]:
        n = odd[a] + odd[b]
        p = binomtest(odd[a], n, 0.5).pvalue if n else 1.0
        out.append(f"{a}:{odd[a]} vs {b}:{odd[b]} p={p:.1e}")
    return odd, out


def four_source_ls(d, c):
    """SOXL only: least-squares error rates for td/yf/fu/ib from six pairwise disagreement rates."""
    s4 = ["td", "yf", "fu", "ib"]
    x = d.filter(pl.col("sym") == "SOXL").drop_nulls(f"{c}_ib")
    pairs = [(i, k) for i in range(4) for k in range(i + 1, 4)]
    A = np.zeros((6, 4))
    y = np.zeros(6)
    for r, (i, k) in enumerate(pairs):
        A[r, i] = A[r, k] = 1
        y[r] = disagree(x, c, s4[i], s4[k])
    e, *_ = np.linalg.lstsq(A, y, rcond=None)
    resid = np.abs(A @ e - y).max()
    return dict(zip(s4, np.round(e, 4))), round(float(resid), 4), x.height


def volume(d):
    lv = {s: d[f"volume_{s}"].log() for s in SRC}
    m = np.median(np.vstack([lv[s].to_numpy() for s in SRC]), axis=0)
    bias = {s: float(np.median(lv[s].to_numpy() - m)) for s in SRC}
    z = {s: lv[s].to_numpy() - m - bias[s] for s in SRC}
    v = {(a, b): np.mean((z[a] - z[b]) ** 2) for a, b in [("td", "yf"), ("td", "fu"), ("yf", "fu")]}
    s2 = {"td": (v["td", "yf"] + v["td", "fu"] - v["yf", "fu"]) / 2,
          "yf": (v["td", "yf"] + v["yf", "fu"] - v["td", "fu"]) / 2,
          "fu": (v["td", "fu"] + v["yf", "fu"] - v["td", "yf"]) / 2}
    return {s: (round(np.expm1(bias[s]) * 100, 2), round(np.sqrt(max(s2[s], 0)) * 100, 3)) for s in SRC}


def main():
    d = panel()
    # yfinance volume is all-session; compare it with Futu all-session, which is what the hat needs.
    d = d.with_columns(pl.col("volume_all").alias("volume_fu"))
    print(f"panel: {d.height} symbol-days, {d['blk'].n_unique()} week blocks, sources {SRC} (+ib on SOXL)\n")
    for c in OHLC:
        est, lo, hi = block_boot(d, err_rates(c))
        rate = "  ".join(f"{s} {e*100:5.2f}% [{a*100:.2f}, {b*100:.2f}]" for s, e, a, b in zip(SRC, est, lo, hi))
        ms, mlo, mhi = block_boot(d, hat(c, robust=False))
        rb = hat(c, robust=True)(d)
        size = "  ".join(f"{s} {m:6.2f}bp [{a:.2f}, {b:.2f}] mad {r:.2f}" for s, m, a, b, r in zip(SRC, ms, mlo, mhi, rb))
        _, tests = sign_tests(d, c)
        e4, resid, n4 = four_source_ls(d, c)
        print(f"[{c}]")
        print(f"  error rate (95% CI): {rate}")
        print(f"  error size rms (95% CI) / robust: {size}")
        print(f"  sign tests on odd-one-out days: {'; '.join(tests)}")
        print(f"  SOXL 4-source LS error rates (n={n4}, max resid {resid}): {e4}\n")
    print("[volume] (bias vs 3-source median %, noise sd %)", volume(d))
    ib = d.filter(pl.col("sym") == "SOXL").drop_nulls("volume_ib")
    r = (ib["volume_ib"] / ib["volume_yf"]).log()
    print(f"  IB vs yf on SOXL: median bias {np.expm1(r.median())*100:.1f}%, sd {r.std()*100:.1f}%")


if __name__ == "__main__":
    main()
