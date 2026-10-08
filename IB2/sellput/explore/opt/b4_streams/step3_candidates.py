"""候选评估。冻结规则（跑前写定）：
  阶段 1：4 条新流 × 权重 {0.05,0.10,0.20}，追加在 B3 列表末尾（只用剩余预算）。
  阶段 2：阶段 1 胜者所属的流 × 3 个权重，放在列表最前（同星期几里排第一）。
  胜者规则：12 条件中 n_dual（CAGR 更高且 maxDD 更浅）最大；并列取 min ΔDD 最大（回撤恶化最小）。
  阶段 1 胜者只在阶段 1 的 12 个候选里选；总胜者在全部 15 个里按同一规则选。"""
import json, sys, time
import numpy as np, polars as pl
import lib
from lib import *
import strategy

env = Env4()
caps = strategy.TAIL_CAP["B3"]
CONDS = [(b, s, c) for b in ("readme", "patched") for s in (0.5, 1.0) for c in (25_000, 100_000, 1_000_000)]
SCEN15 = tuple((a, b, 1.5 * b) for a, b, _ in SCEN3)

def one(basis, slip, cap, add=(), first=False):
    eq, done, cut = env.run3(basis, slip, cap, 1.14, caps, add, first)
    m = env.metrics(eq)
    prev = dict(zip(env.cal, np.concatenate([[1.0], eq["equity"].to_numpy()[:-1]]) * cap))
    w3 = {wd: book_worst3(done, env.cal, env.spot, env.sym3, SCEN3, prev, {wd}) for wd in (4, 0)}
    w15 = {wd: book_worst3(done, env.cal, env.spot, env.sym3, SCEN15, prev, {wd}) for wd in (4, 0)}
    fills = {n: sum(1 for tr, u in done if tr.info["stream"] == n) for n, _ in add}
    return dict(m=m, cut=int(cut), w3=w3, w15=w15, fills=fills, ntr=len(done))

t0 = time.time()
base = {c: one(*c) for c in CONDS}
print("baseline done", round(time.time() - t0), flush=True)
offered = {}
def evaluate(name, wgt, first):
    rows = []
    for c in CONDS:
        r = one(*c, add=[(name, wgt)], first=first)
        b = base[c]
        d = {k: r["m"][k] - b["m"][k] for k in ("cagr", "dd", "REP", "IS")}
        cap_ok = all(r["w3"][wd][j] >= -caps[wd][j] - 1e-9 for wd in (4, 0) for j in range(11))
        cap15 = all(r["w15"][wd][j] >= -caps[wd][j] - 1e-9 for wd in (4, 0) for j in range(11))
        offered[(name, *c[:2])] = len(env.new_trades(name, c[0], c[1], wgt))
        rows.append(dict(name=name, w=wgt, first=first, basis=c[0], slip=c[1], cap=c[2], **{f"d_{k}": v for k, v in d.items()},
                         cagr=r["m"]["cagr"], dd=r["m"]["dd"], dual=bool(d["cagr"] > 0 and d["dd"] > 0), cut=r["cut"], cut_base=b["cut"],
                         fills=r["fills"][name], offered=offered[(name, *c[:2])], cap_ok=cap_ok, cap15_ok=cap15,
                         worst_fri=min(r["w3"][4]), worst_mon=min(r["w3"][0])))
    return rows

def summ(rows):
    d = pl.DataFrame(rows)
    return dict(name=rows[0]["name"], w=rows[0]["w"], first=rows[0]["first"], n_dual=int(d["dual"].sum()),
                med_dcagr=float(d["d_cagr"].median()) * 100, min_dcagr=float(d["d_cagr"].min()) * 100,
                med_ddd=float(d["d_dd"].median()) * 100, min_ddd=float(d["d_dd"].min()) * 100,
                med_drep=float(d["d_REP"].median()) * 100, med_dis=float(d["d_IS"].median()) * 100,
                cap_ok=bool(d["cap_ok"].all()), cap15_ok=bool(d["cap15_ok"].all()),
                fills25=int(d.filter(pl.col("cap") == 25_000)["fills"].mean()), fills25_of=int(d.filter(pl.col("cap") == 25_000)["offered"].mean()))

allrows, S = [], []
for name in NEW:
    for w in WEIGHTS:
        rows = evaluate(name, w, False); allrows += rows; S.append(summ(rows))
        print(S[-1], round(time.time() - t0), flush=True)
def rule(s): return (s["n_dual"], s["min_ddd"])
win1 = max(S, key=rule)
print("STAGE1 winner", win1, flush=True)
for w in WEIGHTS:
    rows = evaluate(win1["name"], w, True); allrows += rows; S.append(summ(rows))
    print(S[-1], flush=True)
win = max(S, key=rule)
print("OVERALL winner", win)
pl.DataFrame(allrows).write_csv(lib.OUT / "candidates_rows.csv")
pl.DataFrame(S).write_csv(lib.OUT / "candidates_summary.csv")
json.dump(dict(stage1_winner=win1, winner=win), open(lib.OUT / "winner.json", "w"), indent=1)
bt = [dict(basis=c[0], slip=c[1], cap=c[2], cagr=base[c]["m"]["cagr"], dd=base[c]["m"]["dd"], REP=base[c]["m"]["REP"], IS=base[c]["m"]["IS"], cuts=base[c]["cut"]) for c in CONDS]
pl.DataFrame(bt).write_csv(lib.OUT / "baseline_b3.csv")
