"""到期日处理成本：回测把"持有到期"的价差按结算价内在价值平仓、零佣金、零滑点；README 的规则却写着到期日短腿价内或离现价
不到 0.5% 就在收盘前整单平掉。这里只用本地已缓存的真实 ThetaData 到期日 EOD 盘口，量出回测漏掉的这部分成本。

对象：A5 / C80 / C / B4 / B4X 里所有持有到期（trade.exit == "expiry"，非止盈）的 IWM、SPY 价差，以及补缺口口径里的 RUTW 价差。
结算价 S = yfinance 不复权收盘（books.settle_prices，与回测的 final 同一份）；K_s、K_l = 短 / 长腿行权价；
到期日 EOD 盘口 = enriched 缓存里 date == expiration 的 put 行（bid / ask；缺行或 ask <= 0 记"缺盘口"，退回内在价值 + 佣金，计数）。

两个成本模型（每张价差、美元、相对回测的内在价值结算，正 = 多付）：
  RULE       README 写法：S <= 1.005·K_s 就整单平：按 mid + slip·hs 买回短腿、按 mid − slip·hs 卖出长腿（hs = 半价差），
             两腿各付 fee（books.FEE，默认 $0.65）；成本 = 100·(平仓借方 − 内在价值价差) + 两腿佣金。否则 0。
  PRACTICAL  S < K_l（两腿都价内）：不平，按行权 / 被指派佣金代理每个价内腿 $0.65，共 2 腿；
             elif S <= 1.005·K_s：只买回短腿（mid + slip·hs，+ 佣金），长腿 bid > 0 才按 mid − slip·hs 卖出（+ 佣金），
             bid = 0 就让它作废；否则 0。（按构造，不平的短腿一定价外，没有"短腿价内未平"的情形。）
分解模型（同一触发 / 不同定价，用来拆开 RULE 里哪部分是确定的）：
  FEE        触发同 RULE（S <= 1.005·K_s），成本 = 只有佣金（2 × fee），即假设恰好按内在价值成交。README 规则下确定要付的下限。
  ANCHOR     触发同 RULE，每腿按内在价值 ± slip·hs 定价（买回短腿 = 内在 + slip·hs；卖出长腿 = max(内在 − slip·hs, 0)），
             去掉 mid 相对内在价值的噪声 / 偏差，只留买卖价差穿越；佣金同 RULE。
  RULE_ITM   定价同 RULE，触发只有 S < K_s（短腿价内）；近价外的短腿（K_s <= S <= 1.005·K_s）让它作废，无成本。
  RUTW（补缺口里的 IWM 替身，现金结算欧式指数期权，不适用到期日平仓，宽指数价差会高估 IWM 规模的成本）：所有模型只给 FEE 成本
  （books.FEE 对 RUTW 无单列，用默认 $0.65 / 腿；PRACTICAL 里长腿佣金只在其到期日 bid > 0 时计）；
  按 RUTW 盘口算出的原成本留在 expiry_trades.csv 的 cost_*_q 列，只作诊断。短 / 长腿按 leg.qty 符号识别，并断言 K_s > K_l。
  触发拆分：(a) 短腿价内 S < K_s，(b) 近价外 K_s <= S <= 1.005·K_s；逐流报占持有到期的比例与各自的 RULE 平均成本。
账户影响：每笔受影响交易的最后一个 pnl 元素减去该成本（仓位仍用 tr.risk，只改盈亏），重跑组合：
  README 口径 12 个条件（日历 readme / patched × slip 0.5 / 1.0 × $25k / $100k / $1M），
  补缺口口径 8 个条件（gapfill.CONDS，$100k / $1M）。成本模型里的 slip = 该条件的 slip。
输出 out/expiry_trades.csv（逐笔）、out/expiry_streams.csv（逐流）、out/expiry_accounts.csv（档位 × 口径 × 条件 × 模型）。

注意：用 EOD 收盘盘口代替约 15:50 的决策时点，免费档没有日内数据，到期日 15:50 的真实盘口价差通常比收盘宽或窄不可知；
收盘后行权 / 指派风险（after-hours exercise、pin risk）没有定价；到期日 EOD 盘口若陈旧，会让平仓成本偏离，下面会报 (mid − 内在价值) 分位数。
"""
from __future__ import annotations

