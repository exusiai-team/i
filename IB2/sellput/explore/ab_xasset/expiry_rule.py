"""到期日最小成本处理与"甜点带"：持有到期的 put 价差什么时候需要动、动多少，用真实盘口和真实日内价格量出来。
（expiry.py 保留为对 README"短腿价内或离现价 0.5% 内整单平"规则的审计；本脚本从它导入盘口 / 结算价 / 交易表等辅助函数。）

事实（写死在设计里）
  IBKR 对美股期权的行权 / 被指派不收佣金（IBKR "Other Fees" 与 "Options Commissions" 页面）；OCC 对价内 ≥ $0.01 的期权自动行权。
  所以持有到期的 put 价差：两腿都价外（Z0）零成本；两腿都价内（Z3：长腿自动行权、短腿被指派，净额 = 最大亏损，回测已计）也零成本。
  只有 S 落在两个行权价之间（Z2：K_l < S < K_s，短腿被指派、长腿作废，次日早上手里多出每张 100 股）和短腿附近的"钉住"带需要处理。

IBKR 到期规则（本脚本逐条按它建模）
  (1) 美股期权行权 / 被指派 $0 佣金（IBKR "Other Fees"、"Options Commissions" 页面）；OCC 对价内 ≥ $0.01 的期权"按例外行权"
      （exercise by exception）；持有人最迟 17:30 ET 提交行权 / 放弃指令（盘后收盘价之外的反向行权就出在这个窗口）。
  (2) IBKR "Expiration & Corporate Action Related Liquidations"：到期前 3 天起每约 15 分钟，按"假设发生股票交割"模拟若干标的价格情景，
      若到期后保证金不足，可能在最后交易日（用户反映约收盘前 2–3 小时）平掉将到期的期权、让价内多头作废，或允许交割后清掉标的
      （美股通常次一交易日约 9:40 ET）。IBKR 不会替你行权长腿。
  由此量出的东西：
    A  交割后保证金：Z2 到期日交割股数 Σ u·100（成本 K_s）按 25%（维持）/ 50%（Reg T 初始）算要求，对比当天收盘权益。
    B  DELIVER：Z2 的价差 pnl_last += u·100·(P_next − S) − 股票佣金（IBKR Pro 固定 $0.005/股，每单最低 $1，折 $0.50/张）；
       P_next = 次一交易日 yf 日线开盘（用 1h 的 9:30 bar open 核对）；DELIVER_PIN = 再加上 Z0/Z1 里盘后 AH_min < K_s 的单按"被反向
       行权、100·(P_next − K_s)"算（假设一定被指派，仅敏感性）。
    C  下午曝险检查候选：到期日 12:30 / 13:30 / 14:30 / 15:30 的 1h bar open 相对 K_s·(1+x)，数有多少单会被触发、
       其中多少收盘其实两腿价外（买回是白白多付的）。
    MINL_b（b ∈ {0, 0.1%, 0.25%}）：同 MIN_b，但长腿到期日 bid > 0 且卖出收入 > 佣金时也按 mid − slip·hs 卖出，否则作废。

区间（只对 IWM / SPY；RUTW 补位单是现金结算的欧式指数期权，成本恒为 0；S = books.settle_prices）
  Z3  S <= K_l          Z2  K_l < S < K_s          Z1(b)  K_s <= S < K_s·(1+b)          Z0  其余（S >= K_s·(1+b)）
  b ∈ {0（只含 Z2）, 0.1%, 0.25%, 0.5%, 1%}。

成本模型（每张价差、美元，正 = 多付；在 Z2 ∪ Z1(b) 里只买回短腿，长腿让它作废，Z0 / Z3 为 0）
  MIN_b     按到期日 EOD 盘口 mid + slip·hs 买回短腿，+ $0.65；成本 = 100·(价格 − max(K_s − S, 0)) + 0.65。
  ANCHOR_b  价格改为 内在价值 + slip·hs（去掉 mid 相对内在价值的噪声，只留买卖价差穿越）。
  缺盘口（短腿缺行或 ask <= 0）：只记 $0.65 并计数。
  对照：HOLD = 回测原样（内在价值结算、零成本）；RULE = expiry.py 的 README 写法（S <= 1.005·K_s 整单平，RUTW 只计佣金）。

盘后钉住风险（真实日内数据：download/yfdata.py yf_intraday，只读已有文件，1h 自 2023-11-06，含盘前盘后，ts 为美东）
  注意：1h 常规时段的 bar 起点是 :30（09:30 … 15:30），所以没有"15:00 bar"，用 15:30 bar（覆盖 15:30–16:00）的收盘价核对结算价。
  AH_min = min(16:00 bar 的 low, 17:00 bar 的 low)（OCC 17:30 ET 行权截止的保守代理，17:00 bar 实际到 18:00）；
  AH_max 同理取 high；但 yfinance 盘后 bar 的 low / high 不可信：有明显的错误单笔（例：2025-08-26 IWM 17:00 bar low 200.75，
  而 open / close 都在 234.5），去掉 > 0.3% 的坏点后盘后 low 的中位数仍比收盘低约 0.2–0.3%（SPY 盘后正常波动远小于此，且 volume 恒为 0）。
  所以主口径用"实体"：AH_min = 16:00 bar 的 open 与 17:00 bar 的 open / close 的最小值（AH_max 同理取最大值），影线不用；
  用原始 low 的事件数另列（Z0_left_alone_rawlow，仅作对照，被坏点严重高估）；
  P17 = 17:00 bar 的 open（≈ 17:00 ET 的价格；不用 16:00 bar 自己的 close，它偶有坏点，例：2025-03-31 SPY 收盘 535.47，
  下一根 open 557.97、次日开盘 556）。
  留在 Z0 的单若盘后跌破短腿（AH_min < K_s、P17 < K_s）= 钉住 / 被指派风险事件；Z2 的单看盘后是否反弹回 K_s 之上。
决策窗口：5m 线（自 2026-07-13，约 60 个交易日）：15:45 bar 的收盘（≈ 15:50 ET）相对官方收盘（yf 日线 close）的偏离分布，
  即"15:50 看盘下单、按收盘结算"的时间错配有多大。
账户影响：与 expiry.py 同一套机器（每笔受影响交易最后一个 pnl 元素减成本，仓位仍用 tr.risk），档位 A5 / C80 / C / B4 / B4X，
  README 口径 12 个条件 + 补缺口口径 8 个条件，slip = 条件的 slip。
输出 out/expiry_rule_{zones,pin,window,accounts}.csv。

注意：EOD 收盘盘口代替决策时点的盘口；日内 bar 不是逐笔，17:30 前后的真实极值可能比 1h bar 的 low 更极端也可能更温和；
免费档无日内期权盘口，盘后期权价格与流动性不可得，成本只算到收盘盘口。
"""
from __future__ import annotations

