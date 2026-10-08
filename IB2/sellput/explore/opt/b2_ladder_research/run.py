"""B2 短腿分层研究：用 0.15/0.30 Δ 两档 4% 宽真实合约组合替代 iwm_fri1_w4 / iwm_mon1_w4 的 0.20 Δ 流。

只写本目录（IB2/sellput/explore/opt/b2_ladder_research/）。不改现行库、README、data/ 与共享缓存；
全部价格 / Greeks 来自既有缓存，禁网，缺缓存明确失败，不重建任何原始数据。

口径（与 ../b2_acceptance/reference.py 和父笔记的 Delegated research acceptance 一致）：
  * 现行 strategy.TIERS['B2']；FOMC 决议日在进程内补 2023-06-14（strategy._FOMC = 原集合 | {2023-06-14}），
    基准与候选同时生效；磁盘上的 explore/events.parquet 不改。
  * 固定 B2 日历 2023-06-01 → 2026-09-23（用未打补丁的 B2 交易集生成，三个配置共用同一天）。
  * 主模式 legacy：现行 bt.portfolio，risk_frac=0.1、max_util=1.0、整数张（integer_notional=资金）、无利息、
    原费用（每腿 $0.65）；slip 0.5 / 1.0；$25k / $100k / $1M。
  * 区间：IS = ≤2025-09-24，REP = ≥2025-09-25。REP 早已被反复查看，不称新样本外。

分层替换规则（每个原组合 1 单位）：
  权重 (w15, w30) ≥ 0 连续解，同时匹配
    (1) 初始 risk：w15·risk15 + w30·risk30 = risk20
    (2) 实际净 Delta：w15·d15 + w30·d30 = d20
  risk = 宽度$ + 开仓现金流；d = Σ qty·delta，delta 取 _enriched/IWM_dte50.parquet 中由真实 EOD 盘口
  经 put-call parity + Black-76 反解的远期 delta（chain.py），**逐条腿**读，不是面板的 dS（= 短腿 |Δ|，
  也不是任何目标 Δ）。四条腿（含两翼）的 delta 必须全部有限（免费档 EOD 无 greeks，翼 bid=0 时 delta 为 NaN），
  否则视为缺数据 → 保留原交易，reason 写明缺哪条腿（s15/l15/s30/l30/s20/l20）。求解奇异或任一权重为负
  → 保留原交易。权重允许取 0：0.15/0.30 目标 Δ 与原结构落在同一挂牌行权价时唯一解就是 (1,0)/(0,1)，
  此时替换与原交易同合约（ladder_kind=identity，逐笔进 coverage/solutions，不冒充两档）。整数取整偏差单列，
  不宣称完全匹配；zero_leg 只统计"连续权重 > 0 却被取整抹成 0 张"。
  ladder_guard 额外要求入场时的静态到期情景（F·(1−2%/3%/5%/8%/12%)）损失均不劣于原结构，否则保留原交易。

压力是到期公式情景，不是历史期权净值，也不是逐日 MTM；extra 的最差值（worst）与最好值（best）都写进
stress.csv / stress_extra_summary，不把"最好的一档"当尾部边界。

重跑：.venv/Scripts/python.exe IB2/sellput/explore/opt/b2_ladder_research/run.py [--root E:/GithubProject/i] [--out ...]
输出：results.json（含 coverage / weight_summary / fees / integer_deviation / stress_extra_summary）、
daily_equity.csv（三个配置 × 资金 × slip 的逐日权益，baseline 即同条件基准）、coverage.csv、solutions.csv、
stress.csv、integer_deviation.csv、gap_evidence.csv、run_log.txt（控制台镜像）。
"""
from __future__ import annotations

import argparse
import json
import pickle
import socket
import sys
import time
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
DEFAULT_ROOT = HERE.parents[4]
CASES = ("baseline", "ladder_match", "ladder_guard")
CAPITALS = (25_000, 100_000, 1_000_000)
SLIPS = (0.5, 1.0)
DROPS = (0.02, 0.03, 0.05, 0.08, 0.12)
TARGETS = ("iwm_fri1_w4", "iwm_mon1_w4")
ENRICHED_FILE = "_enriched/IWM_dte50.parquet"
CAL_PATCH = (date(2023, 6, 14),)
GUARD_TOL = 1e-9


def _deny(*a, **kw):
    raise RuntimeError("Network forbidden: this research is offline and cache-only")


# ------------------------------------------------------------------ 环境

class Env:
    """只读环境：禁网、yf 只读本地 parquet、交易只读既有 final.OUT/trades 缓存。"""

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.opt = self.root / "IB2/sellput/explore/opt"
        self._yf: dict[str, pl.DataFrame] = {}
        self._cache: dict[tuple, list] = {}
        self._sig = None
        sys.path.insert(0, str(self.opt))
        socket.socket.connect = _deny
        socket.socket.connect_ex = _deny
        import data
        data.yf_daily = self.local_daily
        import bt, final, strategy
        import books
        from g_lib import report
        from signals import spx_signals
        self.data, self.bt, self.final, self.strategy, self.report = data, bt, final, strategy, report
        self.books = books
        self.spx_signals = spx_signals
        self.Leg, self.Trade = bt.Leg, bt.Trade
        strategy._FOMC = None                             # 强制重读 events.parquet：同进程内多个 Env 不共享补丁状态
        self.fomc_original = strategy.fomc_days()          # 读 events.parquet（未打补丁的原集合）

    def local_daily(self, ticker: str, start: str = "1990-01-01") -> pl.DataFrame:
        if ticker not in self._yf:
            self._yf[ticker] = pl.read_parquet(self.data.YF / f"{ticker.replace('^', '_')}.parquet")
        return self._yf[ticker]

    def sig(self) -> dict:
        if self._sig is None:
            self._sig = {r["date"]: r for r in self.spx_signals().iter_rows(named=True)}
        return self._sig

    def fomc_patch(self, extra: bool):
        """父代理同款进程内补丁（strategy._FOMC）；磁盘事件源不改。"""
        self.strategy._FOMC = self.fomc_original | set(CAL_PATCH) if extra else self.fomc_original

    # ---- 缓存读取（缺失明确失败，绝不重建）
    def cached_trades(self, cfg: dict, slip: float) -> list:
        key = (cfg["sym"], json.dumps(cfg, sort_keys=True, default=str), slip)
        if key not in self._cache:
            p = self.final.OUT / "trades" / f"{cfg['sym']}_{self.final._key({**cfg, 'slip': slip})}.pkl"
            if not p.exists():
                raise FileNotFoundError(f"missing read-only trade cache (regeneration is forbidden): {p}")
            self._cache[key] = pickle.loads(p.read_bytes())
        return self._cache[key]

    def panel(self) -> dict:
        import g_lib
        return g_lib.panel("IWM")

    def leg_delta(self) -> dict:
        q = pl.read_parquet(self.opt / ENRICHED_FILE,
                            columns=["date", "expiration", "right", "strike", "bid", "delta"])
        return {(r["date"], r["expiration"], r["right"], float(r["strike"])):
                (float(r["delta"]) if r["delta"] is not None and np.isfinite(r["delta"]) else None, float(r["bid"]))
                for r in q.iter_rows(named=True)}


