"""IWMW 开仓执行入口。在 IB2/ 目录运行：

    python -m live.run                                  # dry：连 paper 网关取行情、出目标单、只留档不下单
    IB_ACCOUNT=DU… python -m live.run --mode paper      # paper 账户下单
    IB_ACCOUNT=U… IB_LIVE=1 python -m live.run --mode live
    IB_ACCOUNT=DU… python -m live.run --mode paper --stream iwm_fri2_d25_w2 --qty 1    # paper 试单：20 秒后按这条流开 1 组

当天没有该开的流就立即退出；有的话到开仓时刻下单，全部成交或挂单期满撤单后自动停。
流水在 live/runs/<美东日期>.jsonl。"""
from __future__ import annotations

import argparse
import sys
from datetime import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))         # IB2：scripts / strategy / live
# Windows 重定向到文件时 Python 默认按 GBK 写，而 Nautilus 的 Rust 日志写 UTF-8：统一成 UTF-8，免得一个日志里混两种编码
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

from scripts import spec  # noqa: E402

from live import journal  # noqa: E402
from live.config import build_node  # noqa: E402
from live.signal.iwmw import DEFAULT_VARIANT  # noqa: E402
from live.strategies.iwmw_entry import IWMWEntry  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", default="dry", choices=("dry", "paper", "live"))
    ap.add_argument("--variant", default=DEFAULT_VARIANT)
    ap.add_argument("--equity", type=float, default=spec.CAPITAL, help="定仓用的权益（默认口径 L 的 $25k）")
    ap.add_argument("--stream", help="只走这条流、不看星期几（paper 试单）；不给 --at 就 20 秒后开仓")
    ap.add_argument("--at", type=time.fromisoformat, help="今天的开仓时刻改成这个美东时刻（HH:MM:SS）")
    ap.add_argument("--qty", type=int, help="张数上限（不给 = 按策略定仓）")
    ap.add_argument("--allow-repeat", action="store_true", help="paper：不查当天是否已下过该流")
    ap.add_argument("--no-reconcile", action="store_true", help="应急：启动不与 IB 对账（账本按空算，见 config.build_node）")
    ap.add_argument("--client-base", type=int, default=300, help="IB client_id 基数（同时开几个进程时错开）")
    a = ap.parse_args(argv)
    if a.allow_repeat and a.mode != "paper":
        raise SystemExit("--allow-repeat 只用于 paper")
    if a.no_reconcile:
        journal.record("warn", why="startup reconciliation disabled: book treated as empty")
    node = build_node(a.mode, reconcile=not a.no_reconcile, client_base=a.client_base)
    node.add_strategy(IWMWEntry(a.mode, a.equity, a.variant, a.stream, a.at, a.qty, a.allow_repeat,
                                on_done=node.handle().stop))
    node.run()


if __name__ == "__main__":
    main()
