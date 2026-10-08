"""B4 time-robustness diagnostics (read-only, real backtest P&L + real IWM stats only)."""
import datetime as dt
import numpy as np, polars as pl
from scipy.optimize import minimize
from lib import b4, metrics, CAL, OFF, OUT

OUT.mkdir(exist_ok=True)
log = open(OUT / "time_report.txt", "w", encoding="utf-8")


def P(*a):
    s = " ".join(str(x) for x in a)
    print(s)
    log.write(s + "\n")
    log.flush()


def own(eq):
    d = eq["date"].to_list()
    v = eq["equity"].to_numpy()
    yrs = (d[-1] - d[0]).days / 365.25
    return (v[-1] ** (1 / yrs) - 1 if v[-1] > 0 else -1.0), (v / np.maximum.accumulate(v) - 1).min(), v[-1]


def mdd(v):
    return (v / np.maximum.accumulate(v) - 1).min()


eq0, done0, _ = b4()
dates = eq0["date"].to_list()
V = eq0["equity"].to_numpy()
m0 = metrics(eq0)
P("ref own", own(eq0), "metrics", m0["cagr"], m0["dd"], "fills", len(done0))

# ---------------- 1. start-date sweep
rows = []
starts = []
y, m = 2023, 6
while (y, m) <= (2025, 9):
    starts.append(next(i for i, c in enumerate(CAL) if c.year == y and c.month == m))
    m += 1
    if m == 13:
        y, m = y + 1, 1
for cap in (25_000, 1_000_000):
    for i in starts:
        eq, done, _ = b4(0.5, cap, cal=CAL[i:])
        c, d, fin = own(eq)
        rows.append(dict(capital=cap, start=CAL[i], cagr=c, dd=d, calmar=c / -d if d < 0 else float("inf"), final=fin, nfill=len(done)))
sw = pl.DataFrame(rows)
sw.write_csv(OUT / "time_startsweep.csv")
for cap in (25_000, 1_000_000):
    s = sw.filter(pl.col("capital") == cap)
    P(f"[1] cap {cap}: n={s.height} CAGR min/med/max {s['cagr'].min():.1%}/{s['cagr'].median():.1%}/{s['cagr'].max():.1%} | "
      f"DD worst/med/best {s['dd'].min():.2%}/{s['dd'].median():.2%}/{s['dd'].max():.2%} | "
      f"Calmar min/med {s['calmar'].min():.1f}/{s['calmar'].median():.1f}")
    w = s.sort("cagr").row(0, named=True)
    w2 = s.sort("dd").row(0, named=True)
    P(f"    worst-CAGR start {w['start']} cagr {w['cagr']:.1%} dd {w['dd']:.2%}; worst-DD start {w2['start']} dd {w2['dd']:.2%}")

# ---------------- 2. rolling windows
roll = []
D = np.array(dates, dtype="datetime64[D]")


