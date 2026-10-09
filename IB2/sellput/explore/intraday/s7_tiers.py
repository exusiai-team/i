"""S7 逐档：6 档的 IWM 流按訊號政策（s7_signal.policies）择时 / 跳过，在唯一口径 U 的账户循环里跑（门槛 union）。
成交取 isig 的 out/sig_trades_IWM.pkl（10:00 → 15:50 每 10 分钟各一笔），政策当天不开就去掉那笔；訊號面板没有的日子保留 EOD。
输出 out/s7_tiers.csv。用法：THETADATA_TIER=value python -B s7_tiers.py
"""
from __future__ import annotations

import multiprocessing as mp
import pickle
from dataclasses import replace
from functools import lru_cache

import polars as pl

import iq
import isim as I
import s1_exec as S1
import s6_midday as S6
import s7_signal as S7

POLICIES = ("fix_1550", "fix_1330", "skp_rv>35@1330", "skp_vrp<-5@1330", "skp_rprev<-1.5@1330", "skp_ropen<-1.0@1330",
            "trg_crrel>1.2@1200/skip", "trg_ddhi<-1.0@1000/skip", "trg_r30<-0.2@1000/1550")


@lru_cache(maxsize=None)
def store():
    return pickle.loads((I.OUT / "sig_trades_IWM.pkl").read_bytes())


@lru_cache(maxsize=None)
def choices():
    d = S7.load(streams=None)
    # 面板只建了部分分钟（isig 的 ISIG_MINS）时，只给得出 fix_<分钟> 政策，不跑全套訊號政策
    P = S7.policies(d) if S7.M1000 in set(d["mi"].unique().to_list()) else {
        f"fix_{iq.hhmm(m).replace(':', '')}": d.filter(pl.col("mi") == m).select(S7.KD + ["mi"]) for m in sorted(d["mi"].unique())}
    uni = {(r[:4], r[4]): r[5] for r in d.filter(d["mi"] == S7.M1550).select(S7.KD + ["E"]).iter_rows()}
    out = {}
    for n in (x for x in POLICIES if x in P):
        out[n] = {((r[0], r[1], r[2], r[3]), r[4]): r[5] for r in P[n].select(S7.KD + ["mi"]).iter_rows()}
    return uni, out


@lru_cache(maxsize=None)
def _sigmaps():
    from final import _sig
    sig = _sig()
    ds = sorted(sig)
    return sig, {d: ds[i - 1] for i, d in enumerate(ds) if i}, I.TR._lib().FOMC_PATCHED


def gate_ok(key, t0, E, gate) -> bool:
    """isim.gate_days 的逐笔版（不靠路径面板枚举开仓日，候选档的新流也能用）。"""
    sig, prev, fomc = _sigmaps()
    wd, H, _, _ = key
    if H >= 2 and any(t0 < d <= E for d in fomc):
        return False

    def ok(x):
        if x is None or (x["vix"] or 99) > 30:
            return False
        return wd != 4 or (x["ts"] is not None and x["ts"] < 1.0)
    a, b = ok(sig.get(t0)), ok(sig.get(prev.get(t0)))
    return (gate == "close" and a) or (gate == "prev" and b) or (gate == "union" and (a or b))


def swap_pick(trades, sym, slip, policy, gate="union", rule=None):
    """IWM 流按政策换成訊號面板的盘中成交；rule = "cs2" 时取加了收盘 2 倍停损的那一版。"""
    uni, ch = choices()
    pick = ch[policy]
    st = {"swapped": 0, "kept_eod": 0, "skipped": 0, "added": 0, "removed": 0}
    seen, keep = {}, []
    for x in trades:
        n = x.info["stream"]
        if sym[n] == "IWM":
            seen.setdefault(n, (x.info, set()))[1].add(x.t0)
    for x in trades:
        n = x.info["stream"]
        if sym[n] == "IWM" and not gate_ok(I.stream_key(n)[1], x.t0, x.legs[0].exp, gate):
            st["removed"] += 1
            continue
        keep.append(x)
    for n, (info, have) in seen.items():
        key = I.stream_key(n)[1]
        for t0 in sorted(t for (k, t) in uni if k == key and t not in have):
            if gate_ok(key, t0, uni[(key, t0)], gate):
                keep.append(_blank(info, t0))
                st["added"] += 1
    order = {}
    for x in trades:
        order.setdefault(x.info["stream"], len(order))
    out = []
    for x in sorted(keep, key=lambda x: order[x.info["stream"]]):
        n = x.info["stream"]
        if sym[n] != "IWM":
            out.append(x)
            continue
        key = I.stream_key(n.split("~")[0])[1]
        if (key, x.t0) not in uni:
            if x.exit != "_blank":
                out.append(x)
                st["kept_eod"] += 1
            continue
        mi = pick.get((key, x.t0))
        sk = (key, mi, slip) if rule is None else (key, mi, slip, rule)
        y = None if mi is None else store().get(sk, {}).get(x.t0)
        if y is None:
            st["skipped"] += 1
            continue
        out.append(replace(y[0], info=dict(x.info, F0=y[1])))
        st["swapped"] += 1
    return out, st


def _blank(info, t0):
    from bt import Trade
    return Trade(t0, [], 0.0, 1.0, [t0], None, "_blank", dict(info))


def run(t, policy, slip, capital, win, spec=None, rule=None):
    """spec = (权重, 情景, 上限, gates) 覆盖 tier_spec(t)（s8_cands 的候选档）；policy = "eod" 不换成盘中成交。"""
    w, scen, caps, gates = spec or I.tier_spec(t)
    lib = I.TR._lib()
    tr, sym = I.R3.build(w, slip, lib.Gates(basis="patched", **(gates or {})), True)
    st = {}
    if policy != "eod":
        tr, st = swap_pick(tr, sym, slip, policy, rule=rule)
    tr = I.ER.adjust(tr, sym, slip, I.U.EXPIRY)
    spot = I.U.spot()
    f0 = {x.t0: x.info["F0"] for x in tr if "F0" in x.info}
    if f0:
        spot = {**spot, "IWM": {**spot["IWM"], **f0}}
    eq, done = I.R3.portfolio(tr, S1.cal_of(*S6.WINS[win]), capital, spot, sym, scen, caps, I.U.LOT)
    eq = eq.with_columns(pl.col("equity") / capital)
    v = eq["equity"].to_numpy()
    return dict(tier=t, policy=policy, slip=slip, capital=capital, window=win, n=len(done), ret=float(v[-1] - 1),
                **I.LS.stats_of(eq), **st)


def job(a):
    return run(*a)


def main():
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(260); pl.Config.set_tbl_cols(-1)
    jobs = [(t, p, 0.5, 25_000, w) for t in I.TIERS6 for p in POLICIES for w in ("IWMI", "SEL", "HOLD", "F1", "F2", "F3")]
    with mp.get_context("spawn").Pool(4) as pool:
        df = pl.DataFrame(pool.map(job, jobs, chunksize=2))
    df.write_csv(I.OUT / "s7_tiers.csv")
    m = df.with_columns((pl.col("cagr").round(3).cast(str) + "/" + pl.col("dd").round(3).cast(str)).alias("v"))
    print(m.pivot(on="policy", index=["window", "tier"], values="v").sort("window", "tier"))


if __name__ == "__main__":
    main()
