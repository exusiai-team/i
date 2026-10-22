"""热缓存下 load_market + FULL 回测：改前的树（bitcheck 导出的 base）与本树交替成对量，共用 scripts/_cache。
用法：python -B warm_pair.py <base 树的 IB2 目录> QQQW [轮数]；base 树里的 data 临时联接回本树，跑完拆掉。"""
import os
import subprocess
import sys
from pathlib import Path

IB2 = Path(__file__).resolve().parents[3]

CHILD = r"""
import sys, time
from pathlib import Path
root, cache, name = sys.argv[1:4]
sys.path[:0] = [root, root + "/download"]
t0 = time.perf_counter()
from scripts.engine import market as mk
from scripts.engine.backtest import backtest
from scripts.plugin import registry
from scripts import spec
import scripts.__main__ as cli
mk.CACHE = Path(cache)
t1 = time.perf_counter()
st = registry.get(name)
m = cli.load_market([st])
t2 = time.perf_counter()
backtest(st, m, spec.CAPITAL, "FULL")
t3 = time.perf_counter()
print(f"{'base' if 'bitcheck' in root else 'new '} import {t1 - t0:.2f}s load_market {t2 - t1:.2f}s backtest {t3 - t2:.2f}s total {t3 - t1:.2f}s", flush=True)
"""


def main():
    broot, name = Path(sys.argv[1]).resolve(), sys.argv[2]
    n = int(sys.argv[3]) if len(sys.argv) > 3 else 3
    sys.path[:0] = [str(IB2), str(IB2 / "download")]
    from scripts import bitcheck as B
    link = broot / "data"
    B._link(Path(os.path.realpath(IB2 / "data")), link)
    cache = str(IB2 / "scripts" / "_cache")
    try:
        for _ in range(n):
            for root in (broot, IB2):
                subprocess.run([sys.executable, "-B", "-c", CHILD, str(root), cache, name], check=True)
    finally:
        os.rmdir(link)


if __name__ == "__main__":
    main()