# ------------------------------------------------------------------ 交易流

def load_stream(env: Env, name: str, slip: float) -> list:
    """B2 某条流的已成交交易（既有缓存 + ENTRY 门槛 + FOMC 门槛），info.w = rf/0.1（现行口径）。"""
    s = env.strategy.STREAMS[name]
    rf = env.strategy.TIERS["B2"][name]
    sp = env.strategy.backtest_spec(s)
    gate = env.final.ENTRY[sp["entry"]]
    sig = env.sig()
    out = []
    for x in env.cached_trades(sp["cfg"], slip):
        r = sig.get(x.t0)
        if r is not None and gate(r) and env.strategy.fomc_ok(s, x.t0, x.legs[0].exp):
            out.append(replace(x, info={"w": rf / 0.1, "stream": name, "sym": s.sym}))
    return out


def load_all(env: Env, slip: float) -> dict:
    return {n: load_stream(env, n, slip) for n in env.strategy.TIERS["B2"]}


# ------------------------------------------------------------------ 权重求解

@dataclass
class Solve:
    ok: bool
    w15: float
    w30: float
    reason: str
    risk15: float = float("nan")
    risk30: float = float("nan")
    risk20: float = float("nan")
    d15: float = float("nan")
    d30: float = float("nan")
    d20: float = float("nan")
    residual_risk: float = float("nan")
    residual_delta: float = float("nan")


def net_delta(legs: list, dlt: dict, t0: date, E: date) -> tuple[float, list]:
    """净 Delta = Σ qty·delta（真实 EOD 盘口反解）；legs = [(腿标签, 行权价, qty)]。

    delta 逐条腿从 _enriched/IWM_dte50.parquet 读（chain.py 的 Black-76 解，put 为负），
    不是面板的 dS（= 短腿 |Δ|）。缺任一条腿就把它记进 missing，由调用方回退原交易。
    """
    total, missing = 0.0, []
    for tag, k, qty in legs:
        rec = dlt.get((t0, E, "P", float(k)))
        if rec is None or rec[0] is None:
            missing.append((tag, float(k), None if rec is None else rec[1]))
            continue
        total += qty * rec[0]
    return total, missing


def miss_reason(miss: list) -> str:
    """缺 Delta 的原因：写明缺哪几条腿（s15/l15/s30/l30/s20/l20），不按档位含糊标成 l15。"""
    return "missing_delta:" + "+".join(tag for tag, _, _ in miss)


def spread_risk(spread: dict, slip: float) -> float:
    return (float(spread["Ks"]) - float(spread["Kl"])) * 100 + (float(spread["m"][0]) + slip * float(spread["h"][0]))


def solve_entry(p20: dict, p15: dict, p30: dict, dlt: dict, slip: float) -> Solve:
    """解 (w15, w30)：匹配初始 risk 与实际净 Delta。数据不足 / 奇异 / 负权重 → ok=False（保留原交易）。"""
    if p20 is None:
        return Solve(False, float("nan"), float("nan"), "missing_original_panel")
    if p15 is None or p30 is None:
        return Solve(False, float("nan"), float("nan"), "missing_ladder_panel")
    E, t0 = p20["E"], p20["t0"]
    if p15["E"] != E or p30["E"] != E:
        return Solve(False, float("nan"), float("nan"), "expiry_mismatch")
    r15, r30, r20 = (spread_risk(p, slip) for p in (p15, p30, p20))
    d15, miss = net_delta([("s15", p15["Ks"], -1), ("l15", p15["Kl"], 1)], dlt, t0, E)
    if miss:
        return Solve(False, float("nan"), float("nan"), miss_reason(miss), r15, r30, r20)
    d30, miss = net_delta([("s30", p30["Ks"], -1), ("l30", p30["Kl"], 1)], dlt, t0, E)
    if miss:
        return Solve(False, float("nan"), float("nan"), miss_reason(miss), r15, r30, r20, d15)
    d20, miss = net_delta([("s20", p20["Ks"], -1), ("l20", p20["Kl"], 1)], dlt, t0, E)
    if miss:
        return Solve(False, float("nan"), float("nan"), miss_reason(miss), r15, r30, r20, d15, d30)
    if not np.isfinite([r15, r30, r20, d15, d30, d20]).all() or min(r15, r30, r20) <= 0:
        return Solve(False, float("nan"), float("nan"), "nonfinite_or_nonpositive", r15, r30, r20, d15, d30, d20)
    det = r15 * d30 - r30 * d15
    if abs(det) < 1e-9:
        return Solve(False, float("nan"), float("nan"), "singular", r15, r30, r20, d15, d30, d20)
    w15 = (r20 * d30 - r30 * d20) / det
    w30 = (r15 * d20 - r20 * d15) / det
    resid_r, resid_d = w15 * r15 + w30 * r30 - r20, w15 * d15 + w30 * d30 - d20
    if w15 < 0 or w30 < 0:
        return Solve(False, w15, w30, "negative_weights", r15, r30, r20, d15, d30, d20, resid_r, resid_d)
    return Solve(True, w15, w30, "ok", r15, r30, r20, d15, d30, d20, resid_r, resid_d)


# ------------------------------------------------------------------ 压力（到期情景公式）

def expiry_pnl(spread: dict, S: float, slip: float, fee: float = 0.0) -> float:
    """单结构（1 组）在到期价 S 的总 P&L：内在价值 − 开仓现金流 − 费用。"""
    Ks, Kl = float(spread["Ks"]), float(spread["Kl"])
    cost0 = float(spread["m"][0]) + slip * float(spread["h"][0])
    value = (-max(Ks - S, 0.0) + max(Kl - S, 0.0)) * 100
    return value - cost0 - fee


def stress_drops(p20: dict, p15: dict, p30: dict, w15: float, w30: float, slip: float) -> dict:
    """F·(1−x) 的五档静态到期对比；F 取开仓日由真实盘口反解的隐含远期。

    extra = 分层 − 原件；worst_extra = 最差（最小）的那一档，best_extra = 最好的一档。guard 用逐档
    extra ≥ −tol 判定，不用 worst_extra 这个汇总值。
    """
    F = float(p20["F"][0])
    risk20 = spread_risk(p20, slip)
    rows = []
    for x in DROPS:
        S = F * (1 - x)
        base = expiry_pnl(p20, S, slip)
        lad = w15 * expiry_pnl(p15, S, slip) + w30 * expiry_pnl(p30, S, slip)
        rows.append(dict(drop=x, orig_pnl=base, ladder_pnl=lad, extra=lad - base, extra_pct=(lad - base) / risk20))
    w = min(rows, key=lambda r: r["extra"])
    b = max(rows, key=lambda r: r["extra"])
    return {"F": F, "risk20": risk20, "rows": rows,
            "worst_extra": w["extra"], "worst_drop": w["drop"], "worst_extra_pct": w["extra_pct"],
            "best_extra": b["extra"], "best_drop": b["drop"], "best_extra_pct": b["extra_pct"]}


