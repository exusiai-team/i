"""B2 持仓重叠门控研究：离线重放 API（只读现行库与既有缓存，不联网）。

研究问题（笔记 .agents/notes/rejected/feature/2026-09-28-b2-capital-granularity-and-tail-budget.md
「Next research priorities / 1. 先研究新增仓位的风险重叠」）：

    新单决策前先处理当日旧仓已知损益；若任何**尚未退出**的 SPY 多日(h>=2)旧仓处于浮亏
    （冻结口径 = 累计浮亏 total < 0，见下「浮亏口径」），则当日新开的 iwm_mon2 风险预算减半，
    否则不变。其他流、额度顺序、整数张、佣金、max_util=1、无利息全部不动。

三个配置：baseline / gate_half（上述规则）/ unconditional_half（iwm_mon2 无条件半仓）。

统一口径
--------
- 策略：现行 strategy.TIERS["B2"]；历史 FOMC 的 2023-06-14 只在**进程内**补进 strategy._FOMC，
  基准与候选同时生效，磁盘 events.parquet 不改。
- 日历：固定的 B2 日历，限定在 2023-06-01 → 2026-09-23；取**未补 2023-06-14** 的 B2 成交日期并集
  （与父代理验收参考 b2_acceptance/reference_daily.parquet 的日期集一致：比补后交易集多
  2023-06-08/13/14 三个零损益日）。三个配置、两种 slip 共用同一条日历，保证逐日可比。
- 资金：$25k / $100k / $1M，整数张、无现金利息、max_util=1、原佣金（books.FEE 已落在缓存 P&L 里）。
- 定仓时点：`legacy` = 原 bt.portfolio 的上一日权益定仓；`current_equity` = 单列敏感性，
  先把当日旧仓损益计入权益再定仓（基准与候选用同一处理）。
- 只用当日及以前已知的损益（tr.pnl[:k]），不读 Trade.total、不读未来 exit/未来 pnl。

浮亏口径（两条定义：只有 total 是主口径，market 只是定义诊断）
--------
每张存续仓记三个数（都乘真实张数）：
  market     = 市值浮亏 = (当日 mid 盯市 − 开仓中间价盯市) × 真实张数
  entry_cost = 开仓摩擦 = 开仓滑点 + 佣金（= 开仓日 pnl[0] 的绝对值，bt.realize 下恒 ≥ 0）
  total      = 累计浮亏含费用 = market − entry_cost
**触发判据用 total < 0**：笔记 Delegated research acceptance 的「存续且浮亏的 SPY 多日旧仓」
按累计浮亏（含开仓滑点与佣金）执行，这是冻结口径。
market < 0（排除开仓摩擦）只作**定义诊断**：见 trigger_market / stat_row 的两口径计数 /
run.py 的 definition_audit、definition_comparison。它不新增候选、不参与主矩阵。
因为 entry_cost ≥ 0 ⇒ market ≥ total ⇒ {market 触发日} ⊆ {total 触发日}；两种口径的日期差与
iwm_mon2 下单差都如实报告。笔记提醒「不要把上一周五开仓费用造成的必然浮亏当周一信号」，
该提醒由 definition_audit 的周一计数和额外触发日清单披露（若确实退化成近乎恒定减仓即为否证），
而不是把判据私改成 market。

离线防护
--------
1. 进程内禁用 socket.connect / connect_ex / create_connection；
2. data.yf_daily 在导入 signals/books/final 之前被替换成只读已有 parquet 的实现（不判断 mtime）；
3. final.gen_trades 替换成严格缓存读取，缓存缺失立即抛 FileNotFoundError（fail closed，不重建）；
4. 全程只读：不改 data/、不改共享缓存 out/trades/、不改现行源文件。
"""
from __future__ import annotations

import json
import pickle
import socket
import sys
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date
from functools import lru_cache
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
OPT = HERE.parent
ROOT = OPT.parents[3]
OUT = HERE / "out"
if str(OPT) not in sys.path:                     # 研究目录要用现行 opt 库（bt/strategy/final/...）
    sys.path.insert(0, str(OPT))

