"""到期日买回带宽度做成动态的并量化：固定 b = 0.25%（strategy.EXPIRY_BAND）能不能被"随波动率缩放"的带宽或报价隐含的触发打败。

规则（所有策略共用）：到期日决策时点的现价 spot 满足 K_l < spot < K_s·(1 + b_t) 就只买回短腿，长腿让它作废；
Z0（两腿价外）、Z3（两腿价内）不动（IBKR 行权 / 被指派 $0 佣金）。只对 IWM / SPY；RUTW 补位单现金结算，不动。
成本 = MIN 模型：按到期日 EOD 盘口 mid + slip·hs 买回短腿，100·(价格 − max(K_s − S, 0)) + $0.65（slip 0.5 与 1.0；缺盘口只记佣金）。

决策现价的代理（关键假设）：免费档历史日内只有 1h bar（自 2023-11-06），bar 起点是 :30，所以决策现价 = 到期日 15:30 bar 的 open
（≈ 15:30 ET，比真实的 15:50 早 20 分钟，噪声更大、更悲观；最近 59 个交易日的 5m 线用来量这个差距）。2023-11 之前的交易没有日内数据，
所有策略都保持原样（HOLD），对各策略同样处理，所以绝对成本略低估约 9%，比较不受影响。
EOD 盘口（Theta）是收盘后的快照，不是 15:50 的盘口：对"事后价外"的买回，EOD 价格（≈ 一两分钱）低估了 15:50 的真实买回价，成本偏低。

策略与参数
  F   固定 b ∈ {0, 0.05%, 0.1%, 0.15%, 0.2%, 0.25%, 0.35%, 0.5%, 1%}（前沿基线）。
  V1  隐含波动率缩放：b_t = k·(VIX_t/100)·√(h/(252·6.5))，h = 1.75 小时（15:45 → 17:30 行权截止），k ∈ {0.25 … 4}；VIX_t = 当日收盘 VIX。
  V2  已实现波动率缩放：同形式，σ = 到期日前 10 个交易日日收盘对数收益的年化标准差（IWM / SPY 各自）。
  V2i 同形式，σ = 当日 1h bar 的 open 序列（9:30 … 15:30，6 个小时收益）年化已实现波动，下限 0.5 × 10 日 σ。
  V3  报价隐含：short 腿到期日 EOD mid ≥ m（m ∈ $0.01 … 0.10）且 S > K_l，或 K_l < spot < K_s 就买回。注意 EOD 盘口含收盘价信息，
      是事后（oracle）信号，实盘不可得，只是"市场对钉住概率的定价"上界参照；EOD 盘口是 17:15 左右的快照，可能陈旧。
  V4  事件感知：V1，但"已知盘后有风险"的到期日 k 翻倍。events.parquet 只有 FOMC（14:00）与 CPI（8:30），都不在 15:45 之后，
      没有盘后事件；改用 data/yf/earnings.parquet 里当日盘后（hr ≥ 16）发财报的 AAPL / MSFT / NVDA / AMZN / GOOGL / META / TSLA 代表盘后风险日。

评价
  (a) 残留盘后穿价：没被买回、收盘 S >= K_s 的单里，盘后 P17（17:00 bar open）< K_s（P17 事件）/ AH_min < K_s（实体口径，见 expiry_rule.py）；
  (b) 没被买回的单里，收盘落在 (K_l, K_s) 的 = 已实现漏单（实盘会被交割）；预期漏单 = Σ P(K_l < 收盘 < K_s | spot)，
      P 用 15:30 bar（15:30 → 16:00）收益 / σ30 的经验分布（σ30 = VIX/100·√(0.5/(252·6.5))，各标的自己的历史，2023-11 起约 700 天），
      iid、按当日 VIX 缩放；比 5m 的 15:50→16:00（只有 59 天）样本大 12 倍，且与 15:30 决策代理一致；
  (c) 账户影响：$25k、slip 0.5、README 日历、A5 / C80 / B4 的 ΔCAGR / ΔDD（前沿）；最终入选者再跑 12 + 8 个条件。
风险 = P17 穿价数 + 预期漏单；成本 = 账户 ΔCAGR（相对 HOLD）。选择只用样本内（到期日 ≤ 2025-09-24，IS），REP（之后）单独报告。
输出 out/expiry_dyn_{frontier,picks}.csv。
"""
from __future__ import annotations

