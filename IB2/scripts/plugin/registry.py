"""按名字取策略。策略一律放在 IB2/strategy/，一个策略一个 py 文件，框架按文件自动发现，不用在这里登记。
每个策略文件要有：
  STRATEGY   插件类（继承 scripts.plugin.base.Strategy），构造参数是变体名
  VARIANTS   变体名 → 参数（同一策略的不同档，如 VS15 / VS1）；第一个是默认
取法：变体名（"VS15"）、文件名（"vs15" = 默认变体）或 "文件名:变体"（"vs15:VS1"）。变体名在所有策略文件间不能重复。"""
from __future__ import annotations

import importlib
from pathlib import Path

STRATEGY_DIR = Path(__file__).resolve().parents[2] / "strategy"


def modules() -> dict:
    """文件名 → 模块。"""
    return {p.stem: importlib.import_module(f"strategy.{p.stem}")
            for p in sorted(STRATEGY_DIR.glob("*.py")) if not p.stem.startswith("_")}


def get(name: str):
    mods = modules()
    if ":" in name:
        stem, variant = name.split(":", 1)
        return mods[stem].STRATEGY(variant)
    if name in mods:
        return mods[name].STRATEGY(next(iter(mods[name].VARIANTS)))
    hits = [m for m in mods.values() if name in m.VARIANTS]
    if len(hits) > 1:
        raise KeyError(f"variant {name} defined in several strategy files")
    if not hits:
        raise KeyError(f"unknown strategy: {name}")
    return hits[0].STRATEGY(name)


def names() -> list[str]:
    return [f"{stem}:{v}" for stem, m in modules().items() for v in m.VARIANTS]
