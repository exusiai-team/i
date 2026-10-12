"""改 plugin / 框架后的逐位核对（IB2/AGENTS.md 七.1）：全部 weekday 变体 × (FULL, OOS, $1M) 回测，存 equity / trades / events。

  python -B sellput/explore/index_sub/bitcheck.py run  <IB2 根> <输出目录> [变体 …]   在给定的 IB2 副本（如改前的 worktree）上跑
  python -B sellput/explore/index_sub/bitcheck.py diff <目录 A> <目录 B>              两边共同的结果逐个 DataFrame.equals

run 只跑两边都有的变体时传变体名；不传 = 该副本里全部 WeekdaySpreads 变体。"""
from __future__ import annotations

import sys
from pathlib import Path


def run(root: Path, out: Path, names: list[str]):
    sys.path.insert(0, str(root))
    from scripts import spec
    from scripts.__main__ import load_market
    from scripts.engine.backtest import backtest
    from scripts.plugin import registry
    from scripts.plugin.weekday import WeekdaySpreads

    sts = [registry.get(n) for n in (names or registry.names())]
    sts = [s for s in sts if isinstance(s, WeekdaySpreads)]
    out.mkdir(parents=True, exist_ok=True)
    m = load_market(sts)
    for s in sts:
        for w, cap in (("FULL", spec.CAPITAL), ("OOS", spec.CAPITAL), ("FULL", spec.CAPITAL_BIG)):
            p = out / f"{s.name}_{w}_{int(cap)}"
            if (p / "equity.parquet").exists():
                continue
            s.reset()
            backtest(s, m, cap, w).save(p)
            print(p.name, flush=True)


def diff(a: Path, b: Path):
    import polars as pl
    same = bad = 0
    for p in sorted(a.iterdir()):
        q = b / p.name
        if not q.is_dir():
            continue
        for f in sorted(p.glob("*.parquet")):
            x, y = pl.read_parquet(f), pl.read_parquet(q / f.name)
            if x.equals(y):
                same += 1
            else:
                bad += 1
                print("DIFF", p.name, f.name)
    print(f"相同 {same}，不同 {bad}")


if __name__ == "__main__":
    cmd, *args = sys.argv[1:]
    if cmd == "run":
        run(Path(args[0]).resolve(), Path(args[1]).resolve(), args[2:])
    else:
        diff(Path(args[0]), Path(args[1]))