from bt import Trade, portfolio            # noqa: E402  （bt 只依赖 numpy/polars，不碰网络）
CAL_START = date(2023, 6, 1)
CAL_END = date(2026, 9, 23)
FOMC_PATCH = date(2023, 6, 14)
TIER = "B2"
GATE_TARGET = "iwm_mon2"
RISK_FRAC = 0.1
MAX_UTIL = 1.0
HALF = 0.5
CAPITALS = (25_000, 100_000, 1_000_000)
SLIPS = (0.5, 1.0)
SIZING_MODES = ("legacy", "current_equity")
CASES = ("baseline", "gate_half", "unconditional_half")
# 触发口径：GATE_BASIS 是冻结主口径；"market" 只允许用于定义诊断（run.py → definition_comparison）
GATE_BASIS = "total"
DEFINITION_BASES = ("total", "market")


def _block_network() -> None:
    def blocked(*a, **k):
        raise RuntimeError("offline guard: network access is forbidden in this research")
    socket.socket.connect = blocked
    socket.socket.connect_ex = blocked
    socket.create_connection = blocked


@dataclass
class Holding:
    """存续的 SPY 多日旧仓在某一天的已知状态（全部乘真实张数）。"""
    stream: str
    t0: str
    exp: str
    units: float
    market: float          # 市值浮亏（中间价盯市 − 开仓中间价）
    entry_cost: float      # 开仓摩擦（滑点 + 佣金）
    total: float           # 累计浮亏含费用 = market − entry_cost
    k: int                 # 已确认的 pnl 步数（= 当天及以前）

    def as_dict(self) -> dict:
        return {"stream": self.stream, "t0": self.t0, "exp": self.exp, "units": self.units,
                "market": self.market, "entry_cost": self.entry_cost, "total": self.total, "k": self.k}


def trigger_total(holdings: list[Holding]) -> bool:
    """**冻结主口径**：任何存续 SPY 多日旧仓的累计浮亏（含开仓滑点与佣金）< 0。"""
    return any(h.total < 0 for h in holdings)


def trigger_market(holdings: list[Holding]) -> bool:
    """定义诊断（不参与主矩阵）：市值浮亏 < 0，即排除开仓摩擦后的口径。"""
    return any(h.market < 0 for h in holdings)


def trigger_for(basis: str, holdings: list[Holding]) -> bool:
    """basis="total" = 冻结主口径；basis="market" = 只用于定义诊断。"""
    if basis == "total":
        return trigger_total(holdings)
    if basis == "market":
        return trigger_market(holdings)
    raise ValueError(f"未知触发口径 {basis!r}，只允许 {DEFINITION_BASES}")


