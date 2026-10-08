# b6_calmar: re-screen of all candidates by Calmar = CAGR / |maxDD|

Frozen screening rule (written before looking at results): a candidate is "Calmar-promising" if its Calmar exceeds B4's in >= 10 of the 12
conditions (capital {25k,100k,1M} x slip {0.5,1.0} x basis {readme,patched}) AND the median Calmar ratio vs B4 (same condition) >= 1.10.
Calmar uses fractions (CAGR 2.72 / 0.1716 = 15.85). B4 absolutes = `b5_sizing/out/b4_base.csv` (matches README 271.9/-17.16).

## Files
- `compile_all.py` -> `calmar_all.csv` (2,868 rows, 239 candidates x 12 conditions), `summary.csv` (rule applied in column `promising`).
- `leverage.py` -> `leverage.csv`: B4 x k (all stream weights x k), k in {0.8,...,1.5}, with B4 caps and caps=None (B4 k=1.0 reproduces b4_base).
- `inverse_b4.py`, `analyze_inv.py` -> `inverse_b4.csv`, `leverage_fine.csv` (k 0.90..1.60 step 0.05), `inverse_b4_analysis.csv`:
  the B2-era "loss -> x1.5" rule re-implemented on B4 (+ B4 caps or not) and tail checks.
- No existing dir was modified; all results are computed from existing CSVs or re-run through `b5_sizing/lib.Env` (read-only imports).

## Baselines / reconstruction
- B2-era (b2_overlap_frontier/*): absolutes in file; baseline B2 (legacy/current_equity x slip x capital = 12 conditions, no patched basis). For the vs-B4 comparison the B2-era
  rows are compared to B4 at basis=readme with the same slip/capital (B4 comparator repeated over the two sizing modes) - rough only; B4 already supersedes B2.
- b3/k_grid (B2 x k + B3 caps; baseline B2), b3x/tilt, b4_volscaled, b4_streams, b4_hedge, b4_factors (absolutes; baseline B3 = `b4_streams/out/baseline_b3.csv`).
- Delta-only files reconstructed = baseline abs + delta: b3x/alloc_scaled, b4_wing (B3), b5_dd/mon2 (B4). Verified: alloc_scaled prorata_k1.0 delta equals B2-vs-B3 delta.
- b5_fillers, b5_sizing (candidates_12 and B4xk family), b5_dd: baseline B4.
- b2_overlap tail_budget_k.csv had deltas vs B2 tail-budget at k=1.0; reconstructed with tail_budget.csv `b2_tailcap` rows.
- Nothing needed re-running except the new leverage references and the B4 inverse re-implementation. Tail-check columns for non-reran candidates are taken from their own READMEs/CSVs.

## Results
Only 4 of 239 rows pass the frozen rule: `b4x_nocaps_k1.2` (a pure-leverage reference, not a candidate) and three aliases of the B2-era inverse rule
(`ovl_inv_loss_market`, `ovl_inv_loss_total`, `tb_inv`; tb_inv is identical to inv_loss_total). Every B3/B4-era candidate has median ratio vs B4 <= 1.020.

Pure leverage (median over 12 conditions, Calmar): B4 caps k=0.8/0.9/1.0/1.1/1.2/1.3/1.5 = 12.2/13.5/15.3/13.4/11.8/10.3/8.4;
caps=None = 12.4/13.5/14.9/16.5/17.8/17.6/15.8 (k=1.25 peak 18.3 on the fine grid). With caps B4 k=1.0 is the Calmar optimum; without caps Calmar rises 15-18% at k=1.1-1.3 but
book tails blow through the fixed caps (k=1.2: Fri up to +26pp, Mon up to +30pp of equity beyond cap; OOG IWM-15/SPY-10 worst in-book Fri -108% / Mon -101% of equity vs B4 -87% / -71%).
Uncapped k=1.0 already exceeds the caps by up to 23pp (Fri) / 21pp (Mon) and has Calmar ratio 0.974 vs capped B4.
So the "Calmar gain" of uncapped leverage is bought with the tail the caps were designed to bound.

B2-era inverse rule re-run on B4 (multiplier 1.5, frozen):
- with B4 caps: Calmar ratio vs B4 median 0.81 (0/12 above; CAGR -31pp, DD 1.6pp deeper). Friday budget is already full, so the rule mostly adds risk where caps cut.
- without caps: ratio vs B4 (capped) 1.026 median (12/12 >1 but well below +10%), vs uncapped B4 x1.0 1.049; and 0.92-0.93 vs uniform-k uncapped at the SAME CAGR (only 1/12 above): the rule is no better than plain leverage.
  Tail: excess over caps up to 26pp Fri / 38pp Mon; OOG worst Fri -108%, Mon -109%.
  The B2-era 1.11 ratio vs B4 does not carry over: it was mostly B2's low starting Calmar plus uncapped leverage.
Verdict: no candidate improves B4's Calmar within its tail caps by a meaningful margin; the only Calmar gains come from removing/relaxing the tail budget.
