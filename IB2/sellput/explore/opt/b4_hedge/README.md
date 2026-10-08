# b4_hedge: Friday deep-OTM protective puts to relax the B3 tail budget

Verdict: NEGATIVE. 0 of 48 candidates (sym x m x p x k) beat B3 on CAGR and maxDD in any of the 12 conditions (n_dual = 0 for all).
Nominal winner by the pre-stated rule (max n_dual, tie -> max min dDD): SPY m=0.07 p=0.001 k=1.14, which is still -10..-14pp CAGR and -0.05..-0.6pp DD vs B3.

## Definitions
- hedge.py: hedge trade per Friday having an iwm_fri1_w4 trade (same expiry = Monday). Put strike nearest F*(1-m) from _enriched/{sym}_dte50.parquet.
  entry = mid + slip*(ask-bid)/2; pnl = [(mid-entry)*100-0.65, (intrinsic-mid)*100 - 0.65*(ITM)]; intrinsic uses yfinance close (same as books.settle_prices). risk = entry*100+0.65. Skip if no quote / bid=ask=0 (never happened: 144 of 144 Fridays used in every basis/slip/sym/m).
- Hedge is first in each Friday's order list; contracts = floor(p*equity/(entry*100)); risk counts in max_util at premium only.
- portfolio_h = copy of tail.portfolio_tail plus the hedge branch. equiv.py: with no hedge, max abs equity diff = 0 (and identical cut counts) at 3 capitals x 2 slips, readme.
- Delta sign convention: dDD = dd_cand - dd_B3 (positive = shallower).

## Rerun (env PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 POLARS_MAX_THREADS=2, cwd b4_hedge, ~30 s each)
python equiv.py; python run.py (writes grid.csv, grid.pkl, summary.csv); python post.py; python viol.py; python delta.py

## Results
See summary.csv (48 rows) and grid.csv (576 rows). Premium spent is ~4.06%/yr of equity per 0.001 of p (8.1% at 0.002, 16.3% at 0.004) and hedge P&L = -premium
(no hedge ever finished ITM in the 144 Fridays; best per-contract outcome -$1.4 = fees). Cuts avoided: only ~3-5 of ~115 at k=1.14 (negative at k>1.14 because B3 cuts grow with k).
Fridays' tail: hedge lowers worst Fri value at (10%,10%) -0.859 -> -0.807, (12%,12%) -0.862 -> -0.768 and OOG (15%,10%) -0.867 -> -0.825 (winner, worst over 12 conditions); Monday and <=8% scenarios unchanged or marginally worse (-0.0007..-0.002).
Caveat: 37 of 6,912 (row x weekday x scenario) grid checks violate the cap, all Monday scenario (1%,3%), max 1.2pp of equity; caused by the existing book vs. equity fallen because of hedge cost (budget is not re-enforced on existing positions), B3 baseline has 0.
