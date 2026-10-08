"""U 口径重测 试错表"财报 IV 挤压"（opt/earn_bt.py）。

原结论（只看了前 160 个事件）：实现幅度 / 隐含幅度均值 0.95，个股价差扣完后各结构均值为负；1217 个事件的数据还在下载，没做终判。
本地 / release 里有盘口的事件仍只有 data/theta/raw/earn/ 下的文件（这里按实际文件数跑全部能跑的事件，缺的列清单）。
U 的差别只在"到期日 = 出场日"的单（个股周期权周五到期、财报次日周五出场）：原脚本按出场日远期算内在价值结算；
U 按 IBKR 规则——现价离短腿 < 0.25%，或短腿价内而同侧的保护腿价外（现价落在两行权价之间）时，按到期日 EOD 盘口（mid + slip × 半价差）
买回短腿，其余腿按内在价值结算（个股实物交割）。没有保护腿的卖跨式：离短腿 < 0.25% 时买回，价内按内在价值（被指派）。
到期日盘口缺失时按内在价值并计数（n_noquote）。出场日不是到期日的单，两种口径一样（出场日收盘按盘口平）。
报每个结构每 1 美元最大亏损的均值、t、胜率、最差，slip 0.5 / 1.0，旧口径（内在价值结算）与 U 并列。
输出 out/u2_earn.csv、out/u2_earn_missing.csv。用法：python -B u2_earn.py
"""
from __future__ import annotations

import sys

import numpy as np
import polars as pl

import common as C

sys.path.insert(0, str(C.OPT))
import earn_bt as EB  # noqa: E402
from chain import enrich  # noqa: E402

BAND = 0.0025


def event_rows(ev: dict, slip=0.5, fee=0.65) -> list[dict]:
    raw = EB.load_event(ev["sym"], ev["entry"])
    if raw is None or raw.is_empty():
        return []
    q = enrich(raw)
    a, b = ev["entry"], ev["exit"]
    qa, qb = q.filter(pl.col("date") == a), q.filter(pl.col("date") == b)
    if qa.is_empty() or qb.is_empty():
        return []
    exps = sorted(e for e in qa["expiration"].unique().to_list() if e >= b)
    if not exps:
        return []
    E = exps[0]
    ca = qa.filter(pl.col("expiration") == E)
    F = ca["F"].drop_nulls()
    if F.is_empty():
        return []
    F = float(F[0])
    if E == b:
        later = qb.filter(pl.col("expiration") > E).sort("expiration")["F"].drop_nulls()
        if later.is_empty():
            return []
        S_exit = float(later[0])
    else:
        S_exit = None
    strikes = sorted(set(ca.filter(pl.col("right") == "C")["strike"].to_list()) & set(ca.filter(pl.col("right") == "P")["strike"].to_list()))
    K0 = EB._nearest(strikes, F)
    c0, p0 = EB._q(qa, E, "C", K0), EB._q(qa, E, "P", K0)
    if c0 is None or p0 is None or c0["bid"] <= 0 or p0["bid"] <= 0:
        return []
    EM = c0["mid"] + p0["mid"]
    out = []

    def leg_px(row, qty, opening):
        hs = (row["ask"] - row["bid"]) / 2
        return qty * (row["mid"] + np.sign(qty) * slip * hs) if opening else qty * (row["mid"] - np.sign(qty) * slip * hs)

    def intrinsic(right, k, S):
        return max(S - k, 0) if right == "C" else max(k - S, 0)

    for name, legs_spec in EB.STRUCTS.items():
        if name == "long_straddle":
            continue
        legs, ok = [], True
        for right, qty, where in legs_spec(F, K0, EM):
            k = EB._nearest([s for s in ca.filter(pl.col("right") == right)["strike"].to_list()], where,
                            None if where == K0 else ("below" if right == "P" else "above"))
            r = EB._q(qa, E, right, k) if k is not None else None
            if r is None or r["ask"] <= 0:
                ok = False
                break
            legs.append((right, qty, k, r))
        if not ok or len({(r_, k) for r_, _, k, _ in legs}) < len(legs):
            continue
        cost0 = sum(leg_px(r, qty, True) for _, qty, _, r in legs) * 100
        nfee = fee * sum(abs(qty) for _, qty, _, _ in legs)
        val_old = val_u = 0.0
        extra_fee, noquote = 0.0, 0
        for right, qty, k, r in legs:
            if S_exit is None:
                rb = EB._q(qb, E, right, k)
                if rb is None:
                    ok = False
                    break
                v = leg_px(rb, qty, False) * 100
                val_old += v
                val_u += v
                continue
            iv = qty * intrinsic(right, k, S_exit) * 100
            val_old += iv
            buy = False
            if qty < 0:
                wing = [kk for rr, qq, kk, _ in legs if rr == right and qq > 0]
                near = abs(S_exit / k - 1) < BAND
                if wing:
                    kl = wing[0]
                    between = (kl < S_exit < k) if right == "P" else (k < S_exit < kl)
                    buy = near or between
                else:
                    buy = near
            if buy:
                rb = EB._q(qb, E, right, k)
                if rb is None or rb["ask"] <= 0:
                    noquote += 1
                    val_u += iv
                else:
                    val_u += leg_px(rb, qty, False) * 100
                    extra_fee += fee * abs(qty)
            else:
                val_u += iv
        if not ok:
            continue
        exit_fee = nfee if S_exit is None else 0.0
        ks = sorted({k for _, _, k, _ in legs})
        pts = [0.0] + ks + [ks[-1] * 3]
        pay = [sum(qty * intrinsic(right, k, S) for right, qty, k, _ in legs) * 100 for S in pts]
        slope = sum(qty for right, qty, _, _ in legs if right == "C")
        risk = float("inf") if slope < 0 else -(min(pay) - cost0) + nfee
        out.append(dict(sym=ev["sym"], entry=a, exit=b, expiry_exit=S_exit is not None, struct=name, risk=risk,
                        pnl_old=val_old - cost0 - nfee - exit_fee, pnl_u=val_u - cost0 - nfee - exit_fee - extra_fee,
                        n_noquote=noquote, iv_atm=(c0["iv"] + p0["iv"]) / 2, EM=EM / F,
                        move=(S_exit if S_exit is not None else F) / F - 1 if S_exit is not None else None))
    return out