import sys
from dataclasses import replace
from functools import lru_cache
from multiprocessing import Pool

import numpy as np
import polars as pl

import common as C
import expiry as X
import expiry_rule as R
import feedback as FB
import gapfill as GF
import transfer as TR

sys.path.insert(0, str(C.OPT / "r1_robust"))

import books  # noqa: E402

TIERS3 = ("A5", "C80", "B4")
CUT = C.CUT                                  # 2025-09-24：IS / REP 分界（按到期日）
KS = (0.25, 0.35, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 4.0)
POL = {"F": (0.0, 0.0005, 0.001, 0.0015, 0.002, 0.0025, 0.0035, 0.005, 0.01), "V1": KS, "V2": KS, "V2i": KS,
       "V3": (0.01, 0.02, 0.03, 0.05, 0.075, 0.10), "V4": KS}
H_HOURS = 1.75
UNIT = np.sqrt(H_HOURS / (252 * 6.5))
SIG30 = np.sqrt(0.5 / (252 * 6.5))
MEGA = ("AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA")
COND0 = ("readme", 0.5, 25_000)


# ---------------------------------------------------------------- 特征与决策
@lru_cache(maxsize=None)
def _vix() -> dict:
    return {d: s["vix"] for d, s in C.sig().items() if s.get("vix") is not None}


@lru_cache(maxsize=None)
def _evt() -> frozenset:
    e = pl.read_parquet(C.data.YF / "earnings.parquet").filter(pl.col("sym").is_in(MEGA) & (pl.col("hr") >= 16))
    return frozenset(e["d"].to_list())


@lru_cache(maxsize=None)
def _closes(sym: str) -> tuple:
    d = C.yf_daily(sym).sort("date")
    return tuple(d["date"].to_list()), np.log(np.array(d["close"].to_list(), float))


@lru_cache(maxsize=None)
def rec(sym: str, E):
    """到期日特征：spot（15:30 bar open）、VIX、10 日 σ、当日 1h 已实现 σ、盘后风险日；缺日内数据 → None。"""
    f = R.feats(sym).get(E)
    if not f or "o1530" not in f or "p17" not in f or E not in _vix():
        return None
    ds, lc = _closes(sym)
    i = int(np.searchsorted(np.array(ds, dtype="datetime64[D]"), np.datetime64(E)))
    s10 = float(np.std(np.diff(lc[max(i - 10, 0):i]), ddof=1) * np.sqrt(252)) if i >= 8 else np.nan
    ops = [f.get(f"o{h}30") for h in range(9, 16)]
    sid = float(np.std(np.diff(np.log(ops)), ddof=1) * np.sqrt(252 * 6.5)) if all(o is not None for o in ops) else np.nan
    if not np.isfinite(s10):
        return None
    sid = max(sid, 0.5 * s10) if np.isfinite(sid) else s10
    return dict(spot=f["o1530"], p17=f["p17"], ah_min=f["ah_min"], vix=_vix()[E], s10=s10, sid=sid, evt=E in _evt())


def band(pol: str, par: float, r: dict) -> float:
    if pol == "F":
        return par
    if pol == "V1":
        return par * r["vix"] / 100 * UNIT
    if pol == "V4":
        return (2 * par if r["evt"] else par) * r["vix"] / 100 * UNIT
    return par * (r["s10"] if pol == "V2" else r["sid"]) * UNIT