import sys
from dataclasses import replace
from datetime import date
from functools import lru_cache
from multiprocessing import Pool

import numpy as np
import polars as pl

import common as C
import expiry as X
import feedback as FB
import gapfill as GF
import transfer as TR

sys.path.insert(0, str(C.OPT / "r1_robust"))

import books  # noqa: E402
import yfdata  # noqa: E402

TIERS = X.TIERS
BS = (0.0, 0.001, 0.0025, 0.005, 0.01)
BL = (0.0, 0.001, 0.0025)
MODELS = ("hold", "rule", *[f"min_{b}" for b in BS], *[f"anchor_{b}" for b in BS], *[f"minl_{b}" for b in BL],
          "deliver", "deliver_pin")
STOCK_FEE = 0.005   # IBKR Pro 固定费率 $/股（每单最低 $1.00；按每张价差 100 股折 $0.50，u = 1 时的最低收费忽略）


@lru_cache(maxsize=None)
def min_cost(sym: str, E, Ks: float, Kl: float, slip: float, b: float, kind: str) -> tuple:
    """(成本, 是否缺盘口)。kind = min / anchor。RUTW 恒为 0。"""
    if sym == "RUTW":
        return 0.0, False
    S = X.settle(sym).get(E)
    if S is None or not (Kl < S < Ks or Ks <= S < Ks * (1 + b)):
        return 0.0, False
    fee = books.FEE.get(sym, 0.65)
    q = X.quotes(sym).get((E, Ks))
    if not X._ok(q):
        return fee, True
    iv = max(Ks - S, 0.0)
    hs = (q[1] - q[0]) / 2
    price = iv + slip * hs if kind == "anchor" else (q[0] + q[1]) / 2 + slip * hs
    c = 100 * (price - iv) + fee
    if kind == "minl":
        # MINL：长腿到期日 bid > 0 且卖出收入 > 佣金才卖（价外长腿内在价值 0），否则让它作废
        ql = X.quotes(sym).get((E, Kl))
        if X._ok(ql) and ql[0] > 0:
            proceeds = 100 * ((ql[0] + ql[1]) / 2 - slip * (ql[1] - ql[0]) / 2 - max(Kl - S, 0.0))
            if proceeds > fee:
                c -= proceeds - fee
    return c, False