def tstat(x):
    x = np.asarray(x, float)
    return float(x.mean() / x.std(ddof=1) * np.sqrt(len(x))) if len(x) > 2 and x.std(ddof=1) > 0 else float("nan")


def main():
    ev = pl.read_parquet(EB.EVENTS)
    have, miss = [], []
    for e in ev.iter_rows(named=True):
        p = EB.EARN / f"{e['sym']}_{e['entry']:%Y%m%d}.parquet"
        (have if p.exists() else miss).append(e)
    pl.DataFrame(miss).write_csv(C.OUT / "u2_earn_missing.csv")
    print(f"事件 {ev.height} 个，有盘口 {len(have)} 个，缺 {len(miss)} 个（清单 out/u2_earn_missing.csv）", flush=True)
    rows = []
    for slip in (0.5, 1.0):
        T = pl.DataFrame([dict(r, slip=slip) for e in have for r in event_rows(e, slip)])
        for s, g in T.group_by("struct"):
            for basis in ("old", "u"):
                if s[0] == "straddle":
                    x = g[f"pnl_{basis}"].to_numpy() / (g["iv_atm"].to_numpy() * 0 + 1)  # 无上限风险：报每张美元损益
                else:
                    x = g[f"pnl_{basis}"].to_numpy() / g["risk"].to_numpy()
                rows.append(dict(slip=slip, struct=s[0], basis=basis, n=len(x), n_events=g.select("sym", "entry").unique().height,
                                 n_expiry_exit=int(g["expiry_exit"].sum()), n_noquote=int(g["n_noquote"].sum()),
                                 mean=float(x.mean()), t=tstat(x), win=float((x > 0).mean()), worst=float(x.min())))
    d = pl.DataFrame(rows).sort("slip", "struct", "basis")
    d.write_csv(C.OUT / "u2_earn.csv")
    pl.Config.set_tbl_rows(60)
    pl.Config.set_tbl_width_chars(200)
    print(d.with_columns(pl.col("mean", "t", "win", "worst").round(4)))


if __name__ == "__main__":
    main()
