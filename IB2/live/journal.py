"""决策与订单流水：runs/<美东日期>.jsonl 逐行追加（README 二.2 决策留档；runs/ 不入库）。"""
from __future__ import annotations

import dataclasses
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
RUNS = Path(__file__).resolve().parent / "runs"


def _default(x):
    if dataclasses.is_dataclass(x):
        return dataclasses.asdict(x)
    if hasattr(x, "tolist"):
        return x.tolist()
    return str(x)


def record(kind: str, **data) -> dict:
    now = datetime.now(ET)
    row = {"ts": now.isoformat(), "kind": kind, **data}
    RUNS.mkdir(exist_ok=True)
    with open(RUNS / f"{now.date()}.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False, default=_default) + "\n")
    print(f"[journal] {kind} {json.dumps(data, ensure_ascii=False, default=_default)[:600]}", flush=True)
    return row