import sys
from dataclasses import replace
from functools import lru_cache
from multiprocessing import Pool

import numpy as np
import polars as pl

import common as C
import feedback as FB
import gapfill as GF
import transfer as TR

sys.path.insert(0, str(C.OPT / "r1_robust"))

import books  # noqa: E402

TIERS = ("A5", "C80", "C", "B4", "B4X")
MODELS = ("base", "rule", "prac", "fee", "anchor", "rule_itm")
BUF = 1.005


@lru_cache(maxsize=None)
def quotes(sym: str) -> dict:
    """{(到期日, 行权价): (bid, ask)}：只取 date == expiration 的 put 行（到期日 EOD）。"""
    p = books.ENRICHED / f"{sym}_dte{C.UNIVERSE[sym][0]}.parquet"
    q = (pl.scan_parquet(p).filter((pl.col("date") == pl.col("expiration")) & (pl.col("right").cast(pl.Utf8) == "P"))
         .select("expiration", "strike", "bid", "ask").collect())
    return {(e, float(k)): (None if b is None else float(b), None if a is None else float(a))
            for e, k, b, a in q.iter_rows()}


@lru_cache(maxsize=None)
def settle(sym: str) -> dict:
    return books.settle_prices(sym)


def _ok(q) -> bool:
    return q is not None and q[0] is not None and q[1] is not None and q[1] > 0 and q[1] >= q[0] and np.isfinite(q[0]) and np.isfinite(q[1])


@lru_cache(maxsize=None)
def cost(sym: str, E, Ks: float, Kl: float, slip: float) -> dict:
    """一张持有到期价差的 RULE / PRACTICAL 额外成本（美元，正 = 多付）及诊断量。"""
    fee = books.FEE.get(sym, 0.65)
    S = settle(sym).get(E)
    out = dict(S=S, rule=0.0, prac=0.0, fee=0.0, anchor=0.0, rule_itm=0.0, itm=False, nearotm=False, trig_rule=False, between=False, both_itm=False, miss_rule=False, miss_prac=False,
               qs_bid=np.nan, qs_ask=np.nan, ql_bid=np.nan, ql_ask=np.nan)
    if S is None:
        return out
    ivs, ivl = max(Ks - S, 0.0), max(Kl - S, 0.0)
    qs, ql = quotes(sym).get((E, Ks)), quotes(sym).get((E, Kl))
    if qs:
        out.update(qs_bid=qs[0] if qs[0] is not None else np.nan, qs_ask=qs[1] if qs[1] is not None else np.nan)
    if ql:
        out.update(ql_bid=ql[0] if ql[0] is not None else np.nan, ql_ask=ql[1] if ql[1] is not None else np.nan)
    out["between"] = bool(Kl < S < Ks)
    out["both_itm"] = bool(S < Kl)
    near = S <= Ks * BUF
    out["trig_rule"] = bool(near)

    def buy_short(q):
        return (q[0] + q[1]) / 2 + slip * (q[1] - q[0]) / 2

    def sell_long(q):
        return (q[0] + q[1]) / 2 - slip * (q[1] - q[0]) / 2

    out["itm"] = bool(S < Ks)
    out["nearotm"] = bool(Ks <= S <= Ks * BUF)
    if near:                                                   # RULE / FEE / ANCHOR / RULE_ITM
        out["fee"] = 2 * fee
        if _ok(qs) and _ok(ql):
            out["rule"] = 100 * ((buy_short(qs) - sell_long(ql)) - (ivs - ivl)) + 2 * fee
            anchor_debit = (ivs + slip * (qs[1] - qs[0]) / 2) - max(ivl - slip * (ql[1] - ql[0]) / 2, 0.0)
            out["anchor"] = 100 * (anchor_debit - (ivs - ivl)) + 2 * fee
        else:
            out["rule"], out["anchor"], out["miss_rule"] = 2 * fee, 2 * fee, True
        if S < Ks:
            out["rule_itm"] = out["rule"]
    if S < Kl:                                                 # PRACTICAL
        out["prac"] = 2 * fee
    elif near:
        c = 0.0
        if _ok(qs):
            c += 100 * (buy_short(qs) - ivs) + fee
        else:
            c += fee
            out["miss_prac"] = True
        if ql is None:
            out["miss_prac"] = True
        elif _ok(ql) and ql[0] > 0:
            c += -100 * (sell_long(ql) - ivl) + fee
        out["prac"] = c
    # 诊断列：按 RUTW / IWM / SPY 自己的盘口算出的成本（RUTW 的这几列只作诊断，不进账户）
    for m in ("rule", "anchor", "prac", "rule_itm"):
        out[m + "_q"] = out[m]
    if sym == "RUTW":
        # RUTW 是现金结算的欧式指数期权，且在补缺口里只是 IWM 的替身：不适用"到期日平仓"，宽价差也会高估 IWM 规模的成本。
        # 所有模型只给 FEE 成本（books.FEE 对 RUTW 无单列，用默认 $0.65 / 腿）。
        out["rule"] = out["anchor"] = out["fee"]
        out["rule_itm"] = 2 * fee if S < Ks else 0.0
        if S < Kl:
            out["prac"] = 2 * fee
        elif near:
            out["prac"] = fee + (fee if _ok(ql) and ql[0] > 0 else 0.0)
        else:
            out["prac"] = 0.0
    return out


