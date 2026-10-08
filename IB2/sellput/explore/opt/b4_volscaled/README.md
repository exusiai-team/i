# B4: volatility-scaled tail scenarios (negative result)

Frozen before results. sigma = ATM IV (avg call/put, strike nearest F) of the expiry with T closest to 30/365 among T>=14/365,
from `_enriched/{IWM,SPY}_dte50.parquet` (sigma.py); a ~30d expiry avoids weekend-inflated short-dated IV. Mean 1-day move: IWM 1.35%, SPY 0.89%.
Shock = z * sigma * sqrt(1/252). Scenarios (z_IWM, z_SPY): sync z in {1.5,2,3,4,5,6,8}; non-sync (1.5,1),(3,2),(4.5,3),(1,3.5).
Caps = B2 worst in-book value per (Mon/Fri, scenario) over 12 conditions, rounded up to 1bp (B2 cuts = 0 asserted).
k in 1.00..1.40 step 0.02. Best-k rule: max n_dual, tie -> max min dDD. Baseline B3 = B2*1.14 + TAIL_CAP["B3"].
Equivalence: caps=None vs bt.portfolio, B2, 12 conditions: max abs diff = 0.0 (asserted).

Rerun: `cd opt/b4_volscaled && PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 POLARS_MAX_THREADS=2 ../../../../../.venv/Scripts/python.exe run.py`
Outputs: k_grid.csv (252 rows), result.json.

Results: see table in run output (summary in result.json). Best k=1.20 (n_dual 2/12), med dCAGR +12.1pp, med dDD -0.78pp (worse), min dDD -1.13pp, med dREP +9.7pp;
fixed-scenario TAIL_CAP check violated in 12/12 conditions (about 17 of 22 scenario/weekday cells per condition) for every k>=1.02; only k=1.00 passes (but dCAGR -14.9pp).

Verdict: no improvement. Returns gain over B3 comes with deeper drawdown and with book tails beyond B3's fixed caps (risk transfer).