# ------------------------------------------------------------------ 组合构建

def ladder_trade(env: Env, name: str, orig, p20: dict, p15: dict, p30: dict, sol: Solve, slip: float, kind: str):
    """按 (w15, w30) 合成 1 组分层组合；权重为 0 的档不进 legs（否则会写出没有实际仓位的腿）。"""
    cost = sol.w15 * (float(p15["m"][0]) + slip * float(p15["h"][0])) + sol.w30 * (float(p30["m"][0]) + slip * float(p30["h"][0]))
    pnl = sol.w15 * np.asarray(p15["pnl"], float) + sol.w30 * np.asarray(p30["pnl"], float)
    info = dict(orig.info)
    info["ladder"] = {"kind": kind, "w15": sol.w15, "w30": sol.w30,
                      "fee15": float(p15["fee"]), "fee30": float(p30["fee"]),
                      "Ks15": float(p15["Ks"]), "Kl15": float(p15["Kl"]),
                      "Ks30": float(p30["Ks"]), "Kl30": float(p30["Kl"]),
                      "Ks20": float(p20["Ks"]), "Kl20": float(p20["Kl"]),
                      "risk15": sol.risk15, "risk30": sol.risk30, "risk20": sol.risk20,
                      "d15": sol.d15, "d30": sol.d30, "d20": sol.d20, "E": str(p20["E"])}
    legs = []
    for w, p in ((sol.w15, p15), (sol.w30, p30)):
        if w > 0:
            legs += [env.Leg(p["E"], "P", float(p["Ks"]), -1), env.Leg(p["E"], "P", float(p["Kl"]), 1)]
    dates = list(p15["dates"]) + [p15["E"]]      # g01 面板的 dates 不含到期日 E（与 g_lib.to_trade 同规则）
    return env.Trade(orig.t0, legs, cost, sol.risk20, dates, pnl, orig.exit, info)


COV_EXTRA = ("w15", "w30", "ladder_kind", "residual_risk", "residual_delta", "stress_worst_extra",
             "stress_worst_drop", "guard_reject", "orig_risk", "orig_cost0", "orig_d20")


def cov_row(case: str, stream: str, t0, used: str, reason: str, **kw) -> dict:
    """固定字段集（pl.DataFrame 按首行推断 schema，缺键会被丢掉）。"""
    row = dict(case=case, stream=stream, t0=str(t0), used=used, reason=reason)
    row.update(dict.fromkeys(COV_EXTRA))
    row.update(kw)
    return row


def ladder_kind(sol: Solve, p20: dict, p15: dict, p30: dict) -> str:
    """替换实际用了哪几档：two_tier = 两档都是非零权重；identity = 解落在单档且合约与原结构完全一致
    （0.15/0.30 目标 Δ 与 0.20 落在同一挂牌行权价时唯一解就是 (1,0)/(0,1)，等价于没换）；
    single_tier = 单档但合约与原结构不同。"""
    t20 = (float(p20["Ks"]), float(p20["Kl"]))
    if sol.w30 == 0.0 and sol.w15 == 1.0 and (float(p15["Ks"]), float(p15["Kl"])) == t20:
        return "identity"
    if sol.w15 == 0.0 and sol.w30 == 1.0 and (float(p30["Ks"]), float(p30["Kl"])) == t20:
        return "identity"
    return "single_tier" if (sol.w15 == 0.0 or sol.w30 == 0.0) else "two_tier"


def build_case(env: Env, case: str, slip: float, base: dict, dlt: dict, panel: dict) -> tuple[list, list]:
    """返回 (trades, coverage 行)。ladder_* 只替换 TARGETS 两条流，其他流逐字保留。"""
    trades, cov = [], []
    for name, ts in base.items():
        for x in ts:
            if case == "baseline" or name not in TARGETS:
                trades.append(x)
                cov.append(cov_row(case, name, x.t0, "baseline",
                                   "baseline" if case == "baseline" else "not_target_stream"))
                continue
            s = env.strategy.STREAMS[name]
            p20 = panel.get((s.weekday, s.h, 0.20, 0.04), {}).get(x.t0)
            p15 = panel.get((s.weekday, s.h, 0.15, 0.04), {}).get(x.t0)
            p30 = panel.get((s.weekday, s.h, 0.30, 0.04), {}).get(x.t0)
            sol = solve_entry(p20, p15, p30, dlt, slip)
            row = cov_row(case, name, x.t0, "ladder", sol.reason,
                          w15=sol.w15, w30=sol.w30, residual_risk=sol.residual_risk,
                          residual_delta=sol.residual_delta, orig_risk=x.risk, orig_cost0=x.cost0, orig_d20=sol.d20)
            if not sol.ok:
                row["used"] = "original"
                trades.append(x)
                cov.append(row)
                continue
            if abs(sol.risk20 - x.risk) > 1e-6:
                row.update(used="original", reason="risk_mismatch_with_cache")
                trades.append(x)
                cov.append(row)
                continue
            if (list(p15["dates"]) + [p15["E"]] != list(x.dates)
                    or list(p30["dates"]) + [p30["E"]] != list(x.dates)
                    or list(p20["dates"]) + [p20["E"]] != list(x.dates)):
                row.update(used="original", reason="dates_mismatch")
                trades.append(x)
                cov.append(row)
                continue
            kind = ladder_kind(sol, p20, p15, p30)
            row["ladder_kind"] = kind
            st = stress_drops(p20, p15, p30, sol.w15, sol.w30, slip)
            row["stress_worst_extra"] = st["worst_extra"]
            row["stress_worst_drop"] = st["worst_drop"]
            bad = [f"drop={z['drop']:.0%}" for z in st["rows"] if z["extra"] < -GUARD_TOL]
            row["guard_reject"] = ",".join(bad)
            if case == "ladder_guard" and bad:
                row.update(used="original", reason="guard_reject:" + ",".join(bad))
                trades.append(x)
                cov.append(row)
                continue
            trades.append(ladder_trade(env, name, x, p20, p15, p30, sol, slip, kind))
            cov.append(row)
    return trades, cov


# ------------------------------------------------------------------ 真实整数执行（主结果）

SIZING_MODES = ("legacy", "current_equity")
RISK_FRAC = 0.1