def addmonths(d, n):
    mm = d.month - 1 + n
    return dt.date(d.year + mm // 12, mm % 12 + 1, min(d.day, 28))


for L in (6, 12):
    t = dates[0]
    while True:
        e = addmonths(t, L)
        if e > dates[-1]:
            break
        i0 = int(np.searchsorted(D, np.datetime64(t), side="left"))
        i1 = int(np.searchsorted(D, np.datetime64(e), side="right")) - 1
        seg = V[i0:i1 + 1]
        roll.append(dict(L=L, start=t, end=dates[i1], ret=seg[-1] / seg[0] - 1, dd=mdd(seg)))
        t += dt.timedelta(days=7)
rl = pl.DataFrame(roll)
rl.write_csv(OUT / "time_rolling.csv")
for L in (6, 12):
    r = rl.filter(pl.col("L") == L)
    wr = r.sort("ret").row(0, named=True)
    wd = r.sort("dd").row(0, named=True)
    P(f"[2] {L}m windows n={r.height}: worst ret {wr['ret']:.1%} ({wr['start']}..{wr['end']}), worst dd {wd['dd']:.2%} ({wd['start']}), "
      f"median ret {r['ret'].median():.1%}, frac<0 {(r['ret'] < 0).mean():.1%}, frac<20% {(r['ret'] < 0.2).mean():.1%}")

# ---------------- 3. calendar quarters
q = []
qs = sorted({(d.year, (d.month - 1) // 3) for d in dates})
prev_level = V[0]
for (yy, qq) in qs:
    idx = [i for i, d in enumerate(dates) if (d.year, (d.month - 1) // 3) == (yy, qq)]
    seg = np.concatenate([[prev_level], V[idx]])
    q.append(dict(q=f"{yy}Q{qq + 1}", ret=seg[-1] / seg[0] - 1, dd=mdd(seg), neg=bool(seg[-1] < seg[0]),
                  partial=bool(idx[0] == 0 or idx[-1] == len(dates) - 1)))
    prev_level = V[idx[-1]]
qd = pl.DataFrame(q)
qd.write_csv(OUT / "time_quarters.csv")
P("[3] quarters:", "; ".join(f"{r['q']} {r['ret']:+.1%}/{r['dd']:.1%}{'*NEG' if r['neg'] else ''}{'(p)' if r['partial'] else ''}" for r in q))
P(f"    negative quarters: {int(qd['neg'].sum())} of {qd.height}")

# ---------------- 4. drift-tilted bootstrap
iw = OFF.yf_daily("IWM").sort("date")
col = "adj"
idates = iw["date"].to_list()
ic = iw[col].to_numpy()
P("   IWM column used:", col)
pos = {d: i for i, d in enumerate(idates)}


def wk_stats(lo, hi):
    wk, mw = [], []
    for i in range(1, len(idates)):
        d = idates[i]
        if not (lo <= d <= hi):
            continue
        p = idates[i - 1]
        if p.weekday() == 4 and (d - p).days == 3:
            wk.append(ic[i] / ic[i - 1] - 1)
        if d.weekday() == 0:
            w = d + dt.timedelta(days=2)
            if w in pos:
                mw.append(ic[pos[w]] / ic[i] - 1)
    return np.mean(wk), len(wk), np.mean(mw), len(mw)


A = wk_stats(dt.date(2000, 6, 1), dt.date(2023, 5, 31))
B = wk_stats(dates[0], dates[-1])
P(f"[4a] 2000-06..2023-05: Fri->Mon {A[0]:.4%} (n={A[1]}), Mon->Wed {A[2]:.4%} (n={A[3]})")
P(f"     sample          : Fri->Mon {B[0]:.4%} (n={B[1]}), Mon->Wed {B[2]:.4%} (n={B[3]})")

e = eq0.with_columns(pl.col("date").dt.strftime("%G-%V").alias("wk"))
wks = e["wk"].to_list()[1:]
dd_ = V[1:] / V[:-1] - 1
blocks, order = {}, []
for w, x in zip(wks, dd_):
    if w not in blocks:
        blocks[w] = []
        order.append(w)
    blocks[w].append(x)
Bk = [np.array(blocks[w]) for w in order]
k = len(Bk)
yrs = (dates[-1] - dates[0]).days / 365.25
byw = {}
for i, d in enumerate(idates):
    byw.setdefault(d.strftime("%G-%V"), []).append(i)


def week_feats(w):
    ii = byw[w]
    i0 = ii[0]
    wk = ic[i0] / ic[i0 - 1] - 1 if i0 > 0 else 0.0
    wed = [i for i in ii if idates[i].weekday() <= 2]
    mw = ic[wed[-1]] / ic[wed[0]] - 1 if len(wed) > 1 else 0.0
    return wk, mw


F = np.array([week_feats(w) for w in order])
wk_i, mw_i = F[:, 0], F[:, 1]
brets = np.array([np.prod(1 + b) - 1 for b in Bk])
# long-run target under the same per-ISO-week definition (first trading day vs prior close; first->last trading day <= Wed)
lr_keys = [w for w in byw if "2000-22" < w < "2023-22" and byw[w][0] > 0]
lrF = np.array([week_feats(w) for w in lr_keys])
T = lrF.mean(0)
P(f"[4b] blocks k={k}; block-def sample mean wk {wk_i.mean():.4%} mw {mw_i.mean():.4%}; long-run block-def target wk {T[0]:.4%} mw {T[1]:.4%} (n={len(lrF)})")
X = np.c_[wk_i, mw_i]
mu, sd = X.mean(0), X.std(0)
Z = (X - mu) / sd
Tz = (T - mu) / sd


def dual(l):
    a = Z @ l
    m_ = a.max()
    return m_ + np.log(np.exp(a - m_).sum()) - l @ Tz


res = minimize(dual, np.zeros(2), method="BFGS", options=dict(gtol=1e-10))
a = Z @ res.x
pi = np.exp(a - a.max())
pi /= pi.sum()
P(f"[4c] tilt lambda(std units) {res.x}, tilted means wk {pi @ wk_i:.4%} mw {pi @ mw_i:.4%} (targets {T[0]:.4%}/{T[1]:.4%}); "
  f"ESS {1 / np.sum(pi ** 2):.1f} of {k}; max pi*n {pi.max() * k:.2f}")


def boot(p, n=5000, seed=0):
    rng = np.random.default_rng(seed)
    c, d = [], []
    for _ in range(n):
        idx = rng.integers(0, k, k) if p is None else rng.choice(k, k, p=p)
        path = np.cumprod(1 + np.concatenate([Bk[i] for i in idx]))
        c.append(path[-1] ** (1 / yrs) - 1)
        d.append(mdd(path))
    return np.array(c), np.array(d)


cu, du = boot(None)
ct, dtl = boot(pi)
pc = np.percentile
out4 = []
for nm, c, d in (("plain", cu, du), ("tilted", ct, dtl)):
    P(f"[4d] {nm}: CAGR p5/p50/p95 {pc(c, 5):.1%}/{pc(c, 50):.1%}/{pc(c, 95):.1%}; maxDD p50 {pc(d, 50):.2%} p5 {pc(d, 5):.2%}; P(CAGR<0) {(c < 0).mean():.2%}")
    out4.append(dict(kind=nm, cagr_p5=pc(c, 5), cagr_p50=pc(c, 50), cagr_p95=pc(c, 95), dd_p50=pc(d, 50), dd_p5=pc(d, 5)))
pl.DataFrame(out4).write_csv(OUT / "time_tilt_boot.csv")
P(f"     mean weekly ret plain {brets.mean():.3%} (x52 {brets.mean() * 52:.1%}) vs tilted {pi @ brets:.3%} (x52 {(pi @ brets) * 52:.1%}); "
  f"geo-mean weekly plain {np.expm1(np.log1p(brets).mean()):.3%} tilted {np.expm1(pi @ np.log1p(brets)):.3%}")

Xr = np.c_[np.ones(k), wk_i, mw_i]
beta, *_ = np.linalg.lstsq(Xr, brets, rcond=None)
resid = brets - Xr @ beta
s2 = resid @ resid / (k - 3)
se = np.sqrt(np.diag(s2 * np.linalg.inv(Xr.T @ Xr)))
r2 = 1 - resid @ resid / ((brets - brets.mean()) ** 2).sum()
P(f"[4e] OLS weekly B4 ret = a + b1*wk + b2*mw: a {beta[0]:.4%} (t {beta[0] / se[0]:.1f}), b1 {beta[1]:.2f} (t {beta[1] / se[1]:.1f}), "
  f"b2 {beta[2]:.2f} (t {beta[2] / se[2]:.1f}), R2 {r2:.3f}")
imp_s = beta[0] + beta[1] * wk_i.mean() + beta[2] * mw_i.mean()
imp_l = beta[0] + beta[1] * T[0] + beta[2] * T[1]
P(f"     implied weekly ret at sample drift {imp_s:.3%} (x52 {imp_s * 52:.1%}); at long-run drift {imp_l:.3%} (x52 {imp_l * 52:.1%}); "
  f"actual mean {brets.mean():.3%}")

# ---------------- 5. account size
rows = []
for cap in (10_000, 15_000, 25_000, 50_000, 250_000):
    for sl in (0.5, 1.0):
        eq, done, _ = b4(sl, cap)
        m = metrics(eq)
        rows.append(dict(capital=cap, slip=sl, cagr=m["cagr"], dd=m["dd"], calmar=m["calmar"], fills=len(done), final=float(eq["equity"][-1])))
        P(f"[5] cap {cap:>7} slip {sl}: CAGR {m['cagr']:.1%} DD {m['dd']:.2%} Calmar {m['calmar']:.1f} fills {len(done)} final x{eq['equity'][-1]:.1f}")
pl.DataFrame(rows).write_csv(OUT / "time_accounts.csv")
