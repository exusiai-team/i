"""按名字取策略："VS15" 或 "weekday_spreads:VS15"。新策略在 FACTORIES 里登记一个前缀。"""
from __future__ import annotations

from scripts.strategies.weekday_spreads import TIERS, WeekdaySpreads

FACTORIES = {"weekday_spreads": WeekdaySpreads}


def get(name: str):
    if ":" in name:
        kind, arg = name.split(":", 1)
        return FACTORIES[kind](arg)
    if name in TIERS:
        return WeekdaySpreads(name)
    raise KeyError(f"unknown strategy: {name}")


def names() -> list[str]:
    return [f"weekday_spreads:{t}" for t in TIERS]
