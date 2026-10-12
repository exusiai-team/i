"""报表：结果登记表 IB2/scripts/results.csv（每个策略一行，按名字覆盖）与 RESULT.md 的总览表（按全段 Calmar 排，
重写 <!-- overview:start --> 与 <!-- overview:end --> 之间的内容，不手改数字）。"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[2]
RESULTS = IB2 / "scripts" / "results.csv"
RESULT_MD = IB2 / "RESULT.md"
START, END = "<!-- overview:start -->", "<!-- overview:end -->"
COLS = ["name", "status", "engine", "full_cagr", "full_dd", "full_calmar", "full_sharpe", "is_cagr", "is_dd", "oos_cagr", "oos_dd",
        "m1_cagr", "m1_dd", "m1_calmar", "tail3", "tail12", "fallback", "n_trades", "updated"]


def row(name: str, status: str, runs: dict, summaries: dict, tail: dict, engine: str = "scripts") -> dict:
    f, i, o, m = (summaries[k] for k in ("FULL", "IS", "OOS", "FULL_1M"))
    tr = runs["FULL"].trades
    return dict(name=name, status=status, engine=engine, full_cagr=f["cagr"], full_dd=f["maxdd"], full_calmar=f["calmar"],
                full_sharpe=f["sharpe"], is_cagr=i["cagr"], is_dd=i["maxdd"], oos_cagr=o["cagr"], oos_dd=o["maxdd"], m1_cagr=m["cagr"],
                m1_dd=m["maxdd"], m1_calmar=m["calmar"], tail3=tail.get(0.03), tail12=tail.get(0.12),
                fallback=float(tr["fallback"].mean()) if tr.height else 0.0, n_trades=tr.height,
                updated=date.today().isoformat())


def upsert(rows: list[dict], path: Path = RESULTS) -> pl.DataFrame:
    new = pl.DataFrame(rows).select(COLS)
    if path.exists():
        old = pl.read_csv(path).filter(~pl.col("name").is_in(new["name"].to_list()))
        old = old.with_columns(pl.lit(None).alias(c) for c in COLS if c not in old.columns)   # 新加的列，旧行留空
        new = pl.concat([old.select(COLS), new], how="vertical_relaxed")
    new.write_csv(path)
    return new


def _pct(x) -> str:
    return "—" if x is None else f"{x:.1%}".replace("-", "−")


def _pair(a, b) -> str:
    return f"{_pct(a)} / {_pct(b)}"


def _x(x) -> str:
    return "—" if x is None else f"{x:.2f}"


def write_overview(df: pl.DataFrame, md: Path = RESULT_MD) -> None:
    df = df.sort("full_calmar", descending=True, nulls_last=True)
    out = ["| # | 策略 | 状态 | 全段年化 / 回撤 | 全段 Calmar | 全段 Sharpe | IS 年化 / 回撤 | OOS 年化 / 回撤 "
           "| $1M 全段年化 / 回撤（Calmar） | 同跌 3% / 12%（IS） | 退回 EOD 成交 | 成交笔数 |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for k, r in enumerate(df.iter_rows(named=True), 1):
        nm = r["name"].split(":", 1)[-1]
        nm = f"**{nm}**" if r["status"] in ("默认", "可选") else nm
        out.append(f"| {k} | {nm} | {r['status']} | {_pair(r['full_cagr'], r['full_dd'])} | "
                   f"{_x(r['full_calmar'])} | {_x(r.get('full_sharpe'))} | {_pair(r['is_cagr'], r['is_dd'])} | "
                   f"{_pair(r['oos_cagr'], r['oos_dd'])} | {_pair(r['m1_cagr'], r['m1_dd'])}（{_x(r['m1_calmar'])}） | "
                   f"{_pct(r['tail3'])} / {_pct(r['tail12'])} | {_pct(r['fallback'])} | {r['n_trades']} |")
    s = md.read_text(encoding="utf-8")
    a, b = s.index(START) + len(START), s.index(END)
    md.write_text(s[:a] + "\n" + "\n".join(out) + "\n" + s[b:], encoding="utf-8")