def build_integer(env: Env, case: str, slip: float, base: dict, dlt: dict, panel: dict) -> list:
    """主口径交易表：ladder_* 的可解入场仍是原交易 x，但 info["lad"] 挂上两档真实价差的每张 P&L / risk / Δ，
    由 portfolio_int 在定仓时按实际整数张数 (n15, n30) 成交；整数不可行或整数后护栏不过 → 原交易原张数。
    连续护栏不预筛：ladder_guard 只按整数张数 + 实际费用复检五档到期情景。"""
    trades = []
    for name, ts in base.items():
        for x in ts:
            if case == "baseline" or name not in TARGETS:
                trades.append(x)
                continue
            s = env.strategy.STREAMS[name]
            p20 = panel.get((s.weekday, s.h, 0.20, 0.04), {}).get(x.t0)
            p15 = panel.get((s.weekday, s.h, 0.15, 0.04), {}).get(x.t0)
            p30 = panel.get((s.weekday, s.h, 0.30, 0.04), {}).get(x.t0)
            sol = solve_entry(p20, p15, p30, dlt, slip)
            if (not sol.ok or abs(sol.risk20 - x.risk) > 1e-6
                    or any(list(p["dates"]) + [p["E"]] != list(x.dates) for p in (p15, p30, p20))):
                trades.append(replace(x, info={**x.info, "lad_reason": sol.reason if not sol.ok else "cache_mismatch"}))
                continue
            lad = dict(sol=sol, p15=p15, p30=p30, p20=p20, kind=ladder_kind(sol, p20, p15, p30),
                       pnl15=np.asarray(p15["pnl"], float), pnl30=np.asarray(p30["pnl"], float))
            trades.append(replace(x, info={**x.info, "lad": lad}))
    return trades


def integer_stress(lad: dict, n15: int, n30: int, u: float, slip: float) -> list:
    """整数张数 + 实际费用的五档静态到期对比（分层 − 原结构 u 张）。"""
    p15, p30, p20 = lad["p15"], lad["p30"], lad["p20"]
    F = float(p20["F"][0])
    rows = []
    for x in DROPS:
        S = F * (1 - x)
        base = u * expiry_pnl(p20, S, slip, float(p20["fee"]))
        ladv = n15 * expiry_pnl(p15, S, slip, float(p15["fee"])) + n30 * expiry_pnl(p30, S, slip, float(p30["fee"]))
        rows.append(dict(drop=x, orig_pnl=base, ladder_pnl=ladv, extra=ladv - base))
    return rows


def size_ladder(lad: dict, u: float, guard: bool, slip: float) -> dict:
    """原结构定出 u 组后换成整数 (n15, n30)：先按连续权重四舍五入，实际 risk 超过 u·risk20（≤ 预算且 ≤ 余量）
    就逐张削去向上取整最多的那档；两档都成 0 → 保留原交易；guard 按整数张 + 费用复检，任一档更差 → 原交易。"""
    sol = lad["sol"]
    cap = u * sol.risk20
    n15, n30 = int(round(u * sol.w15)), int(round(u * sol.w30))
    while n15 + n30 > 0 and n15 * sol.risk15 + n30 * sol.risk30 > cap + 1e-9:
        if n30 > 0 and (n15 == 0 or n30 - u * sol.w30 >= n15 - u * sol.w15):
            n30 -= 1
        else:
            n15 -= 1
    rec = dict(units=float(u), w15=sol.w15, w30=sol.w30, n15=n15, n30=n30, target_risk=cap,
               target_delta=u * sol.d20, orig_fee=u * float(lad["p20"]["fee"]), kind=lad["kind"])
    if n15 + n30 == 0:
        return {**rec, "used": "original", "reason": "integer_zero"}
    rec.update(risk=n15 * sol.risk15 + n30 * sol.risk30, delta=n15 * sol.d15 + n30 * sol.d30,
               fee=n15 * float(lad["p15"]["fee"]) + n30 * float(lad["p30"]["fee"]))
    st = integer_stress(lad, n15, n30, u, slip)
    rec["stress_worst_extra"] = min(z["extra"] for z in st)
    bad = [f"drop={z['drop']:.0%}" for z in st if z["extra"] < -GUARD_TOL]
    rec["guard_fail"] = ",".join(bad)
    if guard and bad:
        return {**rec, "used": "original", "reason": "integer_guard_reject:" + ",".join(bad)}
    kind = lad["kind"]
    if kind == "two_tier" and (n15 == 0 or n30 == 0):
        kind = "single_tier_after_rounding"
    return {**rec, "used": "ladder", "reason": "ok", "kind": kind}


def portfolio_int(trades: list, cal: list, capital: float, sizing_mode: str = "legacy",
                  guard: bool = False, slip: float = 0.5) -> tuple[pl.DataFrame, list, list]:
    """bt.portfolio 的逐行复刻（risk_frac=0.1、max_util=1、整数张、无利息），只多两点：
    ① info["lad"] 的入场按实际整数 (n15, n30) 成交，P&L / 占用风险 / 费用都用真实张数；
    ② sizing_mode="current_equity" 先计入当日旧仓损益再定仓（预算与余量同用该权益）。
    baseline + legacy 必须与 bt.portfolio 逐位一致（run() 断言）。"""
    by_t0 = {}
    for tr in trades:
        by_t0.setdefault(tr.t0, []).append(tr)
    eq = float(capital)
    open_pos, rows, done, execs = [], [], [], []
    streams = sorted({tr.info.get("stream", "") for tr in trades})
    for t in cal:
        day_pnl = 0.0
        by = dict.fromkeys(streams, 0.0)
        keep = []
        for pnl, risk, dates, s, k in open_pos:
            while k < len(dates) and dates[k] <= t:
                day_pnl += pnl[k]
                by[s] += pnl[k]
                k += 1
            if k < len(dates):
                keep.append((pnl, risk, dates, s, k))
        open_pos = keep
        used = sum(r for _, r, _, _, _ in open_pos)
        size_eq = eq + day_pnl if sizing_mode == "current_equity" else eq
        for tr in by_t0.get(t, []):
            s = tr.info.get("stream", "")
            u = np.floor(RISK_FRAC * tr.info.get("w", 1.0) * size_eq / tr.risk)
            room = size_eq - used
            if u * tr.risk > room:
                u = np.floor(room / tr.risk)
            if u <= 0:
                continue
            pnl, risk = [u * v for v in tr.pnl], u * tr.risk
            lad = tr.info.get("lad")
            if lad is not None:
                rec = size_ladder(lad, u, guard, slip)
                if rec["used"] == "ladder":
                    pnl, risk = list(rec["n15"] * lad["pnl15"] + rec["n30"] * lad["pnl30"]), rec["risk"]
                execs.append(dict(t0=str(t), stream=s, **rec))
            day_pnl += pnl[0]
            by[s] += pnl[0]
            used += risk
            done.append((tr, u))
            if len(tr.dates) > 1:
                open_pos.append((pnl, risk, list(tr.dates), s, 1))
        eq_prev = eq
        eq += day_pnl
        rows.append((t, eq, used / eq if eq > 0 else np.nan, *[by[s] / eq_prev for s in streams]))
    schema = [("date", pl.Date), ("equity", pl.Float64), ("util", pl.Float64)] + [(f"r_{s}", pl.Float64) for s in streams]
    eqdf = pl.DataFrame(rows, orient="row", schema=schema)
    return eqdf.with_columns(pl.col("equity") / capital), done, execs


