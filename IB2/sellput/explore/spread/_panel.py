"""逐日开 1 张的交易面板：每个结构（短腿Δ、长腿Δ、到期、止盈）每天都开，流动性不设门槛，事后按特征切片。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
import itertools
from _base import *

def panel(ch, daily, feats, start, end, shorts=(0.20, 0.25, 0.30, 0.35, 0.40), longs=(0.0, 0.05, 0.10, 0.15, 0.20),
          dtes=((5, 7, 9), (8, 10, 13), (11, 14, 18), (18, 21, 25), (26, 30, 35)), tps=(0.5, None), slip=0.5, extra=None):
    chz = with_zero_strike(ch)
    out = []
    for s, l, d, tp in itertools.product(shorts, longs, dtes, tps):
        if l >= s:
            continue
        sp = replace(SP.FINAL, dte=d, delta=s, long_delta=l, delta_tol=0.05, min_vol=0, min_vol_long=0,
                     max_rel_spread=9.9, tp=tp, slip=slip, **(extra or {}))
        tr, _ = SP.make_trades(chz if l == 0 else ch, daily, sp, start, end)
        if l == 0:
            tr = csp_fix(tr, sp.fee)
        tr = SP.filled(tr).filter(pl.col("exit") != "open")
        if tr.is_empty():
            continue
        out.append(tr.select("t", "E", "S", "K_short", "K_long", "width", "delta", "iv", "vol_s", "vol_l", "rs_s", "mid_credit",
                             "credit", "exit", "hold", "pnl", "max_loss", "ror", "credit_w", "otm")
                   .with_columns(pl.lit(s).alias("sd"), pl.lit(l).alias("ld"), pl.lit(d[1]).alias("dte_t"),
                                 pl.lit(-1.0 if tp is None else tp).alias("tp")))
    p = pl.concat(out, how="vertical_relaxed")
    return p.join(feats.rename({"date": "t"}), on="t", how="left")

def stats(g: pl.DataFrame) -> dict:
    r = g["ror"].to_numpy()
    n = len(r)
    tail = np.sort(r)[:max(1, int(np.ceil(0.05 * n)))]
    return dict(n=n, mean=r.mean(), med=float(np.median(r)), std=r.std(), sh=r.mean() / r.std() if r.std() > 0 else np.nan,
                win=(r > 0).mean(), full_loss=(r < -0.9).mean(), cvar5=tail.mean(),
                capday=float(g["pnl"].sum() / (g["max_loss"] * g["hold"].clip(1)).sum() * 252))

def boot_mean(g: pl.DataFrame, n_boot=2000, seed=0):
    """按到期日整块 bootstrap 均值 ror 的 90% 区间（同一到期日的开仓高度相关）。"""
    rng = np.random.default_rng(seed)
    blocks = [x["ror"].to_numpy() for x in g.partition_by("E")]
    k = len(blocks)
    ms = []
    for _ in range(n_boot):
        idx = rng.integers(0, k, k)
        v = np.concatenate([blocks[i] for i in idx])
        ms.append(v.mean())
    return np.percentile(ms, [5, 95])

PERIODS = {"P0": (date(2023, 7, 1), date(2024, 1, 1)), "DEV": SP.DEV, "REP": SP.REPORT}
def period_col():
    e = pl.lit(None, dtype=pl.String)
    for k, (a, b) in PERIODS.items():
        e = pl.when(pl.col("t").is_between(a, b)).then(pl.lit(k)).otherwise(e)
    return e.alias("per")
