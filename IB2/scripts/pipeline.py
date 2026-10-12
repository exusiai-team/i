"""通用步骤执行器：每步声明输入、输出与动作；输出缺失或比最新的输入旧才重跑（force 全部重跑）。
各策略要的缓存由它自己声明步骤；框架现有的一步是分钟快照（engine.market 按月建、原始文件更新后重建）。"""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


@dataclass
class Step:
    name: str
    inputs: Callable[[], list[Path]]
    outputs: Callable[[], list[Path]]
    action: Callable[[], object]

    def stale(self) -> bool:
        outs = self.outputs()
        if not outs or not all(p.exists() for p in outs):
            return True
        ins = [p for p in self.inputs() if p.exists()]
        return bool(ins) and min(p.stat().st_mtime for p in outs) < max(p.stat().st_mtime for p in ins)


def run(steps: list[Step], force: bool = False) -> list[tuple[str, str, float]]:
    out = []
    for s in steps:
        if force or s.stale():
            t = time.perf_counter()
            s.action()
            out.append((s.name, "built", time.perf_counter() - t))
        else:
            out.append((s.name, "fresh", 0.0))
    return out