def strikes(tr):
    """(短腿行权价, 长腿行权价)：按 qty 符号识别（短 qty < 0），并断言 K_s > K_l（put 价差）。"""
    sh = [l for l in tr.legs if l.qty < 0]
    lo = [l for l in tr.legs if l.qty > 0]
    assert len(sh) == 1 and len(lo) == 1 and sh[0].exp == lo[0].exp, tr.legs
    assert sh[0].strike > lo[0].strike, tr.legs
    return float(sh[0].strike), float(lo[0].strike)


def adjust(trs, sym, slip, model):
    """model = base / rule / prac / fee / anchor / rule_itm：持有到期的交易最后一个 pnl 元素减去成本。"""
    if model == "base":
        return trs
    out = []
    for tr in trs:
        if tr.exit == "expiry":
            s = sym[tr.info["stream"]]
            c = cost(s, tr.legs[0].exp, *strikes(tr), slip)[model]
            if c:
                pnl = tr.pnl.copy()
                pnl[-1] -= c
                tr = replace(tr, pnl=pnl)
        out.append(tr)
    return out


def conds(kind: str):
    return FB.README12 if kind == "readme" else GF.CONDS


def one(args):
    tier, kind, (basis, slip, cap) = args
    lib = TR._lib()
    S = lib.S
    tr, sym = FB.build(dict(S.TIERS[tier]), slip, lib.Gates(basis=basis), kind == "gapfill", 99)
    spot = {**lib.SPOT, "RUTW": {r["date"]: float(r["close"]) for r in C.yf_daily("^RUT").iter_rows(named=True)}}
    rows = []
    for model in MODELS:
        eq, done, cut = GF.portfolio_tail(adjust(tr, sym, slip, model), lib.CAL, 0.1, cap, spot, sym,
                                          S.tail_scen(tier), S.TAIL_CAP.get(tier))
        m = lib.metrics(eq.with_columns(pl.col("equity") / cap))
        rows.append(dict(tier=tier, basis_kind=kind, basis=basis, slip=slip, capital=cap, model=model, n=len(done),
                         cuts=int(cut), **m))
    return rows