def exec_summary(execs: list) -> dict:
    """真实整数成交汇总（不是事后取整统计）。"""
    lad = [r for r in execs if r["used"] == "ladder"]
    reasons = Counter(r["reason"].split(":")[0] for r in execs)
    out = dict(attempts=len(execs), ladder_filled=len(lad), reasons=dict(reasons),
               kinds=dict(Counter(r["kind"] for r in lad)))
    if lad:
        rr = np.array([r["risk"] / r["target_risk"] - 1 for r in lad])
        dd = np.array([r["delta"] / r["target_delta"] - 1 for r in lad if r["target_delta"]])
        out.update(median_abs_rel_risk_dev=float(np.median(np.abs(rr))), max_rel_risk_dev=float(rr.max()),
                   min_rel_risk_dev=float(rr.min()), median_abs_rel_delta_dev=float(np.median(np.abs(dd))),
                   max_abs_rel_delta_dev=float(np.abs(dd).max()),
                   fee_ladder=float(sum(r["fee"] for r in lad)), fee_if_original=float(sum(r["orig_fee"] for r in lad)),
                   worst_integer_stress_extra=float(min(r["stress_worst_extra"] for r in lad)),
                   filled_with_stress_worse=int(sum(bool(r["guard_fail"]) for r in lad)))
    return out


def add_pnl(panel: dict, slip: float = 0.5) -> dict:
    """给 panel 行补 pnl（与 g_lib.to_trade 相同公式、同一 slip；只复制 dict，不改共享数组）。"""
    out = {}
    for t0, p in panel.items():
        m, h, fee = p["m"], p["h"], p["fee"]
        cost0 = m[0] + slip * h[0]
        pnl = [m[0] - cost0 - fee] + [m[k] - m[k - 1] for k in range(1, len(m))] + [p["final"] - m[-1]]
        q = dict(p)
        q["pnl"] = np.array(pnl, float)
        out[t0] = q
    return out


def load_panel(env: Env, slip: float = 0.5) -> dict:
    """(wd, h, delta, width) -> {t0: 行}；0.04 宽的三档 Delta，pnl 按给定 slip 计。"""
    raw = env.panel()
    return {(wd, h, dl, w): add_pnl(v, slip) for (wd, h, dl, w), v in raw.items()
            if abs(w - 0.04) < 1e-12 and (abs(dl - 0.20) < 1e-12 or abs(dl - 0.15) < 1e-12 or abs(dl - 0.30) < 1e-12)}


# ------------------------------------------------------------------ 账本

def calendar_of(trades: list) -> list:
    return sorted({d for x in trades for d in x.dates})


def simulate(env: Env, trades: list, cal: list, capital: float) -> tuple[pl.DataFrame, list]:
    eq, done = env.bt.portfolio(trades, cal, 0.1, max_util=1.0, cash_rate=None, integer_notional=capital)
    return eq.with_columns(pl.col("equity") / capital), done


def metrics(env: Env, eq: pl.DataFrame, full_cal: pl.DataFrame) -> dict:
    r = env.report(eq)
    v = (full_cal.filter(pl.col("date").is_between(eq["date"][0], eq["date"][-1]))
         .join(eq, on="date", how="left").with_columns(pl.col("equity").forward_fill()))
    r["sharpe_full"] = env.bt.stats(v)["sharpe"]
    return r


def integer_deviation(done: list) -> tuple[dict, list]:
    """整数取整后的 risk / Delta 偏差：按实际成交 unit 数 u 把连续权重取整为每腿张数。

    只有一档权重为 0 的替换单独计（structural_single_tier_entries）：那不是取整损失。
    zero_leg_entries 只统计"连续权重 > 0 却被取整抹成 0 张"的入场。
    """
    rows = []
    for tr, u in done:
        lad = (tr.info or {}).get("ladder")
        if not lad:
            continue
        n15, n30 = float(np.round(u * lad["w15"])), float(np.round(u * lad["w30"]))
        structural = bool(lad["w15"] == 0.0 or lad["w30"] == 0.0)
        target_risk, target_delta = u * lad["risk20"], u * lad["d20"]
        real_risk = n15 * lad["risk15"] + n30 * lad["risk30"]
        real_delta = n15 * lad["d15"] + n30 * lad["d30"]
        rows.append(dict(t0=str(tr.t0), units=float(u), w15=lad["w15"], w30=lad["w30"], n15=n15, n30=n30,
                         ladder_kind=lad["kind"], structural=structural,
                         rel_risk_dev=(real_risk - target_risk) / target_risk,
                         rel_delta_dev=(real_delta - target_delta) / abs(target_delta) if target_delta else float("nan"),
                         zero_leg=bool(not structural and (n15 < 1 or n30 < 1))))
    if not rows:
        return dict(entries=0, structural_single_tier_entries=0, two_tier_entries=0, zero_leg_entries=0), rows
    agg = dict(entries=len(rows),
               structural_single_tier_entries=int(sum(r["structural"] for r in rows)),
               two_tier_entries=int(sum(not r["structural"] for r in rows)),
               max_abs_rel_risk_dev=float(np.max(np.abs([r["rel_risk_dev"] for r in rows]))),
               median_abs_rel_risk_dev=float(np.median(np.abs([r["rel_risk_dev"] for r in rows]))),
               max_abs_rel_delta_dev=float(np.max(np.abs([r["rel_delta_dev"] for r in rows]))),
               median_abs_rel_delta_dev=float(np.median(np.abs([r["rel_delta_dev"] for r in rows]))),
               zero_leg_entries=int(sum(r["zero_leg"] for r in rows)),
               note="zero_leg_entries = 连续权重 > 0 但取整后不足 1 张的入场；权重为 0 的单档替换另计")
    return agg, rows


# ------------------------------------------------------------------ 主流程

def fee_units(env: Env) -> dict:
    """每张价差（两腿）的费用：与 g01 面板的 fee 字段一致（books.FEE × 2）。"""
    return {s: 2.0 * float(env.books.FEE.get(s, 0.65)) for s in ("IWM", "SPY")}


