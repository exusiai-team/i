import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import polars as pl
OUT = Path(__file__).resolve().parent / "out"
h = pl.read_csv(OUT / "headtohead_12.csv")
lines = []
for cand in h["cand"].unique(maintain_order=True):
    d = h.filter(pl.col("cand") == cand)
    ref = d["ref"][0]
    lines.append(f"\n{cand} vs {ref}   (cell: CAGR% DD% Calmar Sharpe | P0 DEV REP% REP_dd% worst_m% | cuts)")
    f = lambda r, s: (f"{r['cagr'+s]*100:6.1f} {r['dd'+s]*100:6.2f} {r['calmar'+s]:5.1f} {r['sharpe'+s]:4.2f} | {r['P0'+s]*100:4.0f} {r['DEV'+s]*100:4.0f} {r['REP'+s]*100:4.0f} {r['REP_dd'+s]*100:6.2f} {r['worst_m'+s]*100:6.2f}")  # noqa: E731
    for r in d.sort("basis", "slip", "capital").iter_rows(named=True):
        lines.append(f"  {r['basis'][:3]} s{r['slip']} ${r['capital']//1000:>4}k  cand {f(r,'')} | {r['cuts']:>3}   ref {f(r,'_ref')}")
    n = d.height
    lines.append(f"  counts of 12: CAGR>ref {(d['cagr']>d['cagr_ref']).sum()}, DD not deeper {(d['dd']>=d['dd_ref']-1e-12).sum()}, Calmar> {(d['calmar']>d['calmar_ref']).sum()}, "
                 f"Sharpe> {(d['sharpe']>d['sharpe_ref']).sum()}, REP cagr> {(d['REP']>d['REP_ref']).sum()}, REP_dd not deeper {(d['REP_dd']>=d['REP_dd_ref']-1e-12).sum()}")
(OUT / "headtohead_compact.txt").write_text("\n".join(lines))
print("\n".join(lines))
