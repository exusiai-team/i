"""财报 IV 挤压：入场日收盘开仓、出场日收盘平仓（全部用真实 EOD 盘口）。

到期日取 ≥ 出场日的第一个；若到期日 = 出场日，按出场日隐含现价（更远到期的 put-call parity 远期）算内在价值。
结构（EM = 入场时 ATM 跨式 mid，作为隐含波动幅度）：
  fly(m)       卖 ATM 跨式，买 ±m·EM 的翼（铁蝶）
  ic(a, b)     卖 ±a·EM 的 put/call，买再外 b·EM 的翼（铁鹰）
  straddle     卖 ATM 跨式（无保护，仅参考）
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import polars as pl

from chain import enrich
from data import CACHE
from thetadl import read_eod
from earn import EVENTS

EARN = CACHE / "earn"


def load_event(sym, entry):
    p = EARN / f"{sym}_{entry:%Y%m%d}.parquet"
    return read_eod(p, 'events') if p.exists() else None


def _q(df, e, right, k):
    r = df.filter((pl.col("expiration") == e) & (pl.col("right") == right) & (pl.col("strike") == k))
    return r.row(0, named=True) if r.height else None


def _nearest(strikes, x, side=None):
    s = np.asarray(strikes)
    if side == "below":
        s = s[s <= x + 1e-9]
    elif side == "above":
        s = s[s >= x - 1e-9]
    return None if len(s) == 0 else float(s[np.argmin(np.abs(s - x))])


def event_trades(ev: dict, structs: dict, slip=0.5, fee=0.65) -> list[dict]:
    raw = load_event(ev["sym"], ev["entry"])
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
    # 出场日现价：E 当天到期时用更远到期的远期
    if E == b:
        later = qb.filter(pl.col("expiration") > E).sort("expiration")["F"].drop_nulls()
        if later.is_empty():
            return []
        S_exit = float(later[0])
    else:
        S_exit = None
    strikes = sorted(set(ca.filter(pl.col("right") == "C")["strike"].to_list()) & set(ca.filter(pl.col("right") == "P")["strike"].to_list()))
    K0 = _nearest(strikes, F)
    c0, p0 = _q(qa, E, "C", K0), _q(qa, E, "P", K0)
    if c0 is None or p0 is None or c0["bid"] <= 0 or p0["bid"] <= 0:
        return []
    EM = c0["mid"] + p0["mid"]
    out = []

    def leg_px(row, qty, opening):
        hs = (row["ask"] - row["bid"]) / 2
        return qty * (row["mid"] + np.sign(qty) * slip * hs) if opening else qty * (row["mid"] - np.sign(qty) * slip * hs)

    for name, legs_spec in structs.items():
        legs = []
        ok = True
        for right, qty, where in legs_spec(F, K0, EM):
            k = _nearest([s for s in ca.filter(pl.col("right") == right)["strike"].to_list()], where,
                         None if where == K0 else ("below" if right == "P" else "above"))
            r = _q(qa, E, right, k) if k is not None else None
            if r is None or r["ask"] <= 0:
                ok = False
                break
            legs.append((right, qty, k, r))
        if not ok:
            continue
        # 同一行权价重复（翼太窄）→ 跳过
        if len({(r_, k) for r_, _, k, _ in legs}) < len(legs):
            continue
        cost0 = sum(leg_px(r, qty, True) for _, qty, _, r in legs) * 100
        nfee = fee * sum(abs(qty) for _, qty, _, _ in legs)
        val = 0.0
        for right, qty, k, r in legs:
            if S_exit is not None:
                val += qty * (max(S_exit - k, 0) if right == "C" else max(k - S_exit, 0)) * 100
            else:
                rb = _q(qb, E, right, k)
                if rb is None:
                    ok = False
                    break
                val += leg_px(rb, qty, False) * 100
        if not ok:
            continue
        exit_fee = nfee if S_exit is None else 0.0
        pnl = val - cost0 - nfee - exit_fee
        # 最大亏损：到期损益在各行权价/0/远端的最小值
        ks = sorted({k for _, _, k, _ in legs})
        pts = [0.0] + ks + [ks[-1] * 3]
        pay = [sum(qty * (max(S - k, 0) if right == "C" else max(k - S, 0)) for right, qty, k, _ in legs) * 100 for S in pts]
        slope = sum(qty for right, qty, _, _ in legs if right == "C")
        risk = float("inf") if slope < 0 else -(min(pay) - cost0) + nfee
        spot_move = (S_exit if S_exit is not None else float(qb.filter(pl.col("expiration") == E)["F"].drop_nulls()[0])) / F - 1
        out.append({"sym": ev["sym"], "entry": a, "exit": b, "E": E, "struct": name, "F": F, "EM": EM / F,
                    "move": spot_move, "credit": -cost0, "risk": risk, "pnl": pnl,
                    "iv_atm": (c0["iv"] + p0["iv"]) / 2})
    return out


STRUCTS = {
    "fly1.0": lambda F, K0, EM: [("C", -1, K0), ("P", -1, K0), ("C", 1, K0 + 1.0 * EM), ("P", 1, K0 - 1.0 * EM)],
    "fly1.5": lambda F, K0, EM: [("C", -1, K0), ("P", -1, K0), ("C", 1, K0 + 1.5 * EM), ("P", 1, K0 - 1.5 * EM)],
    "fly2.0": lambda F, K0, EM: [("C", -1, K0), ("P", -1, K0), ("C", 1, K0 + 2.0 * EM), ("P", 1, K0 - 2.0 * EM)],
    "ic1.0_1.0": lambda F, K0, EM: [("C", -1, F + EM), ("P", -1, F - EM), ("C", 1, F + 2 * EM), ("P", 1, F - 2 * EM)],
    "ic0.7_0.7": lambda F, K0, EM: [("C", -1, F + 0.7 * EM), ("P", -1, F - 0.7 * EM), ("C", 1, F + 1.4 * EM), ("P", 1, F - 1.4 * EM)],
    "ic1.3_1.0": lambda F, K0, EM: [("C", -1, F + 1.3 * EM), ("P", -1, F - 1.3 * EM), ("C", 1, F + 2.3 * EM), ("P", 1, F - 2.3 * EM)],
    "straddle": lambda F, K0, EM: [("C", -1, K0), ("P", -1, K0)],
    "long_straddle": lambda F, K0, EM: [("C", 1, K0), ("P", 1, K0)],
}


def run_all(slip=0.5) -> pl.DataFrame:
    ev = pl.read_parquet(EVENTS)
    rows = []
    for e in ev.iter_rows(named=True):
        rows += event_trades(e, STRUCTS, slip=slip)
    return pl.DataFrame(rows)