def fees(done: list, fee_unit: dict) -> dict:
    """费用对照：引擎按"1 组"计量、分层按 (w15+w30) 分摊；另给真实整数张计划（n15+n30 张价差）的费用。

    分层组合的每单位费用 = (w15+w30)×每张价差费用；权重和不必等于 1（匹配的是 risk 与 net Δ），
    所以这里把两口径都写出来，避免把"费用少收一点"误当收益。
    """
    units = ladder_units = engine = integer_plan = 0.0
    for tr, u in done:
        info = tr.info or {}
        f = fee_unit[info["sym"]]
        units += u
        lad = info.get("ladder")
        if lad:
            ladder_units += u
            engine += u * (lad["w15"] + lad["w30"]) * f
            integer_plan += (round(u * lad["w15"]) + round(u * lad["w30"])) * f
        else:
            engine += u * f
            integer_plan += u * f
    return dict(units=round(units, 6), ladder_units=round(ladder_units, 6),
                engine_fee=round(engine, 2), integer_plan_fee=round(integer_plan, 2))


class Log:
    """控制台 + run_log.txt 双写：运行日志随产物留在本目录。"""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.f = self.path.open("w", encoding="utf-8")

    def __call__(self, msg: str = ""):
        print(msg, flush=True)
        self.f.write(str(msg) + "\n")
        self.f.flush()

    def close(self):
        self.f.close()


