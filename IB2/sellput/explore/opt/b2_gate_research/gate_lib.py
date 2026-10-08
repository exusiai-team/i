"""离线回放环境：U 的日历（lib.CAL）、交易缓存读取与 FOMC 补日都从这里来（opt/r1_robust/lib.py 导入）。

原是 B2 持仓重叠门控研究（已否决，.agents/notes/rejected/feature/2026-09-28-b2-capital-granularity-and-tail-budget.md）
的离线回放 API；门控回放与诊断在 2026-10-08 的代码清理里移除，只留现行回测要用的部分。

离线防护
--------
1. 进程内禁用 socket.connect / connect_ex / create_connection；
2. data.yf_daily 在导入 signals/books/final 之前被替换成只读已有 parquet 的实现（不判断 mtime）；
3. final.gen_trades 替换成严格缓存读取，缓存缺失立即抛 FileNotFoundError（fail closed，不重建；新环境先跑
   ab_xasset/u2_rebuild_caches.py）；
4. 进程内 strategy._FOMC 补上 2023-06-14（events.parquet 漏了这一天），磁盘文件不改。
日历：B2 各流的成交日期并集（同一入场过滤、未补 2023-06-14），裁到 2023-06-01 → 2026-09-23。
"""
from __future__ import annotations

import json
import pickle
import socket
import sys
from dataclasses import replace
from datetime import date
from functools import lru_cache
from pathlib import Path

import polars as pl

HERE = Path(__file__).resolve().parent
OPT = HERE.parent
ROOT = OPT.parents[3]
if str(OPT) not in sys.path:                     # 要用现行 opt 库（strategy/final/...）
    sys.path.insert(0, str(OPT))

CAL_START = date(2023, 6, 1)
CAL_END = date(2026, 9, 23)
FOMC_PATCH = date(2023, 6, 14)
TIER = "B2"
RISK_FRAC = 0.1
CAPITALS = (25_000, 100_000, 1_000_000)
SLIPS = (0.5, 1.0)


def _block_network() -> None:
    def blocked(*a, **k):
        raise RuntimeError("offline guard: network access is forbidden in this research")
    socket.socket.connect = blocked
    socket.socket.connect_ex = blocked
    socket.create_connection = blocked


class Offline:
    """离线环境。用法：

        off = Offline()                    # 建进程内离线环境（阻断联网、替换 yf_daily/gen_trades、补 FOMC）
        trades = off.load_streams(0.5)     # B2 全部流（当日已知信息过滤后的真实成交）
        cal = off.calendar()               # 固定 B2 日历
    """

    def __init__(self, root: Path = ROOT):
        self.root = Path(root)
        self.rel = lambda p: Path(p).resolve().relative_to(self.root.resolve()).as_posix()
        if not (self.root / "IB2" / "AGENTS.md").exists():
            raise RuntimeError(f"不是预期的 IB2 工作区：{self.root}")
        if str(OPT) not in sys.path:
            sys.path.insert(0, str(OPT))
        _block_network()

        import data
        self.data = data
        data.yf_daily = self.yf_daily                      # 必须先替换：signals/books 会用到

        import final
        self.final = final
        final.gen_trades = self.gen_trades_cached

        import strategy
        self.strategy = strategy
        self.streams = strategy.STREAMS
        self.tiers = strategy.TIERS
        strategy._FOMC = frozenset(strategy.fomc_days() | {FOMC_PATCH})   # 进程内补历史决议日

        from g17_verify import sharpe_full
        from g_lib import report
        self.sharpe_full = sharpe_full
        self.report = report
        self.tier = self.tiers[TIER]
        self._streams_cache: dict[float, dict] = {}

    # ------------------------------------------------------------ 只读输入
    @lru_cache(maxsize=None)
    def _read_daily(self, ticker: str, start: str) -> pl.DataFrame:
        return pl.read_parquet(self.data.YF / (ticker.replace("^", "_") + ".parquet"))

    def yf_daily(self, ticker: str, start: str = "1990-01-01") -> pl.DataFrame:
        """只读 data/yf 里已有的 parquet；文件缺失直接失败（不下载、不看 mtime）。"""
        path = self.data.YF / (ticker.replace("^", "_") + ".parquet")
        if not path.exists():
            raise FileNotFoundError(f"缺本地日线 {path}：离线研究不下载")
        return self._read_daily(ticker, start)

    @lru_cache(maxsize=None)
    def _cached_trades(self, cfg_json: str, slip: float) -> tuple:
        cfg = json.loads(cfg_json)
        p = self.final.OUT / "trades" / f"{cfg['sym']}_{self.final._key({**cfg, 'slip': slip})}.pkl"
        if not p.exists():
            raise FileNotFoundError(f"缺交易缓存 {p}：fail closed，不重建（gen_trades 被禁用）")
        return tuple(replace(x, info={}) for x in pickle.loads(p.read_bytes()))

    def gen_trades_cached(self, cfg: dict, slip: float = 0.5) -> list:
        return list(self._cached_trades(json.dumps(cfg, sort_keys=True, default=str), slip))

    # ------------------------------------------------------------ B2 各流与日历
    def load_streams(self, slip: float) -> dict:
        """按 strategy.backtest_spec + final.ENTRY + fomc_ok 过滤后的真实成交（不复制未来信息）。"""
        if slip in self._streams_cache:
            return self._streams_cache[slip]
        out = {}
        for name, w in self.tier.items():
            spec = self.strategy.backtest_spec(self.streams[name])
            gate = self.final.ENTRY[spec["entry"]]
            sig = self.final._sig()
            out[name] = [replace(x, info={"w": w / RISK_FRAC, "stream": name})
                         for x in self.gen_trades_cached(spec["cfg"], slip)
                         if x.t0 in sig and gate(sig[x.t0])
                         and self.strategy.fomc_ok(self.streams[name], x.t0, x.legs[0].exp)]
        self._streams_cache[slip] = out
        return out

    def flatten(self, streams: dict) -> list:
        return [x for v in streams.values() for x in v]

    def calendar(self, slip: float = 0.5) -> list[date]:
        """固定 B2 日历：B2 流的成交日期并集（同一入场过滤、**未补 2023-06-14**），
        裁到 [CAL_START, CAL_END]。与父代理验收参考（b2_acceptance/reference.py）逐日一致：
        2023-06-08/13/14 这 3 个只有「补日历后被删掉的交易」的日期也保留，值为 0 损益行。"""
        patched = self.strategy._FOMC
        try:
            self.strategy._FOMC = frozenset(patched - {FOMC_PATCH})
            self._streams_cache.pop(slip, None)
            cal = sorted({d for x in self.flatten(self.load_streams(slip)) for d in x.dates})
        finally:
            self.strategy._FOMC = patched
            self._streams_cache.pop(slip, None)
        return [d for d in cal if CAL_START <= d <= CAL_END]