def decide(pol: str, par: float, sym: str, E, Ks: float, Kl: float):
    """True = 买回短腿；None = 无日内数据（保持 HOLD）。"""
    if pol == "hold" or sym == "RUTW":
        return False
    r = rec(sym, E)
    if r is None:
        return None
    spot = r["spot"]
    if pol == "V3":
        if Kl < spot < Ks:
            return True
        q, S = X.quotes(sym).get((E, Ks)), X.settle(sym).get(E)
        return bool(X._ok(q) and S is not None and S > Kl and (q[0] + q[1]) / 2 >= par - 1e-12)
    return bool(Kl < spot < Ks * (1 + band(pol, par, r)))


@lru_cache(maxsize=None)
def buy_cost(sym: str, E, Ks: float, Kl: float, slip: float) -> float:
    """买回短腿的成本（MIN 模型，不看区间）。"""
    S = X.settle(sym).get(E)
    fee = books.FEE.get(sym, 0.65)
    q = X.quotes(sym).get((E, Ks))
    if S is None or not X._ok(q):
        return fee
    iv = max(Ks - S, 0.0)
    return 100 * ((q[0] + q[1]) / 2 + slip * (q[1] - q[0]) / 2 - iv) + fee


def adjust(trs, sym, slip, pol, par):
    if pol == "hold":
        return trs
    out = []
    for tr in trs:
        if tr.exit == "expiry":
            s = sym[tr.info["stream"]]
            ks, kl = X.strikes(tr)
            E = tr.legs[0].exp
            if decide(pol, par, s, E, ks, kl):
                pnl = tr.pnl.copy()
                pnl[-1] -= buy_cost(s, E, ks, kl, slip)
                tr = replace(tr, pnl=pnl)
        out.append(tr)
    return out


# ---------------------------------------------------------------- 风险（逐笔，与账户无关）
@lru_cache(maxsize=None)
def zsample(sym: str) -> np.ndarray:
    """15:30 bar（15:30 → 16:00）收益 / σ30 的经验分布，σ30 = VIX/100·√(0.5/(252·6.5))。"""
    d = R.yfdata.yf_intraday(sym, "1h", refresh=False).with_columns(
        pl.col("ts").dt.date().alias("d"), pl.col("ts").dt.hour().alias("hh"), pl.col("ts").dt.minute().alias("mm"))
    b = d.filter((pl.col("hh") == 15) & (pl.col("mm") == 30))
    z = [(c / o - 1) / (_vix()[dd] / 100 * SIG30) for dd, o, c in zip(b["d"], b["open"], b["close"]) if dd in _vix()]
    return np.sort(np.array(z))


def p_miss(sym: str, r: dict, Ks: float, Kl: float) -> float:
    zs, sg = zsample(sym), r["vix"] / 100 * SIG30
    F = lambda K: np.searchsorted(zs, (K / r["spot"] - 1) / sg, side="right") / len(zs)  # noqa: E731
    return max(F(Ks) - F(Kl), 0.0)


def risk_table(h: list[dict]) -> pl.DataFrame:
    """h = 持有到期的 IWM / SPY 交易（流 × 日），含 sym, E, Ks, Kl, S。"""
    rows = []
    for pol, pars in POL.items():
        for par in pars:
            acc = {seg: dict(n=0, nbb=0, unnec=0, cross_p17=0, cross_ah=0, miss_real=0, exp_miss=0.0, c05=0.0, c10=0.0) for seg in ("is", "rep")}
            for t in h:
                r = rec(t["sym"], t["E"])
                if r is None:
                    continue
                a = acc["is" if t["E"] <= CUT else "rep"]
                a["n"] += 1
                if decide(pol, par, t["sym"], t["E"], t["Ks"], t["Kl"]):
                    a["nbb"] += 1
                    a["unnec"] += t["S"] >= t["Ks"]
                    a["c05"] += buy_cost(t["sym"], t["E"], t["Ks"], t["Kl"], 0.5)
                    a["c10"] += buy_cost(t["sym"], t["E"], t["Ks"], t["Kl"], 1.0)
                    continue
                if t["S"] >= t["Ks"]:
                    a["cross_p17"] += r["p17"] < t["Ks"]
                    a["cross_ah"] += r["ah_min"] < t["Ks"]
                elif t["S"] > t["Kl"]:
                    a["miss_real"] += 1
                a["exp_miss"] += p_miss(t["sym"], r, t["Ks"], t["Kl"])
            row = dict(family=pol, param=par)
            for seg, a in acc.items():
                row.update({f"{k}_{seg}": v for k, v in a.items()})
                row[f"risk_{seg}"] = a["cross_p17"] + a["exp_miss"]
            rows.append(row)
    return pl.DataFrame(rows)


