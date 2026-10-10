"""试验登记表 IB2/trials.csv（AGENTS.md 五.3）：每个试过的方向一行，n_variants 合计 = DSR 打折用的 N（不含 grid 行）。"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import polars as pl

PATH = Path(__file__).resolve().parents[2] / "trials.csv"


def count(path: Path = PATH) -> int:
    t = pl.read_csv(path)
    return int(t.filter(pl.col("outcome") != "grid")["n_variants"].sum())


def register(direction: str, n_variants: int, saw_oos: str, outcome: str, note: str, path: Path = PATH) -> str:
    t = pl.read_csv(path, infer_schema_length=0)
    n = max(int(x[1:]) for x in t["id"].to_list()) + 1
    tid = f"T{n:03d}"
    row = pl.DataFrame({"id": [tid], "date": [date.today().isoformat()], "direction": [direction],
                        "n_variants": [str(n_variants)], "saw_oos": [saw_oos], "outcome": [outcome], "note": [note]})
    pl.concat([t, row.select(t.columns)]).write_csv(path)
    return tid