def trade_table():
    """逐笔：README 口径（fill=True 含 RUTW 补位流），所有档位的并集按 (流, t0, slip) 去重。"""
    lib = TR._lib()
    seen, rows = set(), []
    for slip in (0.5, 1.0):
        for tier in TIERS:
            tr, sym = FB.build(dict(lib.S.TIERS[tier]), slip, lib.Gates(basis="readme"), True, 99)
            for x in tr:
                st = x.info["stream"]
                key = (st, x.t0, slip)
                if key in seen:
                    continue
                seen.add(key)
                held = x.exit == "expiry"
                ks, kl = strikes(x)
                r = dict(stream=st, sym=sym[st], slip=slip, t0=x.t0, E=x.legs[0].exp, Ks=ks, Kl=kl, held=held, risk=x.risk,
                         total=x.total)
                c = (cost(r["sym"], r["E"], r["Ks"], r["Kl"], slip) if held else
                     dict(S=None, rule=0.0, prac=0.0, fee=0.0, anchor=0.0, rule_itm=0.0, rule_q=0.0, prac_q=0.0, anchor_q=0.0,
                          rule_itm_q=0.0, itm=False, nearotm=False, trig_rule=False, between=False, both_itm=False,
                          miss_rule=False, miss_prac=False, qs_bid=np.nan, qs_ask=np.nan, ql_bid=np.nan, ql_ask=np.nan))
                r.update(S=c["S"], trig_rule=c["trig_rule"], between=c["between"], both_itm=c["both_itm"],
                         cost_rule=c["rule"], cost_prac=c["prac"], cost_fee=c["fee"], cost_anchor=c["anchor"],
                         cost_rule_itm=c["rule_itm"], cost_rule_q=c["rule_q"], cost_prac_q=c["prac_q"],
                         cost_anchor_q=c["anchor_q"], itm=c["itm"], nearotm=c["nearotm"], miss_rule=c["miss_rule"], miss_prac=c["miss_prac"],
                         qs_bid=c["qs_bid"], qs_ask=c["qs_ask"], ql_bid=c["ql_bid"], ql_ask=c["ql_ask"])
                rows.append(r)
    return pl.DataFrame(rows, infer_schema_length=None)


def stream_table(t: pl.DataFrame) -> pl.DataFrame:
    t = t.with_columns((pl.col("total") / pl.col("risk")).alias("ror"),
                       ((pl.col("total") - pl.col("cost_rule")) / pl.col("risk")).alias("ror_rule"),
                       ((pl.col("total") - pl.col("cost_prac")) / pl.col("risk")).alias("ror_prac"),
                       (pl.col("cost_rule") / pl.col("risk")).alias("rule_pct"),
                       (pl.col("cost_prac") / pl.col("risk")).alias("prac_pct"))
    h = pl.col("held")
    return t.group_by("stream", "slip").agg(
        pl.len().alias("n_trades"), h.sum().alias("n_exp"),
        (pl.col("trig_rule") & h).sum().alias("n_trig"),
        (pl.col("between") & h).sum().alias("n_between"), (pl.col("both_itm") & h).sum().alias("n_both_itm"),
        pl.col("cost_rule").filter(h).median().alias("rule_med"), pl.col("cost_rule").filter(h).mean().alias("rule_mean"),
        pl.col("cost_rule").filter(h & pl.col("trig_rule")).median().alias("rule_med_trig"),
        pl.col("rule_pct").filter(h).mean().alias("rule_pct_mean"),
        pl.col("cost_prac").filter(h).mean().alias("prac_mean"), pl.col("prac_pct").filter(h).mean().alias("prac_pct_mean"),
        pl.col("ror").mean().alias("ror_base"), pl.col("ror_rule").mean().alias("ror_rule"), pl.col("ror_prac").mean().alias("ror_prac"),
        (pl.col("miss_rule") & h).sum().alias("miss_rule"), (pl.col("miss_prac") & h).sum().alias("miss_prac"),
        (pl.col("itm") & h).sum().alias("n_itm"), (pl.col("nearotm") & h).sum().alias("n_nearotm"),
        pl.col("cost_rule").filter(h & pl.col("itm")).mean().alias("rule_mean_itm"),
        pl.col("cost_rule").filter(h & pl.col("nearotm")).mean().alias("rule_mean_nearotm"),
        pl.col("cost_fee").filter(h).mean().alias("fee_mean"), pl.col("cost_anchor").filter(h).mean().alias("anchor_mean"),
    ).with_columns((pl.col("n_itm") / pl.col("n_exp")).alias("share_itm"), (pl.col("n_nearotm") / pl.col("n_exp")).alias("share_nearotm")
                   ).with_columns((pl.col("n_trig") / pl.col("n_exp")).alias("share_trig"), (pl.col("n_between") / pl.col("n_exp")).alias("share_between"),
                   (pl.col("n_both_itm") / pl.col("n_exp")).alias("share_both_itm")).sort("slip", "stream")