# ---------------------------------------------------------------- 账户
def one(args):
    tier, pol, par, (basis, slip, cap) = args
    lib = TR._lib()
    S = lib.S
    tr, sym = FB.build(dict(S.TIERS[tier]), slip, lib.Gates(basis=basis), False, 99)
    spot = {**lib.SPOT, "RUTW": {r["date"]: float(r["close"]) for r in C.yf_daily("^RUT").iter_rows(named=True)}}
    eq, done, cut = GF.portfolio_tail(adjust(tr, sym, slip, pol, par), lib.CAL, 0.1, cap, spot, sym,
                                      S.tail_scen(tier), S.TAIL_CAP.get(tier))
    m = lib.metrics(eq.with_columns(pl.col("equity") / cap))
    return dict(tier=tier, family=pol, param=par, basis=basis, slip=slip, capital=cap, n=len(done), **m)


def one_kind(args):
    """gapfill 口径：FB.build(fill=True)。"""
    tier, pol, par, (basis, slip, cap) = args
    lib = TR._lib()
    S = lib.S
    tr, sym = FB.build(dict(S.TIERS[tier]), slip, lib.Gates(basis=basis), True, 99)
    spot = {**lib.SPOT, "RUTW": {r["date"]: float(r["close"]) for r in C.yf_daily("^RUT").iter_rows(named=True)}}
    eq, done, cut = GF.portfolio_tail(adjust(tr, sym, slip, pol, par), lib.CAL, 0.1, cap, spot, sym,
                                      S.tail_scen(tier), S.TAIL_CAP.get(tier))
    m = lib.metrics(eq.with_columns(pl.col("equity") / cap))
    return dict(tier=tier, family=pol, param=par, basis=basis, slip=slip, capital=cap, n=len(done), **m)


