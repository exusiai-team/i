"""#41 R30：拆解 iwm_fri2 的真实利润落在哪个持有时段。

只读消费 scripts 回测结果与真实盘口，不改策略。阶段使用持仓价差的 NBBO 中间价路径解释，
首段以实际开仓净价和开仓手续费起算，最后残差保留真实平仓 / 到期 / 买回 / 手续费，
所以每笔阶段合计必须与交易表 pnl 对账。

在 IB2/ 下运行：python -B sellput/explore/r30/anatomy.py
输出：sellput/explore/r30/out/（逐笔 parquet、阶段 csv、markdown 报告）。
"""
from __future__ import annotations

import math
import sys
from collections import defaultdict
from datetime import date, time
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
from scripts import spec  # noqa: E402
from scripts.__main__ import CACHE, load_market  # noqa: E402
from scripts.engine.contract import Leg, OptionContract  # noqa: E402
from scripts.engine.fill import mid_net  # noqa: E402
from scripts.plugin import registry  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
VARIANTS = ("VS15", "VS15M5XRS3")
FLOWS = (("IWM", "iwm_fri2_d25_w2"), ("SPY", "spy_fri2_d15_w2"))


def parse_legs(s: str) -> tuple[Leg, ...]:
    legs = []
    for x in s.split(";"):
        ratio = int(x[:2])
        body = x[2:]
        i = next(k for k, c in enumerate(body) if c.isdigit())
        sym, ymd, strike = body[:i], body[i:i + 6], float(body[i + 7:])
        exp = date(2000 + int(ymd[:2]), int(ymd[2:4]), int(ymd[4:]))
        legs.append(Leg(OptionContract(sym, exp, strike, "P"), ratio))
    return tuple(legs)


def mid_at(market, legs, day, minute=None) -> float | None:
    bid, ask = market.quotes([x.contract for x in legs], day, minute)
    value = float(mid_net(legs, bid, ask))
    return value if math.isfinite(value) else None


def first_mid(market, legs, day) -> float | None:
    times, bid, ask = market.minute_path([x.contract for x in legs], day, time(9, 30), time(16, 0))
    if not times:
        return None
    values = mid_net(legs, bid, ask)
    good = np.flatnonzero(np.isfinite(values))
    return float(values[int(good[0])]) if len(good) else None

def opening_mid(market, legs, opened) -> float | None:
    if opened.time() >= spec.MARKET_CLOSE:
        return mid_at(market, legs, opened.date())
    times, bid, ask = market.minute_path([x.contract for x in legs], opened.date(), opened.time(), opened.time())
    if not times:
        return None
    values = mid_net(legs, bid, ask)
    good = np.flatnonzero(np.isfinite(values))
    return float(values[int(good[0])]) if len(good) else None


def phase_label(day: date, expiration: date, first_after_open: bool) -> str:
    if first_after_open:
        return "fri_close"
    if day == expiration:
        return "expiry_day"
    return "mon_day"


