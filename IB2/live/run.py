"""IWMW 开仓执行入口。账号写在 live/.env（照 .env.example）。在 IB2/ 目录运行：

    uv run python -m live.run                   # dry：连 paper 网关出目标单，挂单期内实时打印理想挂单价，不下单（手动下单看价）
    uv run python -m live.run --gateway tws     # dry 连正在手动下单的真账户 TWS（7496）：按真持仓定张数，仍不下单
    uv run python -m live.run --mode paper      # paper 账户下单
    uv run python -m live.run --mode live       # 真实下单（.env 里要 IB_LIVE=1）
    uv run python -m live.run --mode paper --stream iwm_fri2_d25_w2 --qty 1    # paper 试单：20 秒后按这条流开 1 组

当天没有该开的流就立即退出；有的话到开仓时刻出目标单，dry 打印到挂单期满、paper / live 全部成交或挂单期满撤单后自动停。
流水在 live/runs/<美东日期>.jsonl。"""
from __future__ import annotations

import argparse
import sys
from datetime import time, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))         # IB2：scripts / strategy / live
# Windows 重定向到文件时 Python 默认按 GBK 写，而 Nautilus 的 Rust 日志写 UTF-8：统一成 UTF-8，免得一个日志里混两种编码
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

from nautilus_trader.common import LogLevel  # noqa: E402

from scripts import spec  # noqa: E402

from live.config import GATEWAYS, build_node  # noqa: E402
from live.signal.iwmw import DEFAULT_VARIANT  # noqa: E402
from live.strategies.iwmw_entry import IWMWEntry  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", default="dry", choices=("dry", "paper", "live"))
    ap.add_argument("--gateway", choices=tuple(GATEWAYS),
                    help="dry 连哪个会话（默认 paper）：live = 真账户 IB Gateway 4001，tws = 真账户 TWS 7496；仍不下单")
    ap.add_argument("--variant", default=DEFAULT_VARIANT)
    ap.add_argument("--equity", type=float, default=spec.CAPITAL, help="定仓用的权益（默认口径 L 的 $25k）")
    ap.add_argument("--stream", help="只走这条流、不看星期几（试单 / 试看）；不给 --at 就 20 秒后开仓")
    ap.add_argument("--at", type=time.fromisoformat, help="今天的开仓时刻改成这个美东时刻（HH:MM:SS）")
    ap.add_argument("--qty", type=int, help="张数上限（不给 = 按策略定仓）")
    ap.add_argument("--allow-repeat", action="store_true", help="paper：不查当天是否已下过该流")
    ap.add_argument("--every", type=float, default=1.0, help="dry 打印理想挂单价的间隔（秒）")
    ap.add_argument("--client-base", type=int, default=300, help="IB client_id 基数（同时开几个进程时错开）")
    a = ap.parse_args(argv)
    if a.allow_repeat and a.mode != "paper":
        raise SystemExit("--allow-repeat 只用于 paper")
    node = build_node(a.mode, client_base=a.client_base, gateway=a.gateway,
                      log_level=LogLevel.WARNING if a.mode == "dry" else LogLevel.INFO)
    node.add_strategy(IWMWEntry(a.mode, a.equity, a.variant, a.stream, a.at, a.qty, a.allow_repeat,
                                timedelta(seconds=a.every), on_done=node.handle().stop))
    node.run()


if __name__ == "__main__":
    main()