def adjust(trs, sym, slip, model):
    if model == "hold":
        return trs
    if model == "rule":
        return X.adjust(trs, sym, slip, "rule")
    if model in ("deliver", "deliver_pin"):
        return deliver_adjust(trs, sym, model)
    kind, b = model.split("_")
    out = []
    for tr in trs:
        if tr.exit == "expiry":
            ks, kl = X.strikes(tr)
            c = min_cost(sym[tr.info["stream"]], tr.legs[0].exp, ks, kl, slip, float(b), kind)[0]
            if c:
                pnl = tr.pnl.copy()
                pnl[-1] -= c
                tr = replace(tr, pnl=pnl)
        out.append(tr)
    return out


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


# ---------------------------------------------------------------- IBKR 到期处理：交割 / 保证金 / 下午检查
@lru_cache(maxsize=None)
def feats(sym: str) -> dict:
    return intraday_features(sym)


@lru_cache(maxsize=None)
def next_open(sym: str) -> dict:
    """{日期: 下一个交易日的开盘价}（yf 日线 open，未复权）。"""
    d = C.yf_daily(sym).sort("date")
    ds, op = d["date"].to_list(), d["open"].to_list()
    return {ds[i]: op[i + 1] for i in range(len(ds) - 1)}


def deliver_pnl(sym: str, E, Ks: float, Kl: float, pin: bool) -> float:
    """一张价差到期后"允许交割、次日开盘清掉股票"的额外盈亏（美元，正 = 赚）。
    Z2（K_l < S < K_s）：短腿被指派得 100 股（成本 K_s，到 S 的亏损回测已计），次日开盘卖出：100·(P_next − S) − 佣金；
    pin（仅敏感性）：S >= K_s 但盘后 AH_min < K_s，按"被反向行权"算：100·(P_next − K_s) − 佣金（假设一定被指派）。"""
    if sym == "RUTW":
        return 0.0
    S, P = X.settle(sym).get(E), next_open(sym).get(E)
    if S is None or P is None:
        return 0.0
    if Kl < S < Ks:
        return 100 * (P - S) - 100 * STOCK_FEE
    if pin and S >= Ks:
        f = feats(sym).get(E)
        if f and f.get("ah_min", np.nan) < Ks:
            return 100 * (P - Ks) - 100 * STOCK_FEE
    return 0.0


def deliver_adjust(trs, sym, model):
    out = []
    for tr in trs:
        if tr.exit == "expiry":
            ks, kl = X.strikes(tr)
            g = deliver_pnl(sym[tr.info["stream"]], tr.legs[0].exp, ks, kl, model == "deliver_pin")
            if g:
                pnl = tr.pnl.copy()
                pnl[-1] += g
                tr = replace(tr, pnl=pnl)
        out.append(tr)
    return out


def ledger_job(args):
    """README 日历、slip 0.5、HOLD 账本：Z2 到期日的交割股数、保证金缺口、隔夜盈亏；另记 pin 事件（逐笔，含流 / 张数）。"""
    tier, cap = args
    lib = TR._lib()
    S_ = lib.S
    tr, sym = FB.build(dict(S_.TIERS[tier]), 0.5, lib.Gates(basis="readme"), False, 99)
    spot = {**lib.SPOT, "RUTW": {r["date"]: float(r["close"]) for r in C.yf_daily("^RUT").iter_rows(named=True)}}
    eq, done, cut = GF.portfolio_tail(tr, lib.CAL, 0.1, cap, spot, sym, S_.tail_scen(tier), S_.TAIL_CAP.get(tier))
    equity = dict(zip(eq["date"].to_list(), eq["equity"].to_list()))
    rows = []
    for x, u in done:
        if x.exit != "expiry" or sym[x.info["stream"]] == "RUTW":
            continue
        s = sym[x.info["stream"]]
        E = x.legs[0].exp
        ks, kl = X.strikes(x)
        g, gp = deliver_pnl(s, E, ks, kl, False), deliver_pnl(s, E, ks, kl, True)
        if g == 0.0 and gp == 0.0:
            continue
        S = X.settle(s)[E]
        rows.append(dict(tier=tier, capital=cap, E=E, sym=s, stream=x.info["stream"], t0=x.t0, u=float(u), Ks=ks, Kl=kl, S=S,
                         z2=bool(kl < S < ks), equity=equity.get(E, np.nan), P_next=next_open(s).get(E),
                         pnl_deliver=u * g, pnl_deliver_pin=u * gp))
    return rows


