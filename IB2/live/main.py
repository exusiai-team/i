"""唯一入口：--strategy 选插件（live/strategies/），执行端（live/broker/）照插件出的 Job / Order 跑。账号写在 live/.env。
下不下单只看 --mode：默认 dry（只打印、不下单）；paper 在模拟账户下单；live 真实下单（.env 里还要 IB_LIVE=1）。
在 IB2/ 目录运行：

    uv run python -m live.main --doctor                          # 开跑前自检：账号、网关端口、时区别名、残留挂单
    uv run python -m live.main                                   # IWMW dry：到开仓时刻出目标单，挂单期内打印理想挂单价
    uv run python -m live.main --gateway live                    # dry 连真账户网关（4001）看价，仍不下单
    uv run python -m live.main --strategy drill                  # 周末演练（只许 dry）：跑完判 PASS / FAIL，任一 FAIL 退出码 1
    uv run python -m live.main --strategy pair                   # 看价（只许 dry）：IB 的 BTC / ETH，周末也能用
    uv run python -m live.main --strategy pair --secs 1200       # 任何插件都能用 --secs 指定挂单期（dry 的显示时长）
    uv run python -m live.main --mode paper --stream iwm_fri2_d25_w2 --qty 1    # paper 试单：20 秒后按这条流开 1 组

插件自己的参数见 uv run python -m live.main --strategy <名字> --help。流水在 live/runs/<美东日期>.jsonl。"""
from __future__ import annotations

import argparse
import importlib
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))         # IB2：scripts / strategy / live
# Windows 重定向到文件时 Python 默认按 GBK 写，而 Nautilus 的 Rust 日志写 UTF-8：统一成 UTF-8，免得一个日志里混两种编码
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

STRATEGIES = {"iwmw": "live.strategies.iwmw:IWMW", "pair": "live.strategies.pair:Pair", "drill": "live.strategies.drill:Drill"}


def load(name: str):
    mod, cls = STRATEGIES[name].split(":")
    return getattr(importlib.import_module(mod), cls)


def launch(plugin, mode: str = "dry", gateway: str | None = None, every: float = 1.0, allow_repeat: bool = False,
           client_base: int = 300, secs: float | None = None) -> int:
    """装配并跑一个插件：唯一建节点、挂执行端的地方。返回 plugin.finish() 给的退出码。"""
    from live.broker.executor import Executor
    from live.broker.naulog import Tail
    from live.broker.node import build_node, log_path

    if mode not in plugin.modes:
        raise SystemExit(f"--strategy {plugin.name} 只许 --mode {'/'.join(plugin.modes)}")
    if allow_repeat and mode != "paper":
        raise SystemExit("--allow-repeat 只用于 paper")
    # dry 终端只看 Nautilus 的 error（10197 没行情、断线都在这级）：2100 / 重复订阅 / Residual Position 这类 warn 只会淹掉事件行
    tail = Tail(log_path(), show=("error",) if mode == "dry" else ("error", "warn"))
    tail.start()
    try:
        node = build_node(mode, name=f"{plugin.name.upper()}-LIVE", client_base=client_base, gateway=gateway)
        node.add_strategy(Executor(plugin, mode, timedelta(seconds=every), allow_repeat, on_done=node.handle().stop,
                                   secs=None if secs is None else timedelta(seconds=secs)))
        node.run()
    finally:
        tail.close()
    return plugin.finish()


class Parser(argparse.ArgumentParser):
    """参数错了只打一行（不打整段 usage）：error: … ，全部参数用 --help 看。"""

    def error(self, message):
        self.exit(2, f"error: {message}（全部参数：uv run python -m live.main --strategy <名字> --help）\n")


USAGE = "uv run python -m live.main [--strategy NAME] [--mode dry|paper|live] [--secs N] …"


def parse(argv=None):
    """解析参数，返回 (插件类, 参数)。不连网关；tests/test_docs.py 用它核对文档里的每条命令。"""
    pre = Parser(add_help=False)
    pre.add_argument("--strategy", default="iwmw", choices=tuple(STRATEGIES))
    plugin_cls = load(pre.parse_known_args(argv)[0].strategy)

    from live.broker.node import GATEWAYS

    ap = Parser(parents=[pre], usage=USAGE, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", default="dry", choices=("dry", "paper", "live"))
    ap.add_argument("--gateway", choices=tuple(GATEWAYS), help="dry 连哪个网关（默认 paper 4002）；live = 真账户网关 4001，仍不下单")
    ap.add_argument("--every", type=float, default=1.0, help="dry 打印理想挂单价的间隔（秒）")
    ap.add_argument("--secs", type=float, help="每个 Job 的挂单期 = 真正出单起这么多秒（dry 就是显示时长；paper / live 到点撤单）；"
                                               "不给 = 插件自己的挂单期")
    ap.add_argument("--allow-repeat", action="store_true", help="paper：不查当天是否已下过同名 Job")
    ap.add_argument("--client-base", type=int, default=300, help="IB client_id 基数（同时开几个进程时错开）")
    ap.add_argument("--doctor", action="store_true", help="只自检（账号、网关端口、时区别名、残留挂单）后退出，不跑插件")
    plugin_cls.add_args(ap.add_argument_group(f"{plugin_cls.name} 策略参数"))
    return plugin_cls, ap.parse_args(argv)


def main(argv=None):
    plugin_cls, a = parse(argv)
    if a.doctor:
        from live.broker import doctor
        sys.exit(doctor.run(a.client_base))
    sys.exit(launch(plugin_cls.from_args(a), a.mode, a.gateway, a.every, a.allow_repeat, a.client_base, a.secs))


if __name__ == "__main__":
    main()
