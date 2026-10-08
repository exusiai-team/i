"""在只有 release 数据（data.zip 解出的 IB2/data/）的新环境里重建 U 要用、但不在仓库里的 opt/out/trades/ 缓存：
对 B2 档每条流调用 final.gen_trades（lib.CAL 是 B2 各流成交日的并集，gate_lib / unified 都要用），slip 0.5 与 1.0 各一遍。
用法：python -B u2_rebuild_caches.py
"""
from __future__ import annotations

import time

import common  # noqa: F401  （把 opt/ 加进 sys.path）


def rebuild_trades():
    import final
    import strategy
    tier = strategy.TIERS["B2"]
    for slip in (0.5, 1.0):
        for name in tier:
            spec = strategy.backtest_spec(strategy.STREAMS[name])
            t = time.time()
            n = len(final.gen_trades(spec["cfg"], slip))
            print(name, slip, n, f"{time.time() - t:.0f}s", flush=True)


if __name__ == "__main__":
    rebuild_trades()