def main():
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(250); pl.Config.set_tbl_cols(60)
    t = X.trade_table()
    h = [r for r in R.held_trades(t).to_dicts() if r["sym"] in ("IWM", "SPY")]
    print(f"持有到期 IWM/SPY 流×日 {len(h)} 笔，有日内特征 {sum(rec(r['sym'], r['E']) is not None for r in h)} 笔；"
          f"盘后财报风险日（MEGA）{len(_evt())} 个，events.parquet 的 kind 只有 FOMC / CPI（不在 15:45 之后）。")
    # 决策现价代理核对：最近 5m 窗口里 15:50 价 vs 15:30 bar open
    chk = []
    for s in ("IWM", "SPY"):
        d = R.yfdata.yf_intraday(s, "5m", refresh=False).with_columns(
            pl.col("ts").dt.date().alias("d"), pl.col("ts").dt.hour().alias("hh"), pl.col("ts").dt.minute().alias("mm"))
        p50 = {r["d"]: r["close"] for r in d.filter((pl.col("hh") == 15) & (pl.col("mm") == 45)).iter_rows(named=True)}
        v = np.array([abs(p50[dd] / f["o1530"] - 1) for dd, f in R.feats(s).items() if dd in p50 and "o1530" in f])
        chk.append(f"{s} n={len(v)} |P1550/o1530−1| 中位 {np.median(v):.4%} p95 {np.quantile(v, 0.95):.4%}")
    print("决策代理核对（5m 窗口）：", "；".join(chk))
    rt = risk_table(h)

    jobs = [(tier, "hold", 0.0, COND0) for tier in TIERS3] + [(tier, pol, par, COND0) for tier in TIERS3 for pol, ps in POL.items() for par in ps]
    with Pool(6) as pool:
        rows = []
        for i, r in enumerate(pool.imap_unordered(one, jobs), 1):
            rows.append(r)
            if i % 20 == 0:
                print(f"前沿账户 {i}/{len(jobs)}", flush=True)
    acc = pl.DataFrame(rows)
    hold = acc.filter(pl.col("family") == "hold").select("tier", pl.col("cagr").alias("c0"), pl.col("dd").alias("d0"), pl.col("IS").alias("i0"), pl.col("REP").alias("r0"))
    a = acc.filter(pl.col("family") != "hold").join(hold, on="tier").with_columns(
        ((pl.col("cagr") - pl.col("c0")) * 100).alias("dc"), ((pl.col("dd") - pl.col("d0")) * 100).alias("ddd"),
        ((pl.col("IS") - pl.col("i0")) * 100).alias("dc_is"), ((pl.col("REP") - pl.col("r0")) * 100).alias("dc_rep"))
    w = a.pivot(on="tier", index=["family", "param"], values=["dc", "ddd", "dc_is", "dc_rep"])
    fr = rt.join(w, on=["family", "param"]).with_columns(
        pl.concat_list([f"dc_{x}" for x in TIERS3]).list.median().alias("cost_med"),
        pl.concat_list([f"dc_is_{x}" for x in TIERS3]).list.median().alias("cost_is"),
        pl.concat_list([f"dc_rep_{x}" for x in TIERS3]).list.median().alias("cost_rep"))
    fr.write_csv(C.OUT / "expiry_dyn_frontier.csv")

    show = ["family", "param", "n_is", "nbb_is", "unnec_is", "cross_p17_is", "miss_real_is", "exp_miss_is", "risk_is", "cost_is",
            "nbb_rep", "cross_p17_rep", "miss_real_rep", "exp_miss_rep", "risk_rep", "cost_rep", "cost_med"]
    print("\n=== 成本–风险前沿（cost = ΔCAGR pp vs HOLD，A5/C80/B4 中位；risk = P17 穿价 + 预期漏单）===")
    print(fr.select(show).with_columns([pl.col(c).round(2) for c in show if c.startswith(("exp_miss", "risk", "cost"))]).sort("family", "param"))

    # 选择：只用 IS——每个族里 IS 风险 ≤ F(0.25%) 的 IS 风险的参数中，IS 成本最小（ΔCAGR 最大）
    base = fr.filter((pl.col("family") == "F") & (pl.col("param") == 0.0025)).row(0, named=True)
    picks = []
    for fam in POL:
        c = fr.filter((pl.col("family") == fam) & (pl.col("risk_is") <= base["risk_is"] + 1e-9))
        c = c if not c.is_empty() else fr.filter(pl.col("family") == fam).sort("risk_is").head(1)
        picks.append(c.sort("cost_is", descending=True).row(0, named=True))
    pk = pl.DataFrame(picks)
    # 支配判定（相对 F 0.25%）：IS 与 REP 都满足 风险不更大 且 成本不更高，且至少一项严格
    pk = pk.with_columns(
        ((pl.col("risk_is") <= base["risk_is"] + 1e-9) & (pl.col("risk_rep") <= base["risk_rep"] + 1e-9)
         & (pl.col("cost_is") >= base["cost_is"] - 1e-9) & (pl.col("cost_rep") >= base["cost_rep"] - 1e-9)
         & ((pl.col("risk_is") < base["risk_is"] - 1e-9) | (pl.col("risk_rep") < base["risk_rep"] - 1e-9)
            | (pl.col("cost_is") > base["cost_is"] + 1e-9) | (pl.col("cost_rep") > base["cost_rep"] + 1e-9))).alias("dominates_F25"))
    sel = [(r["family"], r["param"]) for r in pk.to_dicts()]
    if ("F", 0.0025) not in sel:
        sel.append(("F", 0.0025))
    conds_all = [("readme", c) for c in FB.README12] + [("gapfill", c) for c in GF.CONDS]
    jobs2 = [(tier, "hold", 0.0, c, kd) for tier in TIERS3 for kd, c in conds_all] + \
            [(tier, fam, par, c, kd) for tier in TIERS3 for fam, par in sel for kd, c in conds_all]
    with Pool(6) as pool:
        rows2 = []
        for i, r in enumerate(pool.imap_unordered(one2, jobs2), 1):
            rows2.append(r)
            if i % 60 == 0:
                print(f"入选者账户 {i}/{len(jobs2)}", flush=True)
    a2 = pl.DataFrame(rows2)
    key = ["tier", "basis_kind", "basis", "slip", "capital"]
    h0 = a2.filter(pl.col("family") == "hold").select(*key, pl.col("cagr").alias("c0"), pl.col("dd").alias("d0"))
    d2 = a2.filter(pl.col("family") != "hold").join(h0, on=key).with_columns(((pl.col("cagr") - pl.col("c0")) * 100).alias("dc"),
                                                                              ((pl.col("dd") - pl.col("d0")) * 100).alias("ddd"))
    med = d2.group_by("family", "param", "tier", "basis_kind").agg(pl.len().alias("n_cond"), pl.col("dc").median(), pl.col("ddd").median())
    med.write_csv(C.OUT / "expiry_dyn_cond_medians.csv")
    pk = pk.join(med.pivot(on=["tier", "basis_kind"], index=["family", "param"], values=["dc", "ddd"]), on=["family", "param"], how="left")
    pk.write_csv(C.OUT / "expiry_dyn_picks.csv")
    print("\n=== 入选者（IS 选）：风险与成本 ===")
    print(pk.select("family", "param", "dominates_F25", "nbb_is", "cross_p17_is", "exp_miss_is", "risk_is", "cost_is", "nbb_rep", "cross_p17_rep",
                    "exp_miss_rep", "risk_rep", "cost_rep").with_columns(pl.col("exp_miss_is", "risk_is", "cost_is", "exp_miss_rep", "risk_rep", "cost_rep").round(2)))
    print("\n=== 入选者：12 + 8 条件配对 Δ 中位数 pp（ΔCAGR / ΔDD）===")
    for fam, par in sel:
        g = med.filter((pl.col("family") == fam) & (pl.col("param") == par))
        print(f"  {fam:3s} {par:<7}", "  ".join(f"{r['tier']}/{r['basis_kind'][:2]}: {r['dc']:6.1f}/{r['ddd']:5.2f}" for r in g.sort("basis_kind", "tier").to_dicts()))
    print("\n=== $25k slip 0.5 README 日历 cagr/dd（入选者）===")
    x = a2.filter((pl.col("basis_kind") == "readme") & (pl.col("basis") == "readme") & (pl.col("slip") == 0.5) & (pl.col("capital") == 25_000))
    for tier in TIERS3:
        g = x.filter(pl.col("tier") == tier)
        print(f"  {tier:4s}", "  ".join(f"{r['family']}{r['param']}: {r['cagr']:.1%}/{r['dd']:.2%}" for r in g.sort("family", "param").to_dicts()))


def one2(args):
    tier, pol, par, c, kd = args
    r = (one_kind if kd == "gapfill" else one)((tier, pol, par, c))
    r["basis_kind"] = kd
    return r


if __name__ == "__main__":
    main()
