# b4_factors: new factor families on B3 (diagnostic + frozen tilt)

Rerun: `PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 POLARS_MAX_THREADS=2 .venv/Scripts/python.exe IB2/sellput/explore/opt/b4_factors/diag.py`
Outputs in `out/`: trade_factors.csv, diag.csv (all buckets, incl. iwm1d/spy splits), tilt.csv, run.log.

Data: all B3 trades (k=1.14), slip 0.5, basis "readme" (982 trades; IS 664, REP 318). Return = sum(pnl)/risk per contract.
IS = t0 <= 2025-09-24. Tercile cuts from IS only, reused for REP and for the stream-group splits.
Promotion rule (fixed up front): same sign of high-low in IS and REP, |t_IS| >= 2.0, |t_REP| >= 1.0. Expected false positives
with 10 factors at |t|>=2 in IS alone: ~0.5 (plus the REP filter and same-sign condition cut it to ~0.1-0.2, but factors are correlated and trades overlap, so t is optimistic).

## Definitions (entry-day close information only)
Chain (from `_enriched/{sym}_dte50.parquet`, rows with finite iv>0 and delta; nearest |delta| within tolerance):
1. skew = IV(put nearest |d|=0.20, tol 0.08) - IV(put nearest |d|=0.50, tol 0.15), at the trade's own expiry.
2. term = ATM put IV at trade expiry - ATM put IV at first listed expiry >= (trade expiry + 5 trading days) (literal reading: 5 trading days after the trade's expiry, calendar = env.cal).
3. iv_rv = IV of the short-leg put (exact strike) / 20d realized vol (log-return std * sqrt(252)) of the underlying. Diagnostic only.
4. pc_spread = IV(0.20d put) - IV(0.20d call).
Price (yfinance daily, trade's underlying unless stated): 5. ret1 = close/prev close - 1; 6. gap = open/prev close - 1;
7. intra = close/open - 1; 8. iwm_spy_r5 = IWM 5d return - SPY 5d return; 9. corr20 = 20d rolling correlation of IWM, SPY log returns;
10. range = (high-low)/close. Missing factor (chain missing) = excluded from diagnostic, treated as middle in tilt.
Coverage: 980/982 (skew, pc), 945 (term), rest 982.

## Diagnostic: high tercile minus low tercile, per-unit-risk return (%), Welch t
| factor | IS diff | t_IS | REP diff | t_REP | promoted |
|---|---|---|---|---|---|
| skew | +1.09 | 0.89 | +1.96 | 2.16 | no |
| term | +2.64 | 2.14 | +1.39 | 1.06 | YES |
| iv_rv (diag only) | +1.17 | 0.95 | +2.59 | 1.77 | no |
| pc_spread | +1.98 | 1.62 | +3.20 | 2.72 | no |
| ret1 | -1.83 | -1.50 | +1.26 | 1.09 | no (sign flip) |
| gap | +0.75 | 0.79 | +0.94 | 0.86 | no |
| intra | -2.57 | -2.20 | -1.67 | -1.10 | YES |
| iwm_spy_r5 | -0.19 | -0.19 | +2.78 | 2.02 | no |
| corr20 | +1.07 | 0.92 | -1.00 | -1.02 | no |
| range | +0.07 | 0.07 | +1.06 | 0.79 | no |

Bucket means, n, loss probability, worst trade for every factor/segment/group are in out/diag.csv.
Caveats: REP skew/pc_spread buckets are very unbalanced under IS cuts (REP skew n = 18/60/240: a regime shift toward steeper skew), so their REP t is a
high-bucket-vs-tiny-bucket comparison; skew and pc_spread have SPY REP undefined/tiny. Trades overlap (multi-day streams), so Welch t overstates significance.
Stream splits of the two promoted factors (high-low, IS/REP, %): term IWM 1d +0.70 / +2.18, SPY +6.16 / -0.98 (SPY REP n=41); intra IWM -1.42 / -0.49, SPY -4.91 / -5.02.
The term effect is thus IS-driven by SPY and REP-driven by IWM (not one consistent mechanism); intra is more consistent in sign but the IWM-only effect is weak.
Every factor beyond the two promoted ones is reported above; 10 tested, 2 promoted (about 1-2 expected by chance given how lenient the rule is).

## Tilt on B3 (12 conditions; favourable tercile x1.25, unfavourable x0.80; skip = unfavourable x0)
Favourable = high term, low intra (IS sign). Same tail budget (TAIL_CAP B3) via tail.portfolio_tail. Medians over 12; deltas vs B3 in pp.
| factor | variant | n_dual /12 | med dCAGR | min dCAGR | med dDD | min dDD | med dREP |
|---|---|---|---|---|---|---|---|
| term | tilt | 0 | -6.95 | -19.33 | -4.76 | -4.92 | -68.09 |
| term | skip | 0 | -127.89 | -137.14 | -0.15 | -0.46 | -179.64 |
| intra | tilt | 0 | -27.94 | -30.68 | -0.38 | -0.57 | -63.94 |
| intra | skip | 0 | -95.30 | -100.74 | +2.61 | +1.70 | -151.38 |
(dDD positive = shallower drawdown. All CAGR/REP in pp of return; B3 CAGR ~245-265%, DD ~17%.) The term tilt both lowers CAGR and deepens DD (-21 vs -17%);
intra tilt cuts CAGR by ~25-30pp for about equal DD; skip variants shed too much return (intra skip makes DD shallower only by throwing away most CAGR).

## Verdict
Negative. Two of ten new factors passed the mechanical rule (term, intra); neither improves B3: 0/12 dual for tilt and skip, CAGR falls in all
conditions. The strongest REP-only signals (skew, pc_spread, iv_rv, iwm_spy_r5) fail IS or the sign test, i.e. no evidence. No change to B3 recommended.
Limits: single sample, overlapping trades, no correction for multiple testing beyond the stated expectation; term definition is one of two possible readings.