def analyse(name: str, flow: str, tag: str, underlying: str) -> tuple[pl.DataFrame, dict]:
    strategy = registry.get(name)
    market = load_market([strategy])
    trades = pl.read_parquet(CACHE / f"{name}_FULL_25000" / "trades.parquet")
    trades = trades.filter(pl.col("tag") == tag)
    rows = []
    coverage = defaultdict(int)
    for trade in trades.iter_rows(named=True):
        legs = parse_legs(trade["legs"])
        underlyings = {x.contract.underlying for x in legs}
        if underlyings != {underlying}:
            coverage[f"non_{underlying}_excluded"] += 1
            continue
        opened, closed, expiration = trade["opened"], trade["closed"], trade["expiration"]
        days = market.days(opened.date(), closed.date())
        eod = {d: mid_at(market, legs, d) for d in days}
        first = {d: first_mid(market, legs, d) for d in days}
        missing_eod = [d for d, v in eod.items() if v is None]
        missing_first = [d for d, v in first.items() if v is None]
        coverage["trades"] += 1
        coverage["missing_eod"] += bool(missing_eod)
        coverage["missing_first"] += bool(missing_first)
        credit = -float(trade["open_net"])
        qty = int(trade["qty"])
        amounts = []
        total = 0.0
        first_day = opened.date()
        if eod.get(first_day) is not None:
            open_mid = opening_mid(market, legs, opened)
            if open_mid is not None:
                edge = (credit + open_mid) * spec.MULTIPLIER * qty          # mid_net 是开仓净付：收钱为负
                move = (eod[first_day] - open_mid) * spec.MULTIPLIER * qty
                fee = -2 * spec.FEE_PER_CONTRACT * qty
                amounts.extend((("entry_edge", edge, first_day), ("fri_intraday", move, first_day), ("open_fees", fee, first_day)))
                total += edge + move + fee
            else:
                amount = (credit + eod[first_day]) * spec.MULTIPLIER * qty - 2 * spec.FEE_PER_CONTRACT * qty
                amounts.append((phase_label(first_day, expiration, True), amount, first_day))
                total += amount
        else:
            coverage["unreconciled"] += 1
        ordered = [d for d in days if d != first_day]
        previous = eod.get(first_day)
        for d in ordered:
            fm, em = first.get(d), eod.get(d)
            if previous is not None and fm is not None:
                label = "weekend_gap" if (d - first_day).days >= 3 and d.weekday() == 0 else "overnight_gap"
                amount = (fm - previous) * spec.MULTIPLIER * qty
                amounts.append((label, amount, d))
                total += amount
            if fm is not None and em is not None:
                amount = (em - fm) * spec.MULTIPLIER * qty
                amounts.append((phase_label(d, expiration, False), amount, d))
                total += amount
            if em is not None:
                previous = em
        residual = float(trade["pnl"]) - total
        residual_label = "expiry_residual" if closed.date() == expiration else "close_residual"
        amounts.append((residual_label, residual, closed.date()))
        total += residual
        error = total - float(trade["pnl"])
        reconciled = abs(error) <= 0.01
        coverage["reconciled"] += reconciled
        for phase, amount, day in amounts:
            rows.append({
                "strategy": name, "flow": flow, "id": trade["id"], "opened": opened, "closed": closed,
                "expiration": expiration, "year": opened.year, "sample": "IS" if opened.date() <= spec.IS_END else "OOS",
                "exit": trade["exit"], "qty": qty, "trade_pnl": float(trade["pnl"]),
                "phase": phase, "phase_day": day, "amount": amount, "reconciled": reconciled,
                "reconcile_error": error, "missing_eod": len(missing_eod), "missing_first": len(missing_first),
            })
    frame = pl.DataFrame(rows)
    coverage = dict(coverage)
    coverage["pnl_total"] = float(trades["pnl"].sum())
    coverage["phase_total"] = float(frame["amount"].sum()) if frame.height else 0.0
    coverage["max_abs_error"] = float(frame.select(pl.col("reconcile_error").abs().max()).item()) if frame.height else None
    return frame, coverage


def write_report(all_rows: pl.DataFrame, audits: dict[str, dict]) -> None:
    OUT.mkdir(exist_ok=True)
    all_rows.write_parquet(OUT / "phase_rows.parquet")
    summary = (all_rows.group_by("strategy", "flow", "sample", "year", "phase")
               .agg(pl.len().alias("rows"), pl.col("amount").sum().alias("amount"),
                    pl.col("amount").mean().alias("mean"))
               .sort("strategy", "flow", "sample", "year", "phase"))
    summary.write_csv(OUT / "phase_summary.csv")
    overall = (all_rows.group_by("strategy", "flow", "sample", "phase")
               .agg(pl.len().alias("rows"), pl.col("amount").sum().alias("amount"),
                    pl.col("amount").mean().alias("mean"))
               .sort("strategy", "flow", "sample", "phase"))

    def markdown(table: pl.DataFrame) -> str:
        cols = table.columns
        out = ["| " + " | ".join(cols) + " |", "| " + " | ".join("---" for _ in cols) + " |"]
        for row in table.iter_rows():
            out.append("| " + " | ".join(str(x) for x in row) + " |")
        return "\n".join(out)

    lines = ["# R30：周五→周二 put spread 利润时段拆解", "", "这是路径归因，不是新策略回测。阶段金额严格加总到交易表 pnl；阶段内使用 NBBO 中间价解释路径，最后 residual 保留实际平仓/结算/费用。", "", "## 对账与覆盖", ""]
    for key, audit in audits.items():
        lines += [f"### {key}", "", "```text", str(audit), "```", ""]
    lines += ["## IS / OOS 阶段汇总", "", markdown(overall), "", "## 年度阶段汇总", "", markdown(summary), ""]
    (OUT / "phase_report.md").write_text("\n".join(lines), encoding="utf-8")
    print((OUT / "phase_report.md").resolve())
    print(overall)


def main():
    frames, audits = [], {}
    for name in VARIANTS:
        for underlying, tag in FLOWS:
            frame, audit = analyse(name, underlying, tag, underlying)
            frames.append(frame)
            audits[f"{name} / {underlying}"] = audit
            print(name, underlying, audit)
    write_report(pl.concat(frames), audits)

if __name__ == "__main__":
    main()
