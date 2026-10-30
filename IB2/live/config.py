"""实盘配置与 Nautilus 节点（README 三：dry / paper / live）。账号不进仓库：IB_ACCOUNT 环境变量（paper 的 DU…）。

IB 适配层的两个实测结论（nautilus_trader 2.0.0rc8、2026-10-30 paper 网关）：
  - 符号用 RAW（ID 形如 `IWM   261103P00265000=OPT.AMEX`）。SIMPLIFIED 下美股期权的 OSI ID 反查不出合约（IB 200），
    执行端拿价差的腿去查合约时就拒单；RAW 的 ID 带 localSymbol 与证券类型，能反查。
  - 期权按带行权价的合约字典点名请求（request_instruments 的 params["ib_contracts"]），38 个约 4 秒；
    build_options_chain 建整条链 60 秒内建不完，开仓用不上。"""
from __future__ import annotations

import os
import sys

from nautilus_trader.adapters import interactive_brokers as ib
from nautilus_trader.common import Environment, LoggerConfig
from nautilus_trader.live import LiveNode
from nautilus_trader.model import ClientId, TraderId

HOST = "127.0.0.1"
PORTS = {"dry": 4002, "paper": 4002, "live": 4001}     # dry 只连行情（paper 网关），不建执行端
IB_CLIENT = ClientId.from_str("IB")
# IB Gateway 报中文时区名，ibapi 不认；按网关所在机器的时区登记（只影响 IB 时间戳的解析）
os.environ.setdefault("IBAPI_TIMEZONE_ALIASES", "台北标准时间=Asia/Taipei")


def check_mode(mode: str) -> None:
    if mode not in PORTS:
        raise SystemExit(f"--mode 只能是 {list(PORTS)}")
    if mode == "live" and os.environ.get("IB_LIVE") != "1":
        raise SystemExit("live 需要 --mode live 且环境变量 IB_LIVE=1")
    if mode != "dry" and not os.environ.get("IB_ACCOUNT"):
        raise SystemExit("paper / live 需要环境变量 IB_ACCOUNT")


def provider_config() -> ib.InteractiveBrokersInstrumentProviderConfig:
    return ib.InteractiveBrokersInstrumentProviderConfig(symbology_method=ib.SymbologyMethod.RAW)


def build_node(mode: str, name: str = "IWMW-LIVE", reconcile: bool = True, client_base: int = 300) -> LiveNode:
    """reconcile=False 只作应急：启动不和 IB 对账，缓存里没有已有持仓（尾部预算与在场亏损按空账本算）。
    rc8 遇到当天已完成订单里有 GTD 组合单（goodTillDate 带 `US/Eastern`）时对账必失败，IB 只列当天的已完成订单。
    client_base：同一网关上每个进程的 IB client_id 要不同（行情 = base + 1、执行 = base + 2）。"""
    check_mode(mode)
    port, pc = PORTS[mode], provider_config()
    b = (LiveNode.builder(name, TraderId.from_str(f"{name}-001"), Environment.LIVE)
         .with_logging(LoggerConfig(is_colored=sys.stdout.isatty()))          # 写进文件时不要 ANSI 颜色码
         .with_reconciliation(mode != "dry" and reconcile)
         .with_timeout_connection(20)
         .add_data_client(None, ib.InteractiveBrokersDataClientFactory(), ib.InteractiveBrokersDataClientConfig(
             host=HOST, port=port, client_id=client_base + 1, market_data_type=ib.MarketDataType.REALTIME,
             instrument_provider=pc)))
    if mode != "dry":
        b = b.add_exec_client(None, ib.InteractiveBrokersExecutionClientFactory(), ib.InteractiveBrokersExecutionClientConfig(
            host=HOST, port=port, client_id=client_base + 2, account_id=os.environ["IB_ACCOUNT"], instrument_provider=pc))
    return b.build()
