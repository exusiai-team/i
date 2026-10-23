"""#41 记录 54 的评估：迷你指数期权（MRUT / XSP）变体对原档。只读、不写 results.csv（算进步的再用 python -m scripts evaluate 进榜）。

  python -B sellput/explore/index_sub/evaluate.py VS15IXR:VS15 [VS15IX:VS15 …]

每对输出 out/<新>_vs_<原>.md：
  - gate.evaluate 的硬规矩与亮点（全段 / IS / OOS / $1M、同跌、去最好一笔 / 一周、逐年、配对）；
  - 记录 28 的底线另要的 IS $1M（$25k 与 $1M 下 IS、全段的年化与 Calmar 都不降低）；
  - 换成迷你指数的成交覆盖：各流开在哪个合约、笔数与盈亏；原档的买回笔数与盈亏；
  - 容量：每笔迷你指数单的张数对开仓那一分钟短腿 bid size、长腿 ask size（$25k 与 $1M）。"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
IB2 = HERE.parents[2]
sys.path.insert(0, str(IB2))

import polars as pl  # noqa: E402

from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.evaluate import gate  # noqa: E402
from scripts.evaluate.metrics import summary  # noqa: E402
from scripts.evaluate.stress import parse_legs  # noqa: E402
from scripts.plugin import registry  # noqa: E402

sys.path.insert(0, str(IB2 / "download"))
import hive  # noqa: E402

OUT = HERE / "out"
MINI = ("MRUT", "XSP")


def _quote_file(sym: str, d) -> Path | None:
    fs = sorted(f for p in hive.dirs("option_quote_1m", sym, a=d, b=d) for f in p.glob(f"{sym}_quote_1m_*_{d:%Y%m}.parquet"))
    return fs[0] if fs else None


def capacity(trades: pl.DataFrame) -> pl.DataFrame:
    """迷你指数单：开仓那一分钟（含）以前最后一笔报价的短腿 bid size、长腿 ask size。盘中开仓才有；收盘 EOD 开的标 None。"""
    rows = []
    for t in trades.iter_rows(named=True):
        legs = parse_legs(t["legs"])
        u = legs[0].contract.underlying
        if u not in MINI:
            continue
        at: datetime = t["opened"]
        sz = {}
        f = _quote_file(u, at.date()) if at.time() < spec.MARKET_CLOSE else None
        if f is not None:
            for x in legs:
                c = x.contract
                q = (pl.scan_parquet(f)
                     .filter((pl.col("expiration") == c.expiration.isoformat()) & (pl.col("strike") == c.strike)
                             & (pl.col("right") == "PUT") & (pl.col("timestamp").dt.date() == at.date())
                             & (pl.col("timestamp").dt.time() <= at.time()) & (pl.col("bid") >= 0) & (pl.col("ask") > 0))
                     .sort("timestamp").select("bid_size", "ask_size").last().collect())
                if q.height:
                    sz["short" if x.ratio < 0 else "long"] = q["bid_size"][0] if x.ratio < 0 else q["ask_size"][0]
        rows.append(dict(tag=t["tag"], opened=at, qty=t["qty"], short_bid_size=sz.get("short"), long_ask_size=sz.get("long")))
    return pl.DataFrame(rows, schema=dict(tag=pl.String, opened=pl.Datetime, qty=pl.Int64, short_bid_size=pl.Int64,
                                          long_ask_size=pl.Int64))


def _cap_line(c: pl.DataFrame, label: str) -> str:
    known = c.filter(pl.col("short_bid_size").is_not_null() & pl.col("long_ask_size").is_not_null())
    over = known.filter((pl.col("qty") > pl.col("short_bid_size")) | (pl.col("qty") > pl.col("long_ask_size")))
    share = over.height / known.height if known.height else float("nan")
    med = known.select(pl.col("qty").median(), pl.col("short_bid_size").median(), pl.col("long_ask_size").median()).row(0) if known.height else (None,) * 3
    return (f"| {label} | {c.height} | {known.height} | {over.height} | {share:.0%} | {med[0]} | {med[1]} | {med[2]} |")


def mix(res) -> pl.DataFrame:
    t = res.trades.with_columns(pl.col("legs").str.extract(r"[+-]\d+([A-Z]+)\d{6}").alias("u"),
                                pl.col("tag").str.replace(r"~.*", "").alias("stream"))
    return (t.group_by("stream", "u", "exit").agg(pl.len().alias("n"), pl.col("pnl").sum().round(0).alias("pnl"))
            .sort("stream", "u", "exit"))


def _md(df: pl.DataFrame) -> str:
    cols = df.columns
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    out += ["| " + " | ".join("" if v is None else str(v) for v in r) + " |" for r in df.iter_rows()]
    return "\n".join(out)


def main(pairs):
    OUT.mkdir(exist_ok=True)
    sts = {n: registry.get(n) for p in pairs for n in p.split(":")}
    m = load_market(list(sts.values()))
    for p in pairs:
        a, b = p.split(":")
        v = gate.evaluate(sts[a], sts[b], m)
        ra, rb = v.numbers["runs_new"], v.numbers["runs_base"]
        is1m = {n: summary(r["FULL_1M"].until(spec.IS_END)) for n, r in ((a, ra), (b, rb))}   # 同 run_set 的 IS 截法
        cap = capacity(ra["FULL"].trades)
        cap1m = capacity(ra["FULL_1M"].trades)
        lines = [f"# {a} 对 {b}", "", v.markdown(), "", "## 记录 28 底线：IS 与全段 × $25k / $1M", "",
                 "| 段 | 新 年化 / 回撤 / Calmar | 原 年化 / 回撤 / Calmar | 年化与 Calmar 都不降低 |", "|---|---|---|---|"]
        rows = [("全段 $25k", v.numbers["new"]["FULL"], v.numbers["base"]["FULL"]),
                ("IS $25k", v.numbers["new"]["IS"], v.numbers["base"]["IS"]),
                ("全段 $1M", v.numbers["new"]["FULL_1M"], v.numbers["base"]["FULL_1M"]),
                ("IS $1M", is1m[a], is1m[b])]
        for nm, x, y in rows:
            ok = x["cagr"] >= y["cagr"] - 1e-12 and x["calmar"] >= y["calmar"] - 1e-12
            lines.append(f"| {nm} | {x['cagr']:.1%} / {x['maxdd']:.1%} / {x['calmar']:.2f} | "
                         f"{y['cagr']:.1%} / {y['maxdd']:.1%} / {y['calmar']:.2f} | {'✅' if ok else '❌'} |")
        lines += ["", "## 容量（迷你指数单的张数对开仓那一分钟的盘口量）", "",
                  "| 本金 | 迷你指数单 | 有盘中报价 | 张数 > 盘口量 | 占比 | 张数中位数 | 短腿 bid size 中位数 | 长腿 ask size 中位数 |",
                  "|---|---|---|---|---|---|---|---|", _cap_line(cap, "$25k"), _cap_line(cap1m, "$1M"),
                  "", "## 全段 $25k 各流开在哪个合约、怎么出场", "", _md(mix(ra["FULL"])),
                  "", f"## 原档 {b} 全段 $25k", "", _md(mix(rb["FULL"]))]
        (OUT / f"{a}_vs_{b}.md").write_text("\n".join(lines), encoding="utf-8")
        cap.write_csv(OUT / f"{a}_capacity_25k.csv")
        print("\n".join(lines[:3]), flush=True)
        print(f"→ {OUT / f'{a}_vs_{b}.md'}", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