def run(root: Path, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    log = Log(out / "run_log.txt")
    t_start = time.time()
    env = Env(root)
    fee_unit = fee_units(env)
    panel_fee = {round(float(p["fee"]), 9) for v in env.panel().values() for p in v.values()}
    assert panel_fee == {fee_unit["IWM"]}, (panel_fee, fee_unit)     # 面板费用口径 = 每张价差两腿
    log(f"# b2_ladder_research run {datetime.now(timezone.utc).isoformat(timespec='seconds')}")
    log(f"root={env.root}")
    log(f"out={out.resolve()}")
    log(f"python={sys.version.split()[0]} numpy={np.__version__} polars={pl.__version__}")
    log(f"fee/spread: IWM={fee_unit['IWM']} SPY={fee_unit['SPY']} (panel {sorted(panel_fee)})")
    log("network=denied (socket.connect/connect_ex raise); caches read-only; missing input fails closed")

    full_cal = env.local_daily("SPY").select("date")
    panels = {sl: load_panel(env, sl) for sl in SLIPS}     # pnl 与 slip 一致（入场现金流）
    panel = panels[0.5]                                    # 缺口 / 压力诊断只用同一个（与 slip 无关的字段）
    dlt = env.leg_delta()
    log(f"panel keys={len(panel)} rows={sum(len(v) for v in panel.values())} | leg_delta keys={len(dlt)}")

    # 未打补丁 B2 日历（固定；三个配置共用）
    env.fomc_patch(False)
    base_nopatch = {sl: load_all(env, sl) for sl in SLIPS}
    cal = calendar_of([x for ts in base_nopatch[0.5].values() for x in ts])
    assert cal[0] == date(2023, 6, 1) and cal[-1] == date(2026, 9, 23), (cal[0], cal[-1])
    log(f"calendar {cal[0]} → {cal[-1]} ({len(cal)} days); CAL_PATCH={[str(d) for d in CAL_PATCH]} in-process only")

    env.fomc_patch(True)
    results, curves, coverage, intdev, introws, gaps, fee_paid = [], [], [], {}, [], {}, {}
    int_results, int_curves, exec_rows, exec_sum = [], [], [], {}
    base_entries = {}
    for slip in SLIPS:
        base = load_all(env, slip)
        base_entries[str(slip)] = {n: len(ts) for n, ts in base.items()}
        log(f"slip={slip}: B2 entries {base_entries[str(slip)]} total={sum(base_entries[str(slip)].values())}")
        # 主结果：真实整数张执行（legacy + current_equity 敏感性）
        for case in CASES:
            itr = build_integer(env, case, slip, base, dlt, panels[slip])
            for mode in SIZING_MODES:
                for capital in CAPITALS:
                    eq, done, execs = portfolio_int(itr, cal, capital, mode, guard=case == "ladder_guard", slip=slip)
                    if case == "baseline" and mode == "legacy":
                        ref, _ = simulate(env, itr, cal, capital)
                        assert (eq["equity"] - ref["equity"]).abs().max() == 0, "portfolio_int != bt.portfolio"
                    m = metrics(env, eq, full_cal)
                    key = f"{case}|{capital}|{slip}|{mode}"
                    exec_sum[key] = exec_summary(execs)
                    exec_rows += [dict(case=case, capital=capital, slip=slip, sizing_mode=mode, **r) for r in execs]
                    int_results.append(dict(case=case, capital=capital, slip=slip, sizing_mode=mode, execution="integer",
                                            start=str(cal[0]), end=str(cal[-1]),
                                            cagr=m["cagr"], dd=m["dd"], sharpe_full=m["sharpe_full"], worst_m=m["worst_m"],
                                            IS=m["IS"], REP=m["REP"], IS_dd=m["IS_dd"], REP_dd=m["REP_dd"],
                                            trades=len(done), ladder_filled=exec_sum[key].get("ladder_filled", 0),
                                            peak_util=float(eq["util"].max()), IS_sh=m["IS_sh"], REP_sh=m["REP_sh"]))
                    int_curves.append(eq.with_columns(pl.lit(case).alias("case"), pl.lit(capital).alias("capital"),
                                                      pl.lit(slip).alias("slip"), pl.lit(mode).alias("sizing_mode")))
                    log(f"INT {case:13} ${capital:<8} slip={slip:.1f} {mode:14} CAGR={m['cagr']:.2%} DD={m['dd']:.2%} "
                        f"Sh={m['sharpe_full']:.3f} REP={m['REP']:.2%} fills={exec_sum[key].get('ladder_filled', 0)}"
                        f"/{exec_sum[key]['attempts']}")
        # 诊断：连续权重（分数张），不是可执行结果
        for case in CASES:
            trades, cov = build_case(env, case, slip, base, dlt, panels[slip])
            assert all(set(x.dates) <= set(cal) for x in trades)
            coverage += cov
            for capital in CAPITALS:
                eq, done = simulate(env, trades, cal, capital)
                m = metrics(env, eq, full_cal)
                row = dict(case=case, capital=capital, slip=slip, sizing_mode="legacy", execution="continuous_diagnostic",
                           start=str(cal[0]), end=str(cal[-1]),
                           cagr=m["cagr"], dd=m["dd"], sharpe_full=m["sharpe_full"], worst_m=m["worst_m"],
                           IS=m["IS"], REP=m["REP"], IS_dd=m["IS_dd"], REP_dd=m["REP_dd"],
                           trades=len(done), contracts=float(sum(float(u) for _, u in done)),
                           peak_util=float(eq["util"].max()), IS_sh=m["IS_sh"], REP_sh=m["REP_sh"],
                           P0=m["P0"], DEV=m["DEV"])
                results.append(row)
                curves.append(eq.with_columns(pl.lit(case).alias("case"), pl.lit(capital).alias("capital"),
                                              pl.lit(slip).alias("slip"), pl.lit("legacy").alias("sizing_mode")))
                agg, rows = integer_deviation(done)
                intdev[f"{case}|{capital}|{slip}"] = agg
                introws += [dict(case=case, capital=capital, slip=slip, **r) for r in rows]
                fee_paid[f"{case}|{capital}|{slip}"] = fees(done, fee_unit)
                log(f"CONT(diag) {case:13} ${capital:<8} slip={slip:.1f} CAGR={row['cagr']:.2%} DD={row['dd']:.2%} "
                    f"Sh={row['sharpe_full']:.3f} IS={row['IS']:.2%} REP={row['REP']:.2%} 笔={len(done)} "
                    f"fee={fee_paid[f'{case}|{capital}|{slip}']['engine_fee']:,.0f}")
        env.fomc_patch(False)
        env.fomc_patch(True)

    # 覆盖率 + 替换结构分类（identity = 0.15/0.30 与原结构落在同一挂牌行权价，唯一解退化为原件）
    cov_df = pl.DataFrame(coverage, infer_schema_length=None)   # 全量推断：前若干行是 baseline（扩展字段全 None）
    for case in CASES:
        for name in TARGETS:
            z = cov_df.filter((pl.col("case") == case) & (pl.col("stream") == name))
            kinds = {r["kind"]: int(r["len"]) for r in z.filter(pl.col("used") == "ladder")
                     .group_by(pl.col("ladder_kind").alias("kind")).agg(pl.len().alias("len")).iter_rows(named=True)}
            gaps[f"{case}|{name}"] = dict(
                entries=z.height,
                ladder_used=int(z.filter(pl.col("used") == "ladder").height),
                original_kept=int(z.filter(pl.col("used") == "original").height),
                baseline_used=int(z.filter(pl.col("used") == "baseline").height),
                ladder_kind=kinds,
                reasons={r["reason"]: int(r["len"]) for r in z.group_by("reason").agg(pl.len().alias("len")).iter_rows(named=True)})
    lad_df = cov_df.filter(pl.col("used") == "ladder")
    two_df = lad_df.filter(pl.col("ladder_kind") == "two_tier")
    wsum = lad_df["w15"] + lad_df["w30"]
    weight_summary = dict(
        replacements=int(lad_df.height),
        ladder_kind={k: int(v) for k, v in sorted(Counter(lad_df["ladder_kind"].to_list()).items())},
        w15_mean=float(lad_df["w15"].mean()) if lad_df.height else float("nan"),
        w30_mean=float(lad_df["w30"].mean()) if lad_df.height else float("nan"),
        weight_sum_mean=float(wsum.mean()) if lad_df.height else float("nan"),
        weight_sum_min=float(wsum.min()) if lad_df.height else float("nan"),
        weight_sum_max=float(wsum.max()) if lad_df.height else float("nan"),
        two_tier_entries=int(two_df.height),
        two_tier_w15_mean=float(two_df["w15"].mean()) if two_df.height else float("nan"),
        two_tier_w30_mean=float(two_df["w30"].mean()) if two_df.height else float("nan"),
        note="identity = 解落在单档且合约与原结构完全相同（等价于没换）；权重不必和为 1（约束是 risk 与 net Δ）；"
             "每单位组合费用 = (w15+w30)×每张价差费用，见 fees")
    # Delta 缺口证据（缺哪条腿 + 缺腿时的真实 bid）
    gap_rows, total_entries = [], 0
    for wd, name in ((4, "iwm_fri1_w4"), (0, "iwm_mon1_w4")):
        for t0, p20 in sorted(panel[(wd, 1, 0.20, 0.04)].items()):
            total_entries += 1
            p15, p30 = panel[(wd, 1, 0.15, 0.04)].get(t0), panel[(wd, 1, 0.30, 0.04)].get(t0)
            miss = []
            for tag, k in (("s15", p15["Ks"]), ("l15", p15["Kl"]), ("s30", p30["Ks"]), ("l30", p30["Kl"]),
                           ("s20", p20["Ks"]), ("l20", p20["Kl"])):
                rec = dlt.get((t0, p20["E"], "P", float(k)))
                if rec is None or rec[0] is None:
                    miss.append(f"{tag}@{float(k):g}(bid={'absent' if rec is None else f'{rec[1]:g}'})")
            if miss:
                gap_rows.append(dict(stream=name, t0=str(t0), missing=";".join(miss)))
    # 缺口诊断（只统计，不产生任何权益结果）：仅用短腿 Delta 的解（面板 dS = 短腿 |Δ|，不是净 Δ）
    proxy = []
    for wd, name in ((4, "iwm_fri1_w4"), (0, "iwm_mon1_w4")):
        ok = infeas = 0
        for t0, p20 in sorted(panel[(wd, 1, 0.20, 0.04)].items()):
            p15, p30 = panel[(wd, 1, 0.15, 0.04)].get(t0), panel[(wd, 1, 0.30, 0.04)].get(t0)
            r15, r30, r20 = (spread_risk(p, 0.5) for p in (p15, p30, p20))
            d15, d30, d20 = (-abs(float(p15["dS"][0])), -abs(float(p30["dS"][0])), -abs(float(p20["dS"][0])))
            det = r15 * d30 - r30 * d15
            w15 = (r20 * d30 - r30 * d20) / det if abs(det) > 1e-12 else float("nan")
            w30 = (r15 * d20 - r20 * d15) / det if abs(det) > 1e-12 else float("nan")
            if np.isfinite([w15, w30]).all() and w15 >= 0 and w30 >= 0:
                ok += 1
            else:
                infeas += 1
        proxy.append(dict(stream=name, entries=ok + infeas, solvable=ok, infeasible=infeas))

    # 写出
    rcols = sorted(c for c in curves[0].columns if c.startswith("r_"))
    daily = pl.concat(curves, how="diagonal_relaxed").select(
        "case", "capital", "slip", "sizing_mode", "date", "equity", "util", *rcols)
    daily.write_csv(out / "daily_equity_continuous_diagnostic.csv")
    pl.concat(int_curves, how="diagonal_relaxed").select(
        "case", "capital", "slip", "sizing_mode", "date", "equity", "util", *rcols).write_csv(out / "daily_equity.csv")
    pl.DataFrame(exec_rows, infer_schema_length=None).write_csv(out / "execution.csv")
    cov_df.write_csv(out / "coverage.csv")
    cov_df.filter(pl.col("used") == "ladder").select(
        "case", "stream", "t0", "ladder_kind", "w15", "w30", "residual_risk", "residual_delta",
        "stress_worst_extra", "stress_worst_drop", "guard_reject").write_csv(out / "solutions.csv")
    stress_all = []
    for slip in SLIPS:
        for name in TARGETS:
            s = env.strategy.STREAMS[name]
            pan_s = panels[slip]
            for t0, p20 in sorted(pan_s[(s.weekday, s.h, 0.20, 0.04)].items()):
                p15, p30 = pan_s[(s.weekday, s.h, 0.15, 0.04)].get(t0), pan_s[(s.weekday, s.h, 0.30, 0.04)].get(t0)
                sol = solve_entry(p20, p15, p30, dlt, slip)
                if not sol.ok:
                    continue
                for z in stress_drops(p20, p15, p30, sol.w15, sol.w30, slip)["rows"]:
                    stress_all.append(dict(stream=name, slip=slip, t0=str(t0), drop=z["drop"], orig_pnl=z["orig_pnl"],
                                           ladder_pnl=z["ladder_pnl"], extra=z["extra"], extra_pct=z["extra_pct"],
                                           risk20=spread_risk(p20, slip), w15=sol.w15, w30=sol.w30))
    pl.DataFrame(stress_all).write_csv(out / "stress.csv")
    pl.DataFrame(gap_rows, schema={"stream": pl.String, "t0": pl.String, "missing": pl.String}).write_csv(out / "gap_evidence.csv")
    pl.DataFrame(introws).write_csv(out / "integer_deviation.csv")

    env.strategy._FOMC = None
    out_files = ("daily_equity.csv", "daily_equity_continuous_diagnostic.csv", "execution.csv", "coverage.csv", "solutions.csv", "stress.csv", "gap_evidence.csv", "integer_deviation.csv")
    worst = min(stress_all, key=lambda r: r["extra"]) if stress_all else None
    best = max(stress_all, key=lambda r: r["extra"]) if stress_all else None
    result = dict(
        agent_proposed_status=(
            "candidate_evidence_only: the three frozen configurations (baseline / ladder_match / ladder_guard) were run on the "
            "frozen B2 calendar; the 0.15/0.30-delta 4% ladder replaces the 0.20-delta 4% IWM streams only where the real "
            "quote-derived net delta of all four legs (and of the original long wing) is available; every unmatched, "
            "singular, negative-weight or guard-rejected entry keeps the original trade. Final verifier_status is owned by the "
            "parent verifier; no B2 upgrade or new-OOS claim is made here."),
        generated_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        elapsed_s=round(time.time() - t_start, 3),
        root=str(env.root), out_dir=str(out),
        calendar=dict(start=str(cal[0]), end=str(cal[-1]), patch=[str(d) for d in CAL_PATCH],
                      source="B2 trade dates from the unpatched calendars; shared by all three configurations"),
        conventions=dict(engine="bt.portfolio (legacy sizing)", risk_frac=0.1, max_util=1.0, integer=True,
                         interest=False, fee="books.FEE default 0.65 per leg per contract",
                         fee_per_spread=fee_unit, sizing_mode="legacy", slips=list(SLIPS), capitals=list(CAPITALS),
                         segments="IS <= 2025-09-24, REP >= 2025-09-25 (already inspected; not a new OOS)",
                         stress="static expiry scenario at the entry-day implied forward; not historical option MTM",
                         log="run_log.txt (console mirror)",
                         timing="portfolio sizes on the previous day's equity (legacy)"),
        delta_basis=dict(
            panel_field="g01 panel dS = |forward delta of the short leg|, Black-76 solved from real EOD quotes in chain.py; "
                       "the panel stores no wing delta and no target delta is used as a real delta",
            net_delta="sum qty*delta over all four ladder legs read per leg from _enriched/IWM_dte50.parquet; wing deltas are NaN "
                      "whenever the wing bid is 0 (free-tier EOD has no greeks)",
            rule="all four ladder legs plus the original long wing need a finite quote-derived delta, else keep the original trade",
            missing_leg_tag="the fallback reason names the exact leg(s) whose cached delta is missing (s15/l15/s30/l30/s20/l20)",
            verification="test_run.test_net_delta_uses_per_leg_cached_greeks recomputes every solved net delta from the per-leg "
                         "parquet rows and asserts it differs from the panel's short-leg |dS| and from any target delta"),
        stream_entries=base_entries,
        results=int_results,
        results_note=("results = 主结果：真实整数张执行（portfolio_int；分层按实际 n15/n30 张记 P&L、占用风险、费用；"
                      "ladder_guard 在整数张 + 实际费用下复检五档到期情景；legacy 与 current_equity 各自对照同口径 baseline）。"
                      "continuous_diagnostic = 连续权重分数张，只作诊断，不是可执行结果。"),
        execution_summary=exec_sum,
        continuous_diagnostic=results,
        coverage=gaps,
        weight_summary=weight_summary,
        fees=fee_paid,
        delta_gap_summary=dict(
            total_panel_entries_ungated=total_entries, entries_with_missing_leg_delta=len(gap_rows),
            basis="ungated g01 panel dates of the two target streams (both slips share one panel); coverage.csv counts the gated entries",
            proxy_short_leg_only_solve=proxy,
            note="proxy rows are gap evidence only (short-leg |dS| used as a stand-in): no equity curve was produced from that basis"),
        integer_deviation=intdev,
        stress_extra_summary=dict(
            entries=int(len({(r["stream"], r["slip"], r["t0"]) for r in stress_all})), rows=len(stress_all),
            pooled_worst_extra=(worst["extra"] if worst else float("nan")),
            pooled_worst_extra_pct=(worst["extra_pct"] if worst else float("nan")),
            pooled_worst_at=({k: worst[k] for k in ("stream", "slip", "t0", "drop")} if worst else None),
            pooled_best_extra=(best["extra"] if best else float("nan")),
            pooled_best_extra_pct=(best["extra_pct"] if best else float("nan")),
            pooled_best_at=({k: best[k] for k in ("stream", "slip", "t0", "drop")} if best else None),
            note="extra = ladder − original expiry P&L at F·(1−drop), per 1 unit of the risk-matched package (same slip); "
                 "worst = the most negative drop, best = the most favourable one; static expiry scenario, not MTM"),
    )
    (out / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    for f in (*out_files, "results.json"):
        p = out / f
        log(f"OUT {f:24s} {p.stat().st_size:>10d} B")
    log(f"elapsed {time.time() - t_start:.1f}s")
    log(f"STATUS {result['agent_proposed_status']}")
    log("verifier_status is owned by the parent verifier and is NOT produced here")
    log.close()
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    ap.add_argument("--out", type=Path, default=HERE)
    a = ap.parse_args()
    run(a.root, a.out)


if __name__ == "__main__":
    main()
