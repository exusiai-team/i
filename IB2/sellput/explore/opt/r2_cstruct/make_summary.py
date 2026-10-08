import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import polars as pl
OUT = Path(__file__).resolve().parent / "out"
L = []
L.append("R2c: C structure under B4's / A's fine-grid tail caps (real cached data; scripts step1, run_part1, run_part2, sel, run_supp, sel_supp, report, tail_detail, tail_cu, compact)")
caps = json.loads((OUT / "caps_A_fine.json").read_text())
L.append("\nA's fine-grid worst book (SCEN_FINE, 34 scen, 12 conditions; = fraction of equity) -> out/caps_A_fine.json")
for wd in ("4", "0"):
    L.append(f" wd{wd} (Fri=4/Mon=0): first 12 scen (same-drop 1.0%..6.5%): " + " ".join(f"{x:.3f}" for x in caps[wd][:12]) + " ... 12% same-drop: " + f"{caps[wd][22]:.3f}")
L.append(" vs B4L caps: A Friday cap is below B4L's in all 34 scen; A Monday cap exceeds B4L's in 16/34 (deep drops >=5%: ~1.03 vs 0.71).")
L.append("\nSelection rule: dual = CAGR > ref AND DD not deeper; frontier gain = dd - interp(frontier dd at same CAGR) in pp (None if CAGR outside frontier range; counted as failure).")
L.append("Pick max dual, ties -> highest min gain (None -> failure). 'beats' needs dual>=10/12 AND gain>0 in 12/12.")
for part, ref in (("part1", "B4"), ("part2", "A")):
    s = pl.read_csv(OUT / f"selection_{part}.csv")
    for fam in s["fam"].unique(maintain_order=True):
        if fam == "Cu":
            continue
        d = s.filter(pl.col("fam") == fam)
        L.append(f"\n{fam} vs {ref}: k | dual | CAGR>ref | DDok | gain>0 | n_none | min gain | med gain | med CAGR | med DD | mean cuts")
        for r in d.iter_rows(named=True):
            mg = "  n/a" if r["min_gain"] is None else f"{r['min_gain']:5.2f}"
            md = "  n/a" if r["med_gain"] is None else f"{r['med_gain']:5.2f}"
            L.append(f"  {r['k']:.2f} | {r['dual']:2d} | {r['cagr+']:2d} | {r['dd_ok']:2d} | {r['n_gain+']:2d} | {r['n_none']:2d} | {mg} | {md} | {r['med_cagr']*100:6.1f} | {r['med_dd']*100:6.2f} | {r['cuts']:6.1f}")
L.append("\nSupplementary (not part of the pre-registered choice): CB/CB4 for k=0.70..1.08 -> out/selection_part1_ext.csv; A frontier extended to k'=2.6 -> out/selection_part2_ext.csv")
L.append("  CB k=0.98..1.10: gain>0 in 8-12/12 but CAGR is below B4 in all 12 (dual 0). Max CAGR over all k minus B4: CB -4.1..-7.0pp, CB4 -4.7..-6.8pp per condition.")
L.append("  CA / CA4 with extended frontier: k=1.02-1.08 gain>0 12/12 (min +1.6..+6.5 pp) but DD -14..-16% vs A -11.6..-11.9% (dual 0/12).")
L.append("\n" + (OUT / "headtohead_compact.txt").read_text())
n = pl.read_csv(OUT / "neighbourhood.csv")
L.append("\nNeighbourhood (40 weight draws +-10%, caps x U(0.95,1.05); slip 0.5, readme): cfg | cap | point CAGR DD | med CAGR | med DD | p10 DD | med Calmar | p10 Calmar | med REP | med REP_dd | point REP / REP_dd")
for r in n.iter_rows(named=True):
    L.append(f"  {r['cfg']:9s} ${r['capital']//1000:>4}k | {r['pt_cagr']*100:6.1f} {r['pt_dd']*100:6.2f} | {r['nb_cagr_med']*100:6.1f} | {r['nb_dd_med']*100:6.2f} | {r['nb_dd_p10']*100:6.2f} | {r['nb_calmar_med']:5.2f} | {r['nb_calmar_p10']:5.2f} | {r['nb_REP_med']*100:5.0f} | {r['nb_REPdd_med']*100:6.2f} | {r['pt_REP']*100:5.0f} / {r['pt_REP_dd']*100:6.2f}")
T = pl.read_csv(OUT / "tail_check.csv").unique(subset=["cfg", "vs", "wd"], maintain_order=True)
L.append("\nTail: worst book over 12 conditions as % equity. max_excess = max over 34 fine scen of (worst - cap), pp; h0..h4 = the five B4X historical joint drops "
         "(6.12/6.87, 4.76/3.88, 6.36/6.28, 6.44/4.22, 6.66/3.76 %)")
for r in T.iter_rows(named=True):
    L.append(f"  {r['cfg']:9s} (cap of {r['vs']:2s}) wd{r['wd']} excess {r['max_excess_fine']*100:+5.1f}pp | " + " ".join(f"{r[f'h{i}']*100:5.1f}" for i in range(5)))
L.append("  Excess is >0 only in the 1% shallow-drop scenarios (and never in A5): the cap only binds when the NEW trade has negative payoff in the scenario, so an old book / equity drawdown can sit above a small cap.")
L.append("\nUncapped Cu (C x k, no budget) tails, worst book % equity at same-drop 1/2/3/4.7/6/8/12% (cand/ref): "
         "Cu1.24 vs B4 Fri 10/9 33/27 52/44 83/73 89/80 90/83 90/86; Mon 11/8 29/27 50/46 66/63 71/67 71/69 71/71. "
         "Cu0.84 vs A Fri 7/5 22/15 35/25 56/42 61/54 61/74 61/84; Mon 7/5 20/22 34/39 45/58 48/72 48/93 48/104.")
(OUT / "summary.txt").write_text("\n".join(L))
print(len("\n".join(L)))
