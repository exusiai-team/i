"""改 plugin 后逐位核对（AGENTS 七.1）：全部 weekday 变体（不含本轮新加的）× (FULL, OOS, $1M) 的 equity / trades / events。
在改前、改后两棵树里各跑一次 `run <输出目录>`，再 `cmp <目录A> <目录B>` 用 DataFrame.equals 比。
用法（在要跑的那棵树的 IB2/ 下）：python -B -W ignore sellput/explore/r31/bitcheck.py run <out>；python -B sellput/explore/r31/bitcheck.py cmp <a> <b>"""
import sys
from pathlib import Path

import polars as pl

IB2 = Path.cwd()
sys.path.insert(0, str(IB2))
NEW = {"VS15AM", "VS15MIDAM", "VS15AM1030", "VS15F2AM",                                  # 本轮新加的（改前的树里没有）
       "VS15IX", "VS15MIDIX", "VS15IXR", "VS15IXS"}                                       # 迷你指数档（本机没有 MRUT / XSP 数据）


def run(out):
    from scripts import spec
    from scripts.__main__ import load_market
    from scripts.engine.backtest import backtest
    from scripts.plugin import registry
    from scripts.plugin.weekday import WeekdaySpreads
    names = [n for n in registry.names() if isinstance(registry.get(n), WeekdaySpreads) and n not in NEW]
    sts = [registry.get(n) for n in names]
    m = load_market(sts)
    for st in sts:
        for w, cap in (("FULL", spec.CAPITAL), ("OOS", spec.CAPITAL), ("FULL", spec.CAPITAL_BIG)):
            d = Path(out) / f"{st.name}_{w}_{int(cap)}"
            if not (d / "meta.json").exists():                 # 断点续跑
                backtest(st, m, cap, w).save(d)
    print(len(names), "variants")


def cmp(a, b):
    a, b = Path(a), Path(b)
    bad, n = [], 0
    for d in sorted(p.name for p in a.iterdir()):
        for f in ("equity", "trades", "events"):
            n += 1
            if not pl.read_parquet(a / d / f"{f}.parquet").equals(pl.read_parquet(b / d / f"{f}.parquet")):
                bad.append((d, f))
    print(n, "tables;", "all equal" if not bad else f"DIFF {bad}")


if __name__ == "__main__":
    {"run": run, "cmp": cmp}[sys.argv[1]](*sys.argv[2:])
