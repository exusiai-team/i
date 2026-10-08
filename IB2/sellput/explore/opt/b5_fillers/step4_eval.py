"""冻结协议：12 条件 × 候选 vs B4；B4 族 k∈{1.00..1.24} 前沿；账本尾部。写 out/rows.csv、out/summary.csv。"""
import json, sys, time
import numpy as np, polars as pl
from lib import *
import lib
env = Env5()
CAPS = strategy.TAIL_CAP["B4"]
CONDS = [(b, s, c) for b in ("readme", "patched") for s in (0.5, 1.0) for c in (25_000, 100_000, 1_000_000)]
KS = [round(1.0 + 0.04 * i, 2) for i in range(7)]
B4 = [("iwm_fri2", 0.10)]
CANDS = {   # 名称: add 列表（B3 之后依次追加）
    "spy_mon1_w4": B4 + [("spy_mon1_w4", 0.10)],
    "iwm_mon3_w4": B4 + [("iwm_mon3_w4", 0.10)],
    "spy_mon2": B4 + [("spy_mon2", 0.10)],
    "iwm_fri3_w4": B4 + [("iwm_fri3_w4", 0.10)],
    "spy_fri2_w4": B4 + [("spy_fri2_w4", 0.10)],
    "iwm_fri2_exitMon(replace)": [("iwm_fri2_exitMon", 0.10)],
    "iwm_thu2_w4": B4 + [("iwm_thu2_w4", 0.10)],
}
def worst(done, eq, cap):
    prev = dict(zip(env.cal, np.concatenate([[1.0], eq["equity"].to_numpy()[:-1]]) * cap))
    return {wd: tail.book_worst(done, env.cal, env.spot, env.sym5, strategy.TAIL_SCEN, prev, {wd}) for wd in (4, 0, 3)}
def one(c, add, kscale=1.0, need_worst=True):
    eq, done, cut = env.run5(*c, add=add, kscale=kscale)
    m = env.metrics(eq)
    w = worst(done, eq, c[2]) if need_worst else None
    fills = {}
    for t_, u in done: fills[t_.info["stream"]] = fills.get(t_.info["stream"], 0) + 1
    return dict(m=m, cut=int(cut), w=w, fills=fills)
def evaluate(cands):
    global base, fam
    t0 = time.time()
    base = {c: one(c, B4) for c in CONDS}
    fam = {c: [(k, one(c, B4, k, False)["m"]) for k in KS] for c in CONDS}
    print("base+family", round(time.time() - t0), flush=True)
    rows = []
    for name, add in cands.items():
        for c in CONDS:
            r = one(c, add); b = base[c]
            cg, dd = r["m"]["cagr"], r["m"]["dd"]
            dom = any(f["cagr"] >= cg and f["dd"] >= dd for k, f in fam[c])
            capok = all(r["w"][wd][j] >= -CAPS[wd][j] - 1e-9 for wd in (4, 0) for j in range(11))
            rows.append(dict(name=name, basis=c[0], slip=c[1], cap=c[2], cagr=cg, dd=dd, REP=r["m"]["REP"], IS=r["m"]["IS"],
                             d_cagr=cg - b["m"]["cagr"], d_dd=dd - b["m"]["dd"], d_REP=r["m"]["REP"] - b["m"]["REP"],
                             dual=bool(cg > b["m"]["cagr"] and dd > b["m"]["dd"]), dominated=bool(dom), cut=r["cut"], cut_b4=b["cut"],
                             fills=sum(v for k, v in r["fills"].items() if k == add[-1][0]), cap_ok=capok,
                             worst_fri=min(r["w"][4]), worst_mon=min(r["w"][0]), worst_thu=min(r["w"][3]), worst_thu_b4=min(b["w"][3]),
                             thu_all=json.dumps(r["w"][3]), thu_all_b4=json.dumps(b["w"][3])))
        print(name, round(time.time() - t0), flush=True)
    return rows
def summ(rows):
    out = []
    d = pl.DataFrame(rows)
    for (n,), g in d.group_by(["name"], maintain_order=True):
        out.append(dict(name=n, n_dual=int(g["dual"].sum()), n_nondom=int((~g["dominated"]).sum()),
                        med_dcagr=g["d_cagr"].median() * 100, min_dcagr=g["d_cagr"].min() * 100,
                        med_ddd=g["d_dd"].median() * 100, min_ddd=g["d_dd"].min() * 100, med_drep=g["d_REP"].median() * 100,
                        cap_ok=bool(g["cap_ok"].all()), fills25=float(g.filter(pl.col("cap") == 25000)["fills"].mean())))
    return pl.DataFrame(out)
if __name__ == "__main__":
    rows = evaluate(CANDS)
    pl.DataFrame(rows).write_csv(OUT / "rows.csv")
    s = summ(rows); s.write_csv(OUT / "summary.csv")
    pl.Config.set_tbl_width_chars(250); pl.Config.set_tbl_cols(20)
    print(s)
