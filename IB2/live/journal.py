"""决策与订单流水：runs/<美东日期>.jsonl 逐行追加（README 二.2 决策留档；runs/ 不入库）。"""
from __future__ import annotations

import dataclasses
import json
from datetime import datetime
from pathlib import Path

from live import console
from live.console import ET

RUNS = Path(__file__).resolve().parent / "runs"


def _default(x):
    if dataclasses.is_dataclass(x):
        return dataclasses.asdict(x)
    if hasattr(x, "tolist"):
        return x.tolist()
    return str(x)


def rows_since(t: datetime) -> list[dict]:
    """t（带时区）以后写进当天流水的行。"""
    p = RUNS / f"{t.astimezone(ET).date()}.jsonl"
    if not p.exists():
        return []
    with open(p, encoding="utf-8") as f:
        return [r for x in f if x.strip() and datetime.fromisoformat((r := json.loads(x))["ts"]) >= t]


def submitted_today(job: str) -> bool:
    """今天的流水里是否已有该 Job 的 submit（重启不重复下单）。"""
    p = RUNS / f"{datetime.now(ET).date()}.jsonl"
    if not p.exists():
        return False
    with open(p, encoding="utf-8") as f:
        return any((r := json.loads(x))["kind"] == "submit" and r.get("job") == job for x in f if x.strip())


def _tidy(x):
    """终端回显用：浮点去掉表示误差（2238.7250000000004 → 2238.725），None 不显示。"""
    if isinstance(x, float):
        return float(f"{x:.10g}")
    if isinstance(x, dict):
        return {k: _tidy(v) for k, v in x.items() if v is not None}
    if isinstance(x, (list, tuple)):
        return [_tidy(v) for v in x]
    return x


def _echo(data: dict) -> tuple[str, str]:
    """回显的 (Job, detail)：Job 取 job（IWMW 的流水写 stream）；detail = why 加其余 k=v（值是标量就直接写，容器写紧凑 JSON），超长截断。"""
    d = _tidy(json.loads(json.dumps(data, ensure_ascii=False, default=_default)))
    job, why = str(d.pop("job", "") or d.pop("stream", "")), str(d.pop("why", ""))
    rest = " ".join(f"{k}={v if not isinstance(v, (dict, list)) else json.dumps(v, ensure_ascii=False, separators=(',', ':'))}"
                    for k, v in d.items())
    detail = " ".join(x for x in (why, rest) if x)
    return job, detail if len(detail) <= 300 else detail[:297] + "..."


def record(kind: str, echo: bool = True, **data) -> dict:
    """写一行流水（原样、全精度）；echo 时在终端回显一条事件行（已另有人话输出的记录给 echo=False）。"""
    now = datetime.now(ET)
    row = {"ts": now.isoformat(), "kind": kind, **data}
    RUNS.mkdir(exist_ok=True)
    with open(RUNS / f"{now.date()}.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False, default=_default) + "\n")
    if echo:
        job, detail = _echo(data)
        console.event(job, kind, detail, now=now)
    return row