def stale_check(t: pl.DataFrame):
    """到期日 (mid − 内在价值)（每股）：价内腿、近价腿（|K/S − 1| < 1%）分别报分位数。"""
    t = t.filter(pl.col("held") & (pl.col("slip") == 0.5) & pl.col("S").is_not_null())
    res = {"itm": [], "near_otm": [], "hs_itm": []}
    depth = {}                       # (标的, 深度档) -> [mid − 内在价值]；深度 = 内在价值占 S 的比例
    seen = set()
    for r in t.iter_rows(named=True):
        for K, b, a in ((r["Ks"], r["qs_bid"], r["qs_ask"]), (r["Kl"], r["ql_bid"], r["ql_ask"])):
            key = (r["sym"], r["E"], K)
            if key in seen or not (np.isfinite(b) and np.isfinite(a) and a > 0):
                continue
            seen.add(key)
            mid, iv = (a + b) / 2, max(K - r["S"], 0.0)
            if K > r["S"]:
                res["itm"].append(mid - iv)
                res["hs_itm"].append((a - b) / 2)
                d = iv / r["S"]
                bk = "<0.25%" if d < 0.0025 else ("0.25-1%" if d < 0.01 else ">=1%")
                depth.setdefault((r["sym"], bk), []).append((mid - iv, (a - b) / 2))
            elif K > r["S"] * 0.99:
                res["near_otm"].append(mid - iv)
    res["depth"] = depth
    return res


