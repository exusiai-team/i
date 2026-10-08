"""b5_sizing 主实验：A 分星期缩放 + B 定仓权益变体，12 条件 vs B4，家族前沿、bootstrap、尾部检查。写 out/。"""
import json
import sys
from pathlib import Path

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lib
import tail
from lib import gl

OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
env = lib.Env()
S = env.S
CORE_FRI = tuple(n for n in S.TIERS["B4"] if S.STREAMS[n].weekday == 4 and n != "iwm_fri2")
print("Friday core:", CORE_FRI)
CONDS = [(b, s, c) for b in lib.BASES for s in gl.SLIPS for c in gl.CAPITALS]

CANDS = {}
for k in (1.1, 1.2, 1.3, 1.5):
    CANDS[f"mon_x{k}"] = dict(mult={n: k for n in lib.MON}, hook="legacy")
for k in (1.5, 2.0, 3.0):
    CANDS[f"thu_x{k}"] = dict(mult={n: k for n in lib.THU}, hook="legacy")
for k in (0.9, 1.1):
    CANDS[f"fri_x{k}"] = dict(mult={n: k for n in CORE_FRI}, hook="legacy")
for h in ("min5", "ema10", "ddshrink", "cut20"):
    CANDS[f"size_{h}"] = dict(mult=None, hook=h)
FAM = [round(0.80 + 0.04 * i, 2) for i in range(11)]

# 家族前沿（B4 全权重 x k，legacy 定仓，B4 上限）与 B4 基线
fam = {}
for c in CONDS:
    for k in FAM:
        eq, _, _ = env.run(*c, mult={n: k for n in S.TIERS["B4"]})
        m = env.metrics(eq)
        fam[(c, k)] = (m["cagr"], m["dd"])
base = {}
for c in CONDS:
    eq, _, cut = env.run(*c)
    base[c] = env.metrics(eq)
    assert abs(base[c]["cagr"] - fam[(c, 1.0)][0]) < 1e-12

rows, curves = [], {}
for name, spec in CANDS.items():
    for c in CONDS:
        eq, done, cut = env.run(*c, mult=spec["mult"], hook=spec["hook"])
        m = env.metrics(eq)
        b = base[c]
        eff = not any(fc >= m["cagr"] and fd >= m["dd"] for (cc, k), (fc, fd) in fam.items() if cc == c)
        rows.append(dict(cand=name, basis=c[0], slip=c[1], capital=c[2], cagr=m["cagr"], dd=m["dd"], REP=m["REP"],
                         d_cagr=(m["cagr"] - b["cagr"]) * 100, d_dd=(m["dd"] - b["dd"]) * 100, d_rep=(m["REP"] - b["REP"]) * 100,
                         dual=(m["cagr"] > b["cagr"]) and (m["dd"] > b["dd"]), eff=eff, cuts=cut))
        if c[:2] == ("readme", 0.5):
            curves[(name, c[2])] = (eq, done)
df = pl.DataFrame(rows)
df.write_csv(OUT / "candidates_12.csv")
pl.DataFrame([dict(basis=c[0], slip=c[1], capital=c[2], k=k, cagr=v[0], dd=v[1]) for (c, k), v in fam.items()]).write_csv(OUT / "family.csv")
pl.DataFrame([dict(basis=c[0], slip=c[1], capital=c[2], **m) for c, m in base.items()]).write_csv(OUT / "b4_base.csv")

# bootstrap（readme / 0.5 / 25k）
eq0, done0, _ = env.run("readme", 0.5, 25_000)
bs = {}
c, d = lib.bootstrap(eq0)
bs["B4"] = (float(np.median(d)), float(np.quantile(d, .05)), float(np.median(c)))
for name in CANDS:
    c, d = lib.bootstrap(curves[(name, 25_000)][0])
    bs[name] = (float(np.median(d)), float(np.quantile(d, .05)), float(np.median(c)))

# 尾部检查（readme/0.5，三资金；相对真实上一日权益）
caps = env.caps
def worst(done, eq, cap, wd):
    prev = dict(zip(env.cal, np.concatenate([[1.0], eq["equity"].to_numpy()[:-1]]) * cap))
    return tail.book_worst(done, env.cal, env.spot, env.sym, S.TAIL_SCEN, prev, weekdays={wd})
tails = {}
for name in ["B4"] + list(CANDS):
    for cap in gl.CAPITALS:
        if name == "B4":
            eq, done, _ = env.run("readme", 0.5, cap)
        else:
            eq, done = curves[(name, cap)]
        w = {wd: worst(done, eq, cap, wd) for wd in (0, 3, 4)}
        tails[(name, cap)] = dict(
            mon_ok=all(v >= -cc - 1e-9 for v, cc in zip(w[0], caps[0])), fri_ok=all(v >= -cc - 1e-9 for v, cc in zip(w[4], caps[4])),
            mon_worst=min(w[0]), fri_worst=min(w[4]), thu_worst=min(w[3]),
            mon_maxviol=max(-v - cc for v, cc in zip(w[0], caps[0])), fri_maxviol=max(-v - cc for v, cc in zip(w[4], caps[4])))

# 汇总
summ = []
for name in CANDS:
    g = df.filter(pl.col("cand") == name)
    r = dict(cand=name, n_dual=int(g["dual"].sum()), n_eff=int(g["eff"].sum()),
             med_dcagr=g["d_cagr"].median(), min_dcagr=g["d_cagr"].min(), med_ddd=g["d_dd"].median(), min_ddd=g["d_dd"].min(),
             med_drep=g["d_rep"].median(), min_drep=g["d_rep"].min(),
             bs_dd_p50=bs[name][0], bs_dd_p5=bs[name][1],
             tail_ok=all(tails[(name, cp)]["mon_ok"] and tails[(name, cp)]["fri_ok"] for cp in gl.CAPITALS),
             thu_worst_25k=tails[(name, 25_000)]["thu_worst"], cuts_25k=int(g.filter((pl.col("basis") == "readme") & (pl.col("slip") == 0.5) & (pl.col("capital") == 25_000))["cuts"][0]))
    r["qual"] = r["n_eff"] >= 11 and (r["n_dual"] >= 8 or (r["med_ddd"] >= 0.5 and r["med_dcagr"] >= -5))
    summ.append(r)
sm = pl.DataFrame(summ)
sm.write_csv(OUT / "summary.csv")
pl.Config.set_tbl_rows(40); pl.Config.set_tbl_cols(20); pl.Config.set_tbl_width_chars(250)
print("B4 bootstrap dd p50/p5/cagr p50", [round(x * 100, 2) for x in bs["B4"]])
print("B4 tails", {cp: {k: (round(v, 4) if not isinstance(v, bool) else v) for k, v in tails[("B4", cp)].items()} for cp in gl.CAPITALS})
print(sm.with_columns([(pl.col(c) * 100).round(2) for c in ("bs_dd_p50", "bs_dd_p5", "thu_worst_25k")]).with_columns(pl.col(pl.Float64).round(2)))
json.dump({"bootstrap": bs, "tails": {f"{k[0]}|{k[1]}": v for k, v in tails.items()}}, open(OUT / "bs_tails.json", "w"), indent=1)
if sm["qual"].any():
    q = sm.filter(pl.col("qual")).sort("med_ddd", descending=True)
    print("QUALIFIERS", q["cand"].to_list())
    w = q["cand"][0]
    print(df.filter(pl.col("cand") == w).with_columns(pl.col(pl.Float64).round(4)))
else:
    print("NO QUALIFIER")
