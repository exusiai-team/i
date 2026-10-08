import pickle, numpy as np, polars as pl
import hedge as H, strategy as S, select_k as SK
rows, base = pickle.load(open("grid.pkl", "rb"))
caps = S.TAIL_CAP["B3"]
# tail check: all candidate rows within caps (grid scen), and OOG vs base
viol = 0; oog_worse = 0; oog_tot = 0; n = 0
for r in rows:
    for wd in (4, 0):
        w = r["w4"] if wd == 4 else r["w0"]
        bw = base[(r["basis"], r["slip"], r["cap"])][2][wd]
        for j in range(11):
            if w[wd if False else j] < -caps[wd][j] - 1e-9: viol += 1
        oog_tot += 1; oog_worse += w[11] < bw[11] - 1e-12
print("cap violations in grid scenarios:", viol, "| OOG worse than B3 (rows*wd):", oog_worse, "/", oog_tot)
# nominal winner + a few
df = pl.read_csv("summary.csv")
print(df.head(1))
W = df.row(0, named=True); print(W["sym"], W["m"], W["p"], W["k"])
det = [r for r in rows if (r["sym"], r["m"], r["p"], r["k"]) == (W["sym"], W["m"], W["p"], W["k"])]
pl.Config.set_tbl_rows(20); pl.Config.set_tbl_cols(20); pl.Config.set_tbl_width_chars(200)
d = pl.DataFrame([{kk: v for kk, v in r.items() if kk not in ("w4", "w0")} for r in det])
print(d.with_columns(pl.col(pl.Float64).round(3)).drop("sym", "m", "p", "k"))
# OOG and grid worst, winner vs B3, worst across 12 conditions
for wd in (4, 0):
    bw = np.min([base[(r["basis"], r["slip"], r["cap"])][2][wd] for r in det], axis=0)
    hw = np.min([r["w4" if wd == 4 else "w0"] for r in det], axis=0)
    print("wd", wd, "scen: B3 worst / hedge worst (min over 12 cond)")
    for j, sc in enumerate(SK.TAIL_SCEN + H.OOG):
        print(f"  {sc}: {bw[j]:.4f} / {hw[j]:.4f}")
# OOG summary over all candidates: fraction rows where OOG worst better/worse
import collections
c = collections.defaultdict(list)
for r in rows:
    for wd in (4, 0):
        bw = base[(r["basis"], r["slip"], r["cap"])][2][wd][11]
        c[(r["sym"], r["m"], r["p"], r["k"])].append((r["w4" if wd == 4 else "w0"][11] - bw) * 100)
for kk, v in list(c.items())[:0]: pass
best = [(kk, np.min(v), np.median(v)) for kk, v in c.items() if kk[3] == 1.14]
print("k=1.14 OOG worst delta (pp of equity; + = hedge better): min/median per candidate")
for b in best: print(b)