def main():
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(250); pl.Config.set_tbl_cols(40)
    t = trade_table()
    t.write_csv(C.OUT / "expiry_trades.csv")
    st = stream_table(t)
    st.write_csv(C.OUT / "expiry_streams.csv")
    print("=== 逐流诊断（持有到期，README 口径 + RUTW 补位流；$ 为每张价差；ror 为全部交易均值）===")
    print(st.select("stream", "slip", "n_trades", "n_exp", pl.col("share_trig", "share_between", "share_both_itm").round(3),
                    pl.col("rule_med", "rule_mean", "rule_med_trig", "prac_mean").round(1),
                    pl.col("rule_pct_mean", "prac_pct_mean").round(4),
                    pl.col("ror_base", "ror_rule", "ror_prac").round(4), "miss_rule", "miss_prac"))
    held = t.filter(pl.col("held"))
    print("\n缺盘口（持有到期、需要的腿缺行 / ask<=0）：",
          held.group_by("slip").agg(pl.len().alias("n_held"), pl.col("miss_rule").sum(), pl.col("miss_prac").sum()).sort("slip").to_dicts())

    sc = stale_check(t)
    print("\n=== 到期日 (mid − 内在价值) 每股分位数（唯一腿；q05 q25 q50 q75 q95）===")
    for k, v in sc.items():
        if k != "depth" and len(v):
            v = np.array(v)
            print(f"{k:9s} n={len(v):4d}", np.round(np.quantile(v, [0.05, 0.25, 0.5, 0.75, 0.95]), 4))
    print("ITM 腿 (mid − 内在价值) 按深度（内在价值 / S）分档：标的 档位 n 中位数 均值 中位半价差")
    for (s, bk), v in sorted(sc["depth"].items()):
        v = np.array(v)
        print(f"  {s:5s} {bk:8s} n={len(v):3d} median={np.median(v[:, 0]):+.3f} mean={v[:, 0].mean():+.3f} hs_med={np.median(v[:, 1]):.3f}")

    jobs = [(tier, kind, c) for tier in TIERS for kind in ("readme", "gapfill") for c in conds(kind)]
    rows = []
    with Pool(6) as pool:
        for i, r in enumerate(pool.imap_unordered(one, jobs), 1):
            rows += r
            print(f"job {i}/{len(jobs)} done", flush=True)
    df = pl.DataFrame(rows)
    df.write_csv(C.OUT / "expiry_accounts.csv")

    # (a) 基线核对：feedback.csv / gapfill.csv
    base = df.filter(pl.col("model") == "base")
    key = ["basis_kind", "basis", "slip", "capital"]
    fb = pl.read_csv(C.OUT / "feedback.csv")
    gf = pl.read_csv(C.OUT / "gapfill.csv").with_columns(pl.when(pl.col("fill")).then(pl.lit("gapfill")).otherwise(pl.lit("readme")).alias("basis_kind"))
    print("\n=== 基线核对（max |Δcagr| / |Δdd|，对 feedback.csv 同 label，gapfill.csv 同档位）===")
    for tier, lab in (("A5", "A5"), ("C", "C"), ("B4", "B4"), ("C80", "C×0.80")):
        ref = fb.filter(pl.col("label") == lab)
        if ref.is_empty():
            print(tier, "feedback.csv 无标签", lab)
            continue
        j = base.filter(pl.col("tier") == tier).join(ref, on=key, suffix="_f")
        print(f"{tier:4s} feedback n={j.height:2d} dcagr={float((j['cagr'] - j['cagr_f']).abs().max()):.2e} "
              f"ddd={float((j['dd'] - j['dd_f']).abs().max()):.2e}")
    for tier in ("A5", "C", "B4"):
        j = base.filter(pl.col("tier") == tier).join(gf.filter(pl.col("tier") == tier), on=key, suffix="_g")
        print(f"{tier:4s} gapfill  n={j.height:2d} dcagr={float((j['cagr'] - j['cagr_g']).abs().max()):.2e} "
              f"ddd={float((j['dd'] - j['dd_g']).abs().max()):.2e}")
    for tier, k, b, s, c in (("A5", "readme", "readme", 0.5, 1_000_000), ("B4", "readme", "readme", 0.5, 1_000_000),
                             ("C80", "readme", "readme", 0.5, 25_000)):
        x = base.filter((pl.col("tier") == tier) & (pl.col("basis_kind") == k) & (pl.col("basis") == b) & (pl.col("slip") == s) & (pl.col("capital") == c))
        print(f"{tier} README ${c:,} slip{s}: cagr {float(x['cagr'][0]):.1%} dd {float(x['dd'][0]):.2%}")

    # 账户影响：逐条件配对 Δ，再取中位数
    w = df.pivot(on="model", index=["tier", *key], values=["cagr", "dd", "calmar"])
    for m in ("cagr", "dd", "calmar"):
        for x in ("rule", "prac"):
            w = w.with_columns((pl.col(f"{m}_{x}") - pl.col(f"{m}_base")).alias(f"d_{m}_{x}"))
    summ = w.group_by("tier", "basis_kind").agg(
        pl.len().alias("n_cond"),
        *[pl.col(f"{m}_{x}").median().alias(f"med_{m}_{x}") for m in ("cagr", "dd", "calmar") for x in ("base", "rule", "prac")],
        pl.col("d_cagr_rule").median().alias("dcagr_rule_pp"), pl.col("d_dd_rule").median().alias("ddd_rule_pp"),
        pl.col("d_cagr_prac").median().alias("dcagr_prac_pp"), pl.col("d_dd_prac").median().alias("ddd_prac_pp"),
        pl.col("d_cagr_rule").min().alias("dcagr_rule_worst_pp"), pl.col("d_dd_rule").min().alias("ddd_rule_worst_pp"),
    ).with_columns([(pl.col(c) * 100).alias(c) for c in ("dcagr_rule_pp", "ddd_rule_pp", "dcagr_prac_pp", "ddd_prac_pp",
                                                         "dcagr_rule_worst_pp", "ddd_rule_worst_pp")]).sort("basis_kind", "tier")
    summ.write_csv(C.OUT / "expiry_summary.csv")
    print("\n=== 账户（逐条件配对 Δ 的中位数，pp；dd 的 Δ 为负 = 回撤更深）===")
    print(summ.select("tier", "basis_kind", "n_cond", pl.col("med_cagr_base", "med_cagr_rule", "med_cagr_prac").round(3),
                      pl.col("med_dd_base", "med_dd_rule", "med_dd_prac").round(4),
                      pl.col("dcagr_rule_pp", "ddd_rule_pp", "dcagr_prac_pp", "ddd_prac_pp", "dcagr_rule_worst_pp", "ddd_rule_worst_pp").round(2)))
    # 分解：所有模型的逐条件配对 Δ 中位数（pp），全部 slip / 分 slip
    ms = ("fee", "anchor", "rule_itm", "rule", "prac")
    long = []
    for m in ms:
        d = w.select("tier", *key, ((pl.col(f"cagr_{m}") - pl.col("cagr_base")) * 100).alias("dc"),
                     ((pl.col(f"dd_{m}") - pl.col("dd_base")) * 100).alias("dd")).with_columns(pl.lit(m).alias("model"))
        long.append(d)
    long = pl.concat(long)
    allp = long.group_by("tier", "basis_kind", "model").agg(pl.len().alias("n"), pl.col("dc").median(), pl.col("dd").median()).with_columns(pl.lit("all").alias("slip_set"))
    sp = (long.with_columns(pl.col("slip").cast(pl.Utf8).alias("slip_set")).filter(pl.col("basis_kind") == "readme")
          .group_by("tier", "basis_kind", "model", "slip_set").agg(pl.len().alias("n"), pl.col("dc").median(), pl.col("dd").median()))
    mt = pl.concat([allp.select(sp.columns), sp]).sort("basis_kind", "tier", "slip_set", "model")
    mt.write_csv(C.OUT / "expiry_models.csv")
    print("\n=== 分解：配对 Δ 中位数 pp（ΔCAGR / ΔDD；ΔDD > 0 = 回撤更浅），slip_set = all / 0.5 / 1.0 ===")
    for (kind, ss), g in mt.group_by("basis_kind", "slip_set", maintain_order=True):
        print(f"-- {kind} slip={ss}")
        for tier in TIERS:
            gg = g.filter(pl.col("tier") == tier)
            print(f"  {tier:4s}", "  ".join(f"{m}: {float(gg.filter(pl.col('model') == m)['dc'][0]):6.1f}/{float(gg.filter(pl.col('model') == m)['dd'][0]):5.2f}" for m in ms))
    print("\n=== 触发拆分（slip 0.5，持有到期）：(a) 短腿价内 S<K_s，(b) 近价外 K_s<=S<=1.005K_s；RULE 平均成本 $/张 ===")
    print(st.filter(pl.col("slip") == 0.5).select("stream", "n_exp", pl.col("share_itm", "share_nearotm").round(3),
                                                  pl.col("rule_mean_itm", "rule_mean_nearotm", "fee_mean", "anchor_mean", "rule_mean").round(1)))
    print("\n=== 明细（每个条件）===")
    print(w.select("tier", *key, *[pl.col(f"{m}_{x}").round(4) for m in ("cagr", "dd") for x in ("base", "rule", "prac")],
                   pl.col("calmar_base", "calmar_rule", "calmar_prac").round(2)).sort("tier", "basis_kind", "basis", "slip", "capital"))


if __name__ == "__main__":
    main()