def ledger_tables(rows: list):
    df = pl.DataFrame(rows, infer_schema_length=None)
    z = df.filter(pl.col("z2"))
    day = z.group_by("tier", "capital", "E").agg(
        pl.col("u").sum().alias("units"), (pl.col("u") * 100 * pl.col("S")).sum().alias("notional"), pl.col("equity").first(),
        pl.col("pnl_deliver").sum().alias("pnl"), pl.col("S").mean())
    out = []
    for (tier, cap), g in day.group_by("tier", "capital"):
        r = dict(tier=tier, capital=cap, n_z2_days=g.height, med_units=float(g["units"].median()), max_units=float(g["units"].max()))
        for rate in (0.25, 0.5):
            defi = g.filter(g["notional"] * rate > g["equity"])
            k = int(rate * 100)
            r[f"n_def_{k}"] = defi.height
            r[f"med_deficit_pct_{k}"] = float(((defi["notional"] * rate - defi["equity"]) / defi["equity"]).median()) if defi.height else 0.0
            r[f"max_contracts_{k}_at_25k"] = int(25_000 // (rate * 100 * float(g["S"].median())))
        out.append(r)
    pnl = []
    for lab, col, sub in (("deliver", "pnl_deliver", df.filter(pl.col("z2"))), ("deliver_pin", "pnl_deliver_pin", df.filter(pl.col("pnl_deliver_pin") != 0))):
        dd = sub.group_by("tier", "capital", "E").agg(pl.col(col).sum().alias("pnl"), pl.col("equity").first())
        for (tier, cap), g in dd.group_by("tier", "capital"):
            v, pct = g["pnl"].to_numpy(), (g["pnl"] / g["equity"]).to_numpy()
            pnl.append(dict(tier=tier, capital=cap, model=lab, n_events=g.height, mean_usd=float(v.mean()), p5_usd=float(np.quantile(v, 0.05)),
                            p1_usd=float(np.quantile(v, 0.01)), worst_usd=float(v.min()), mean_pct=float(pct.mean()),
                            p5_pct=float(np.quantile(pct, 0.05)), p1_pct=float(np.quantile(pct, 0.01)), worst_pct=float(pct.min())))
    return df, pl.DataFrame(out).sort("capital", "tier"), pl.DataFrame(pnl).sort("capital", "model", "tier")


def open_sanity():
    """1h 9:30 bar open 与日线 open 的差（核对 P_next 用日线 open 是否合理）。"""
    rows = []
    for s in ("IWM", "SPY"):
        f = feats(s)
        dopen = {r["date"]: r["open"] for r in C.yf_daily(s).iter_rows(named=True)}
        v = np.array([abs(o["o930"] / dopen[d] - 1) for d, o in f.items() if "o930" in o and d in dopen])
        rows.append(dict(sym=s, n=len(v), med=float(np.median(v)), q99=float(np.quantile(v, 0.99)), max=float(v.max())))
    return pl.DataFrame(rows)


def afternoon_table(h: pl.DataFrame) -> pl.DataFrame:
    """到期日下午各时点（1h bar 的 open）的现货 vs K_s·(1+x)：触发多少笔；收盘两腿价外（S >= K_s）= 白白买回，S < K_s = 真实 Z2 / Z3。"""
    hh = h.filter(pl.col("sym").is_in(["IWM", "SPY"])).to_dicts()
    rows = []
    for t in (12, 13, 14, 15):
        for x in (0.0, 0.0025, 0.005, 0.01):
            n = n0 = n23 = tot = 0
            for r in hh:
                p = feats(r["sym"]).get(r["E"], {}).get(f"o{t}30")
                if p is None:
                    continue
                tot += 1
                if p < r["Ks"] * (1 + x):
                    n += 1
                    if r["S"] >= r["Ks"]:
                        n0 += 1
                    else:
                        n23 += 1
            rows.append(dict(time=f"{t}:30", x=x, n_cov=tot, n_flag=n, share=n / max(tot, 1), n_final_otm=n0, n_final_z2z3=n23))
    return pl.DataFrame(rows)


# ---------------------------------------------------------------- 区间 / 钉住 / 窗口
def zone(S, Ks, Kl, b):
    return "Z3" if S <= Kl else "Z2" if S < Ks else "Z1" if S < Ks * (1 + b) else "Z0"


def held_trades(t: pl.DataFrame) -> pl.DataFrame:
    """slip 0.5 的持有到期交易（流 × t0 唯一），带 S。"""
    return t.filter(pl.col("held") & (pl.col("slip") == 0.5) & pl.col("S").is_not_null())


def zone_table(h: pl.DataFrame) -> pl.DataFrame:
    rows = []
    for b in BS:
        for stream, g in h.group_by("stream", maintain_order=True):
            stream = stream[0] if isinstance(stream, tuple) else stream
            n = g.height
            z =[zone(r["S"], r["Ks"], r["Kl"], b) for r in g.iter_rows(named=True)]
            sym = g["sym"][0]
            mc = np.array([min_cost(r["sym"], r["E"], r["Ks"], r["Kl"], 0.5, b, "min")[0] for r in g.iter_rows(named=True)])
            ac = np.array([min_cost(r["sym"], r["E"], r["Ks"], r["Kl"], 0.5, b, "anchor")[0] for r in g.iter_rows(named=True)])
            mcx = np.array([min_cost(r["sym"], r["E"], r["Ks"], r["Kl"], 1.0, b, "min")[0] for r in g.iter_rows(named=True)])
            rows.append(dict(stream=stream, sym=sym, b=b, n_held=n,
                             z3=z.count("Z3") / n, z2=z.count("Z2") / n, z1=z.count("Z1") / n, z0=z.count("Z0") / n,
                             min_mean=mc.mean(), anchor_mean=ac.mean(), min_mean_slip1=mcx.mean(),
                             min_pct_risk=float((mc / g["risk"].to_numpy()).mean()), n_act=int(sum(x in ("Z2", "Z1") for x in z))))
    return pl.DataFrame(rows)


def intraday_features(sym: str) -> dict:
    """{日期: dict(p1530, p17, ah_min, ah_max, ah_min_raw)}。
    p1530 = 15:30 bar 收盘（≈ 16:00）；P17 = 17:00 bar 的 open（≈ 16:00 bar 收盘，但后者偶有坏点：2025-03-31 SPY 16:00 bar
    收盘 535.47，下一根 open 557.97、次日开盘 556，所以不用 16:00 bar 自己的 close）；
    AH_min / AH_max = 16:00 bar 的 open、17:00 bar 的 open / close 的最小 / 最大（实体，不用影线）；ah_min_raw = 原始 low 的最小值（对照）。"""
    d = yfdata.yf_intraday(sym, "1h", refresh=False).with_columns(
        pl.col("ts").dt.date().alias("d"), pl.col("ts").dt.hour().alias("hh"), pl.col("ts").dt.minute().alias("mm"))
    out: dict = {}
    for r in d.filter(((pl.col("hh").is_between(9, 15)) & (pl.col("mm") == 30)) | ((pl.col("hh").is_in([16, 17])) & (pl.col("mm") == 0))).iter_rows(named=True):
        o = out.setdefault(r["d"], {})
        if r["hh"] <= 15:
            o[f"o{r['hh']}30"] = r["open"]
            if r["hh"] == 15:
                o["p1530"] = r["close"]
        elif r["hh"] == 16:
            o.update(o16=r["open"], c16=r["close"], low16=r["low"])
        else:
            o.update(o17=r["open"], c17=r["close"], low17=r["low"])
    for o in out.values():
        if "o16" not in o:
            continue
        pts = [o["o16"]] + ([o["o17"], o["c17"]] if "o17" in o else [o["c16"]])
        o["p17"] = o["o17"] if "o17" in o else o["c16"]
        o["ah_min"], o["ah_max"] = min(pts), max(pts)
        o["ah_min_raw"] = min(o[k] for k in ("low16", "low17") if k in o)
    return out


def pin_tables(h: pl.DataFrame):
    feats = {s: intraday_features(s) for s in ("IWM", "SPY")}
    hh = h.filter(pl.col("sym").is_in(["IWM", "SPY"])).to_dicts()
    for r in hh:
        f = feats[r["sym"]].get(r["E"], {})
        r.update(ah_min_raw=f.get("ah_min_raw", np.nan), ah_min=f.get("ah_min", np.nan), ah_max=f.get("ah_max", np.nan), p17=f.get("p17", np.nan), p1530=f.get("p1530", np.nan))
    cov = [r for r in hh if np.isfinite(r["ah_min"]) and np.isfinite(r["p17"])]
    rows, events = [], []
    for b in BS:
        for sym in ("IWM", "SPY", "ALL"):
            L = [r for r in cov if (sym == "ALL" or r["sym"] == sym) and zone(r["S"], r["Ks"], r["Kl"], b) == "Z0"]
            ev1 = [r for r in L if r["ah_min"] < r["Ks"]]
            ev2 = [r for r in L if r["p17"] < r["Ks"]]
            rows.append(dict(kind="Z0_left_alone", b=b, sym=sym, n_cov=len(L), n_ah_min_below=len(ev1), rate_ah_min=len(ev1) / max(len(L), 1),
                             n_p17_below=len(ev2), rate_p17=len(ev2) / max(len(L), 1)))
            evr = [r for r in L if r["ah_min_raw"] < r["Ks"]]
            rows.append(dict(kind="Z0_left_alone_rawlow", b=b, sym=sym, n_cov=len(L), n_ah_min_below=len(evr),
                             rate_ah_min=len(evr) / max(len(L), 1), n_p17_below=len(ev2), rate_p17=len(ev2) / max(len(L), 1)))
            if b == 0.0 and sym == "ALL":
                seen = set()
                for r in ev1:
                    k = (r["sym"], r["E"], r["Ks"])
                    if k in seen:
                        continue
                    seen.add(k)
                    ss = sorted({x["stream"] for x in L if (x["sym"], x["E"], x["Ks"]) == k})
                    events.append(dict(kind="Z0_event", sym=r["sym"], E=r["E"], Ks=r["Ks"], S=r["S"], S_over_Ks_m1=r["S"] / r["Ks"] - 1,
                                       ah_min_over_Ks_m1=r["ah_min"] / r["Ks"] - 1, p17_over_Ks_m1=r["p17"] / r["Ks"] - 1,
                                       p17_below=r["p17"] < r["Ks"], streams=",".join(ss)))
    for sym in ("IWM", "SPY", "ALL"):
        Z2 = [r for r in cov if (sym == "ALL" or r["sym"] == sym) and zone(r["S"], r["Ks"], r["Kl"], 0.0) == "Z2"]
        up1 = [r for r in Z2 if r["ah_max"] >= r["Ks"]]
        up2 = [r for r in Z2 if r["p17"] >= r["Ks"]]
        rows.append(dict(kind="Z2_rally_above_Ks", b=np.nan, sym=sym, n_cov=len(Z2), n_ah_min_below=len(up1),
                         rate_ah_min=len(up1) / max(len(Z2), 1), n_p17_below=len(up2), rate_p17=len(up2) / max(len(Z2), 1)))
    # 分位数：持有到期的到期日 / 全部交易日
    qs = []
    for s in ("IWM", "SPY"):
        sd = X.settle(s)
        exp_days = {r["E"] for r in hh if r["sym"] == s}
        for lab, days in (("expiry_days", exp_days), ("all_days", set(feats[s]))):
            a, p, d15 = [], [], []
            for d in days:
                f, S = feats[s].get(d), sd.get(d)
                if f is None or S is None or not np.isfinite(f.get("ah_min", np.nan)) or "p17" not in f:
                    continue
                a.append(f["ah_min"] / S - 1)
                p.append(f["p17"] / S - 1)
                if "p1530" in f:
                    d15.append(abs(f["p1530"] / S - 1))
            for name, v in (("ah_min/S-1", a), ("p17/S-1", p)):
                v = np.array(v)
                q = np.quantile(v, [0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99])
                qs.append(dict(kind="quantile", sym=s, days=lab, stat=name, n=len(v), **{f"q{int(x * 100):02d}": float(y) for x, y in zip([0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99], q)}))
            if lab == "all_days":
                d15 = np.array(d15)
                qs.append(dict(kind="sanity_1530_vs_S", sym=s, days=lab, stat="|p1530/S-1|", n=len(d15), q50=float(np.median(d15)),
                               q99=float(np.quantile(d15, 0.99)), qmax=float(d15.max())))
    return pl.DataFrame(rows), pl.DataFrame(events, infer_schema_length=None), pl.DataFrame(qs, infer_schema_length=None), len(cov), len(hh)


def window_table():
    rows = []
    for s in ("IWM", "SPY"):
        d = yfdata.yf_intraday(s, "5m", refresh=False).with_columns(
            pl.col("ts").dt.date().alias("d"), pl.col("ts").dt.hour().alias("hh"), pl.col("ts").dt.minute().alias("mm"))
        sd = X.settle(s)
        b45 = {r["d"]: r["close"] for r in d.filter((pl.col("hh") == 15) & (pl.col("mm") == 45)).iter_rows(named=True)}
        b55 = {r["d"]: r["close"] for r in d.filter((pl.col("hh") == 15) & (pl.col("mm") == 55)).iter_rows(named=True)}
        mv, mv55 = [], []
        for dd, p in b45.items():
            S = sd.get(dd)
            if S is None or dd not in b55:
                continue
            mv.append(p / S - 1)
            mv55.append(b55[dd] / S - 1)
        mv, mv55 = np.array(mv), np.array(mv55)
        a = np.abs(mv)
        rows.append(dict(sym=s, n=len(mv), first=min(b45), last=max(b45), q_abs50=float(np.quantile(a, 0.5)), q_abs75=float(np.quantile(a, 0.75)),
                         q_abs90=float(np.quantile(a, 0.9)), q_abs95=float(np.quantile(a, 0.95)), q_abs_max=float(a.max()),
                         p_ge_0p10=float((a >= 0.001).mean()), p_ge_0p25=float((a >= 0.0025).mean()), p_ge_0p50=float((a >= 0.005).mean()),
                         mean_signed=float(mv.mean()), abs_1555_vs_S_med=float(np.median(np.abs(mv55))), abs_1555_vs_S_max=float(np.abs(mv55).max())))
    return pl.DataFrame(rows)


def main():
    pl.Config.set_tbl_rows(200); pl.Config.set_tbl_width_chars(250); pl.Config.set_tbl_cols(40)
    t = X.trade_table()
    h = held_trades(t)
    zt = zone_table(h)
    zt.write_csv(C.OUT / "expiry_rule_zones.csv")
    print(f"=== 区间占比（slip 0.5 持有到期，{h.height} 笔流×日；b = 钉住带宽度；min_mean = MIN_b 每张均成本 $）===")
    for b in (0.0, 0.0025, 0.005):
        print(f"-- b={b}")
        print(zt.filter(pl.col("b") == b).select("stream", "n_held", pl.col("z3", "z2", "z1", "z0").round(3),
                                                 pl.col("min_mean", "anchor_mean", "min_mean_slip1").round(2), pl.col("min_pct_risk").round(5)))
    print("-- 占比随 b（z1 仅钉住带，所有 IWM / SPY 流合计，不含 RUTW）")
    hz = h.filter(pl.col("sym") != "RUTW")
    print({b: round(float(np.mean([zone(r["S"], r["Ks"], r["Kl"], b) == "Z1" for r in hz.iter_rows(named=True)])), 4) for b in BS},
          "Z2:", round(float(np.mean([zone(r["S"], r["Ks"], r["Kl"], 0.0) == "Z2" for r in hz.iter_rows(named=True)])), 4),
          "Z3:", round(float(np.mean([zone(r["S"], r["Ks"], r["Kl"], 0.0) == "Z3" for r in hz.iter_rows(named=True)])), 4))

    pin, ev, qs, ncov, nhel = pin_tables(h)
    pl.concat([pin, ev, qs], how="diagonal_relaxed").write_csv(C.OUT / "expiry_rule_pin.csv")
    print(f"\n=== 盘后钉住（日内覆盖内的持有到期 IWM/SPY 流×日 {ncov}/{nhel} 笔）===")
    print(pin.with_columns(pl.col("rate_ah_min", "rate_p17").round(4)))
    print("Z0 事件（b = 0 时留在 Z0 且 AH_min < K_s；S/K_s − 1 ≥ b 才算留在 Z0）：")
    print(ev)
    print(qs.with_columns([pl.col(c).round(4) for c in qs.columns if c.startswith("q")]))

    wt = window_table()
    wt.write_csv(C.OUT / "expiry_rule_window.csv")
    print("\n=== 决策窗口（5m：15:45 bar 收盘 ≈ 15:50 相对官方收盘）===")
    print(wt.with_columns([pl.col(c).round(5) for c in wt.columns if c.startswith(("q_", "p_", "mean", "abs"))]))

    at = afternoon_table(h)
    at.write_csv(C.OUT / "expiry_rule_afternoon.csv")
    print("\n=== 下午曝险检查（到期日 1h bar open 时的现货 < K_s·(1+x)；final_otm = 收盘两腿价外，白白买回）===")
    print(at.with_columns(pl.col("share").round(4)))
    print("\n=== 9:30 bar open 与日线 open 的差（核对 P_next）===")
    print(open_sanity().with_columns(pl.col("med", "q99", "max").round(5)))

    jobs = [(tier, kind, c) for tier in TIERS for kind in ("readme", "gapfill") for c in X.conds(kind)]
    ljobs = [(tier, cap) for tier in TIERS for cap in (25_000, 100_000)]
    rows, lrows = [], []
    with Pool(6) as pool:
        for r in pool.map(ledger_job, ljobs):
            lrows += r
        for i, r in enumerate(pool.imap_unordered(one, jobs), 1):
            rows += r
            print(f"job {i}/{len(jobs)} done", flush=True)
    df = pl.DataFrame(rows)
    df.write_csv(C.OUT / "expiry_rule_accounts.csv")

    led, mg, dist = ledger_tables(lrows)
    led.write_csv(C.OUT / "expiry_rule_ledger_events.csv")
    mg.write_csv(C.OUT / "expiry_rule_margin.csv")
    dist.write_csv(C.OUT / "expiry_rule_deliver_dist.csv")
    print("\n=== A. 交割后保证金（README 日历 slip 0.5 HOLD 账本；到期日 Z2 的 IWM/SPY 股数 vs 当天收盘权益）===")
    print(mg.with_columns(pl.col("med_deficit_pct_25", "med_deficit_pct_50").round(3)))
    print("\n=== B. 交割隔夜盈亏分布（每个事件日，$ 与占当天收盘权益 %）===")
    print(dist.with_columns([pl.col(c).round(4) for c in dist.columns if c.endswith("pct")] + [pl.col(c).round(0) for c in dist.columns if c.endswith("usd")]))
    print("\n=== 2025-04-02 IWM pin 事件（各档持有的价差、张数、当天权益、DELIVER_PIN 盈亏）===")
    print(led.filter((pl.col("E") == date(2025, 4, 2)) & (pl.col("pnl_deliver_pin") != 0)).with_columns(
        (pl.col("pnl_deliver_pin") / pl.col("equity")).alias("pin_pct_equity")).select(
        "tier", "capital", "stream", "u", "Ks", "S", "P_next", "equity", pl.col("pnl_deliver_pin").round(0), pl.col("pin_pct_equity").round(4)))

    key = ["basis_kind", "basis", "slip", "capital"]
    cols = ["hold", *[f"min_{b}" for b in BS], *[f"minl_{b}" for b in BL], "anchor_0.0025", "rule", "deliver", "deliver_pin"]
    print("\n=== README 日历 · $25k · slip 0.5：cagr / dd ===")
    x = df.filter((pl.col("basis_kind") == "readme") & (pl.col("basis") == "readme") & (pl.col("slip") == 0.5) & (pl.col("capital") == 25_000))
    for tier in TIERS:
        g = x.filter(pl.col("tier") == tier)
        print(f"  {tier:4s}", "  ".join(f"{m}: {float(g.filter(pl.col('model') == m)['cagr'][0]):.1%}/{float(g.filter(pl.col('model') == m)['dd'][0]):.2%}" for m in cols))
    w = df.pivot(on="model", index=["tier", *key], values=["cagr", "dd"])
    long = pl.concat([w.select("tier", *key, ((pl.col(f"cagr_{m}") - pl.col("cagr_hold")) * 100).alias("dc"),
                              ((pl.col(f"dd_{m}") - pl.col("dd_hold")) * 100).alias("ddd")).with_columns(pl.lit(m).alias("model"))
                      for m in MODELS if m != "hold"])
    med = long.group_by("tier", "basis_kind", "model").agg(pl.len().alias("n"), pl.col("dc").median(), pl.col("ddd").median())
    med.write_csv(C.OUT / "expiry_rule_medians.csv")
    print("\n=== 条件配对 Δ 中位数 pp（ΔCAGR/ΔDD；ΔDD>0 = 回撤更浅）===")
    for kind in ("readme", "gapfill"):
        print(f"-- {kind}")
        for tier in TIERS:
            g = med.filter((pl.col("basis_kind") == kind) & (pl.col("tier") == tier))
            print(f"  {tier:4s}", "  ".join(f"{m}: {float(g.filter(pl.col('model') == m)['dc'][0]):6.1f}/{float(g.filter(pl.col('model') == m)['ddd'][0]):5.2f}"
                                          for m in [c for c in MODELS if c != "hold"]))


if __name__ == "__main__":
    main()