class Offline:
    """离线环境 + 三条流回放。用法：

        off = Offline()                    # 建进程内离线环境（阻断联网、替换 yf_daily/gen_trades）
        trades = off.load_streams(0.5)     # B2 全部流（当日已知信息过滤后的真实成交）
        cal = off.calendar()               # 固定 B2 日历
        eq, done, log = off.simulate(trades, cal, 25_000, case="gate_half", sizing_mode="legacy",
                                     trigger_basis=gl.GATE_BASIS)   # 默认 = 冻结累计浮亏口径
    """

    def __init__(self, root: Path = ROOT):
        self.root = Path(root)
        self.rel = lambda p: Path(p).resolve().relative_to(self.root.resolve()).as_posix()
        if not (self.root / "IB2" / "AGENTS.md").exists():
            raise RuntimeError(f"不是预期的 IB2 工作区：{self.root}")
        if str(OPT) not in sys.path:
            sys.path.insert(0, str(OPT))
        _block_network()

        import data
        self.data = data
        data.yf_daily = self.yf_daily                      # 必须先替换：signals/books 会用到

        import final
        self.final = final
        final.gen_trades = self.gen_trades_cached

        import strategy
        self.strategy = strategy
        self.streams = strategy.STREAMS
        self.tiers = strategy.TIERS
        strategy._FOMC = frozenset(strategy.fomc_days() | {FOMC_PATCH})   # 进程内补历史决议日

        from g17_verify import sharpe_full
        from g_lib import report
        self.sharpe_full = sharpe_full
        self.report = report
        self.tier = self.tiers[TIER]
        self.gate_target = GATE_TARGET
        # SPY 多日(h>=2)流：B2 档位里只有 spy_fri5(h=5) 与 spy_thu6(h=6)
        self.spy_multi = frozenset(n for n in self.tier
                                   if self.streams[n].sym == "SPY" and self.streams[n].h >= 2)
        self._streams_cache: dict[float, dict] = {}

    # ------------------------------------------------------------ 只读输入
    @lru_cache(maxsize=None)
    def _read_daily(self, ticker: str, start: str) -> pl.DataFrame:
        return pl.read_parquet(self.data.YF / (ticker.replace("^", "_") + ".parquet"))

    def yf_daily(self, ticker: str, start: str = "1990-01-01") -> pl.DataFrame:
        """只读 data/yf 里已有的 parquet；文件缺失直接失败（不下载、不看 mtime）。"""
        path = self.data.YF / (ticker.replace("^", "_") + ".parquet")
        if not path.exists():
            raise FileNotFoundError(f"缺本地日线 {path}：离线研究不下载")
        return self._read_daily(ticker, start)

    @lru_cache(maxsize=None)
    def _cached_trades(self, cfg_json: str, slip: float) -> tuple:
        cfg = json.loads(cfg_json)
        p = self.final.OUT / "trades" / f"{cfg['sym']}_{self.final._key({**cfg, 'slip': slip})}.pkl"
        if not p.exists():
            raise FileNotFoundError(f"缺交易缓存 {p}：fail closed，不重建（gen_trades 被禁用）")
        return tuple(replace(x, info={}) for x in pickle.loads(p.read_bytes()))

    def gen_trades_cached(self, cfg: dict, slip: float = 0.5) -> list:
        return list(self._cached_trades(json.dumps(cfg, sort_keys=True, default=str), slip))

    # ------------------------------------------------------------ 三条流
    def load_streams(self, slip: float) -> dict:
        """按 strategy.backtest_spec + final.ENTRY + fomc_ok 过滤后的真实成交（不复制未来信息）。"""
        if slip in self._streams_cache:
            return self._streams_cache[slip]
        out = {}
        for name, w in self.tier.items():
            spec = self.strategy.backtest_spec(self.streams[name])
            gate = self.final.ENTRY[spec["entry"]]
            sig = self.final._sig()
            out[name] = [replace(x, info={"w": w / RISK_FRAC, "stream": name})
                         for x in self.gen_trades_cached(spec["cfg"], slip)
                         if x.t0 in sig and gate(sig[x.t0])
                         and self.strategy.fomc_ok(self.streams[name], x.t0, x.legs[0].exp)]
        self._streams_cache[slip] = out
        return out

    def flatten(self, streams: dict) -> list:
        return [x for v in streams.values() for x in v]

    def calendar(self, slip: float = 0.5) -> list[date]:
        """固定 B2 日历：B2 流的成交日期并集（同一入场过滤、**未补 2023-06-14**），
        裁到 [CAL_START, CAL_END]。与父代理验收参考（b2_acceptance/reference.py）逐日一致：
        2023-06-08/13/14 这 3 个只有「补日历后被删掉的交易」的日期也保留，值为 0 损益行。"""
        patched = self.strategy._FOMC
        try:
            self.strategy._FOMC = frozenset(patched - {FOMC_PATCH})
            self._streams_cache.pop(slip, None)
            cal = sorted({d for x in self.flatten(self.load_streams(slip)) for d in x.dates})
        finally:
            self.strategy._FOMC = patched
            self._streams_cache.pop(slip, None)
        return [d for d in cal if CAL_START <= d <= CAL_END]

    # ------------------------------------------------------------ 决策与回放
    def spy_holdings(self, opened: list) -> list[Holding]:
        """opened: [(trade, units, k)]，k 已完成当日及以前全部 pnl 确认（退出的仓已被剔除）。"""
        out = []
        for tr, u, k in opened:
            if tr.info.get("stream") not in self.spy_multi or k <= 0:
                continue
            total = float(u * np.sum(tr.pnl[:k]))
            cost = abs(float(u * tr.pnl[0]))     # 开仓摩擦（滑点+佣金）≥ 0，保证 market ≥ total
            out.append(Holding(tr.info["stream"], str(tr.t0), str(tr.legs[0].exp), float(u),
                               market=total + cost, entry_cost=cost, total=total, k=int(k)))
        return out

    def simulate(self, trades: list, cal: list[date], capital: float, case: str = "baseline",
                 sizing_mode: str = "legacy", trigger_basis: str = GATE_BASIS) -> tuple[pl.DataFrame, list, list]:
        """逐日权益（美元）+ 实际成交 [(trade, units)] + 决策日志。

        每个交易日：① 确认旧仓当日及以前的 pnl → ② 剔除当天退出的仓（当天退出不触发）
        → ③ 读存续 SPY 多日仓的已知浮亏定触发（trigger_basis="total" = 冻结累计浮亏口径；
        "market" 只用于定义诊断）→ ④ 定仓（legacy=上一日权益 / current_equity=含当日旧仓损益）
        → ⑤ 开新单（iwm_mon2 按触发与否减半）。顺序 = 原 bt.portfolio。
        """
        if case not in CASES:
            raise ValueError(case)
        if sizing_mode not in SIZING_MODES:
            raise ValueError(sizing_mode)
        if trigger_basis not in DEFINITION_BASES:
            raise ValueError(f"未知触发口径 {trigger_basis!r}，只允许 {DEFINITION_BASES}")
        by_t0 = defaultdict(list)
        for tr in trades:
            by_t0[tr.t0].append(tr)
        names = sorted({x.info["stream"] for x in trades})
        eq = float(capital)
        opened, rows, done, log = [], [], [], []
        for t in cal:
            pnl = 0.0
            by = dict.fromkeys(names, 0.0)
            keep = []
            for tr, u, k in opened:
                while k < len(tr.dates) and tr.dates[k] <= t:      # 多个 Book 日历不同：错过的日子并入当天
                    ch = u * tr.pnl[k]
                    pnl += ch
                    by[tr.info["stream"]] += ch
                    k += 1
                if k < len(tr.dates):                              # 到期的仓留在当天，今天确认完就不再存续
                    keep.append((tr, u, k))
            opened = keep
            used = sum(u * tr.risk for tr, u, _ in opened)
            sizing_equity = eq + pnl if sizing_mode == "current_equity" else eq

            holdings = self.spy_holdings(opened)
            hit_total, hit_market = trigger_total(holdings), trigger_market(holdings)
            hit = trigger_for(trigger_basis, holdings)
            halve = case == "unconditional_half" or (case == "gate_half" and hit)

            orders = []
            for tr in by_t0.get(t, []):
                stream = tr.info["stream"]
                w = tr.info["w"] * (HALF if (halve and stream == self.gate_target) else 1.0)
                target_full = float(np.floor(RISK_FRAC * tr.info["w"] * sizing_equity / tr.risk))
                target = float(np.floor(RISK_FRAC * w * sizing_equity / tr.risk))
                room = sizing_equity - used
                u = target
                if u * tr.risk > room:
                    u = float(np.floor(room / tr.risk))
                filled = u > 0
                if filled:
                    ch = u * tr.pnl[0]
                    pnl += ch
                    by[stream] += ch
                    used += u * tr.risk
                    done.append((tr, u))
                    if len(tr.dates) > 1:
                        opened.append((tr, u, 1))
                orders.append(dict(stream=stream, target_units_full=target_full, target_units=target,
                                   filled_units=u if filled else 0.0, filled=bool(filled),
                                   halved=bool(halve and stream == self.gate_target)))
            if holdings or orders:
                log.append(dict(date=t, case=case, sizing_mode=sizing_mode, halve=bool(halve),
                                trigger_basis=trigger_basis, trigger=bool(hit),
                                trigger_total=hit_total, trigger_market=hit_market,
                                holdings=[h.as_dict() for h in holdings], orders=orders))
            prev = eq
            eq += pnl
            rows.append((t, eq, used / eq if eq > 0 else float("nan"), *[by[n] / prev for n in names]))
        schema = [("date", pl.Date), ("equity", pl.Float64), ("util", pl.Float64)] + \
                 [(f"r_{n}", pl.Float64) for n in names]
        return pl.DataFrame(rows, schema=schema, orient="row"), done, log

    def portfolio_reference(self, trades: list, cal: list[date], capital: float) -> tuple[pl.DataFrame, list]:
        """原 bt.portfolio（无规则、legacy 时点），用来做逐日对齐自测。"""
        return portfolio(trades, cal, RISK_FRAC, max_util=MAX_UTIL, cash_rate=None,
                         integer_notional=capital)

    def stat_row(self, eq: pl.DataFrame, done: list, log: list, case: str, capital: float,
                 slip: float, sizing_mode: str, trigger_basis: str = GATE_BASIS) -> dict:
        """一行结果：口径要求的全部指标 + 触发/成交计数 + 两种触发定义的口径审计。

        triggers = 该 case 实际减半的天数（gate_half 用冻结 total 口径）；两种定义各自的
        触发日/被减半单数都单列，便于核对判据修正前后的差。
        """
        r = self.report(eq)
        triggers = [d for d in log if d["halve"] and d["case"] == "gate_half"]
        primary_days = [d for d in log if d["trigger_total"]]        # 冻结口径：累计浮亏 total < 0
        market_days = [d for d in log if d["trigger_market"]]        # 定义诊断：市值浮亏 market < 0
        extra = [d for d in primary_days if not d["trigger_market"]]  # 只由开仓摩擦多出来的日子

        def target_fills(days: list) -> int:
            return sum(1 for d in days for o in d["orders"]
                       if o["stream"] == self.gate_target and o["filled"])

        target_orders = [o for d in log for o in d["orders"] if o["stream"] == self.gate_target]
        return {
            "case": case, "capital": capital, "slip": slip, "sizing_mode": sizing_mode,
            "trigger_basis": trigger_basis,
            "start": str(eq["date"][0]), "end": str(eq["date"][-1]), "n_days": eq.height,
            "cagr": r["cagr"], "dd": r["dd"], "sharpe_full": self.sharpe_full(eq),
            "worst_m": r["worst_m"], "sharpe_daily": r["sharpe"],
            "IS": r["IS"], "REP": r["REP"], "IS_dd": r["IS_dd"], "REP_dd": r["REP_dd"],
            "P0": r["P0"], "P0_dd": r["P0_dd"], "DEV": r["DEV"], "DEV_dd": r["DEV_dd"],
            "triggers": len(triggers), "trigger_mondays": sum(d["date"].weekday() == 0 for d in triggers),
            "trigger_days_primary_definition": len(primary_days),
            "trigger_mondays_primary_definition": sum(d["date"].weekday() == 0 for d in primary_days),
            "trigger_days_market_definition": len(market_days),
            "trigger_mondays_market_definition": sum(d["date"].weekday() == 0 for d in market_days),
            "halved_orders_primary_definition": target_fills(primary_days),
            "halved_orders_market_definition": target_fills(market_days),
            "primary_only_trigger_days": len(extra),
            "primary_only_trigger_dates": [str(d["date"]) for d in extra[:20]],
            "market_only_trigger_days": sum(1 for d in market_days if not d["trigger_total"]),
            "trigger_days_with_holdings": sum(bool(d["holdings"]) for d in log),
            "fills": len(done), "contracts": float(sum(float(u) for _, u in done)),
            "target_orders": len(target_orders),
            "target_fills": sum(1 for o in target_orders if o["filled"]),
            "halved_orders": sum(1 for o in target_orders if o["halved"] and o["filled"]),
            "target_units": float(sum(o["filled_units"] for o in target_orders)),
            "avg_util": float(eq["util"].mean()), "peak_util": float(eq["util"].max()),
        }

    # ------------------------------------------------------------ 定义诊断（不新增候选）
    def definition_comparison(self, trades: list, cal: list[date], capital: float, slip: float,
                              sizing_mode: str = "legacy") -> dict:
        """精确比较冻结口径（total < 0）与定义诊断口径（market < 0）在 gate_half 上的差：

        触发日期集合差 + 每个日期的 iwm_mon2 目标/成交张数（并给出同一日期 baseline 的张数）。
        market 口径只在这里出现，主矩阵永远用 GATE_BASIS="total"。
        """
        hits = {}
        for basis in DEFINITION_BASES:
            eq, done, log = self.simulate(trades, cal, capital, "gate_half", sizing_mode, basis)
            hits[basis] = dict(eq=eq, done=done, log=log,
                               row=self.stat_row(eq, done, log, "gate_half", capital, slip,
                                                 sizing_mode, basis))
        _, _, log_b = self.simulate(trades, cal, capital, "baseline", sizing_mode)
        by_date = {}
        for basis, h in hits.items():
            for d in h["log"]:
                o = next((x for x in d["orders"] if x["stream"] == self.gate_target), None)
                if o is not None:
                    by_date.setdefault(d["date"], {})[basis] = dict(
                        target_units=o["target_units"], filled_units=o["filled_units"],
                        filled=o["filled"], halved=o["halved"])
        for d in log_b:                       # baseline 对照：这一天不作门控时 iwm_mon2 的张数
            o = next((x for x in d["orders"] if x["stream"] == self.gate_target), None)
            if o is not None:
                by_date.setdefault(d["date"], {})["baseline"] = dict(
                    target_units=o["target_units"], filled_units=o["filled_units"],
                    filled=o["filled"])
        trig = {b: {d["date"] for d in h["log"] if d["trigger_total" if b == "total" else "trigger_market"]}
                for b, h in hits.items()}
        diff_days = sorted(d for d, v in by_date.items()
                           if {"total", "market"} - set(v) or v.get("total") != v.get("market"))
        rows = []
        for d in diff_days:
            v = by_date[d]
            rows.append(dict(
                date=str(d), capital=float(capital), slip=float(slip), sizing_mode=sizing_mode,
                trigger_total=bool(d in trig["total"]), trigger_market=bool(d in trig["market"]),
                total_filled_units=v.get("total", {}).get("filled_units"),
                market_filled_units=v.get("market", {}).get("filled_units"),
                baseline_filled_units=v.get("baseline", {}).get("filled_units"),
                total_target_units=v.get("total", {}).get("target_units"),
                market_target_units=v.get("market", {}).get("target_units"),
                baseline_target_units=v.get("baseline", {}).get("target_units")))
        num_keys = ("cagr", "dd", "sharpe_full", "worst_m", "REP", "REP_dd", "triggers",
                    "trigger_mondays", "halved_orders", "target_units", "fills")
        return {
            "capital": capital, "slip": slip, "sizing_mode": sizing_mode,
            "primary_basis": "total", "diagnostic_basis": "market",
            "trigger_dates_primary_only": [str(d) for d in sorted(trig["total"] - trig["market"])],
            "trigger_dates_market_only": [str(d) for d in sorted(trig["market"] - trig["total"])],
            "n_trigger_days_primary": len(trig["total"]), "n_trigger_days_market": len(trig["market"]),
            "n_differences_in_target_orders": len(rows),
            "differences": rows,
            "metrics": {b: {k: h["row"][k] for k in num_keys} for b, h in hits.items()},
            "metrics_delta_primary_minus_market": {k: hits["total"]["row"][k] - hits["market"]["row"][k]
                                                  for k in num_keys},
        }


def equity_long(eq: pl.DataFrame, case: str, capital: float, slip: float, sizing_mode: str) -> pl.DataFrame:
    """逐日权益长表：date, case, capital, slip, sizing_mode, equity, util。"""
    return eq.select("date", "equity", "util").with_columns(
        pl.lit(case).alias("case"), pl.lit(float(capital)).alias("capital"),
        pl.lit(float(slip)).alias("slip"), pl.lit(sizing_mode).alias("sizing_mode")) \
        .select("date", "case", "capital", "slip", "sizing_mode", "equity", "util")


def decision_rows(log: list, capital: float, slip: float) -> list[dict]:
    """决策日志：触发日、当时存续 SPY 多日仓（含浮亏分解与真实张数）、iwm_mon2 目标张数。

    trigger_total = 冻结主口径，trigger_market = 定义诊断口径；trigger 是本次回放实际用的口径结果。
    """
    out = []
    for d in log:
        out.append({
            "date": str(d["date"]), "case": d["case"], "capital": float(capital), "slip": float(slip),
            "sizing_mode": d["sizing_mode"], "trigger_basis": d["trigger_basis"],
            "trigger": int(d["trigger"]), "halve": int(d["halve"]),
            "trigger_total": int(d["trigger_total"]), "trigger_market": int(d["trigger_market"]),
            "n_spy_open": len(d["holdings"]),
            "spy_holdings": json.dumps(d["holdings"], ensure_ascii=False, default=str),
            "orders": json.dumps([o for o in d["orders"] if o["stream"] == GATE_TARGET],
                                 ensure_ascii=False, default=str),
            "n_orders": len(d["orders"]),
        })
    return out


def trade_fingerprint(tr: Trade) -> tuple:
    """Trade 的完整指纹，用来证明输入对象没被原地修改。"""
    return (tr.t0, tuple((l.exp, l.right, l.strike, l.qty) for l in tr.legs), tr.cost0, tr.risk,
            tuple(tr.dates), tr.pnl.tobytes(), tr.exit, json.dumps(tr.info, sort_keys=True, default=str))
