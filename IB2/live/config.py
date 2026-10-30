"""实盘配置与 Nautilus 节点（README 三：dry / paper / live）。账号不进仓库：IB_ACCOUNT 环境变量（paper 的 DU…）。

IB 适配层的实测结论（nautilus_trader 2.0.0rc8、2026-10-30 paper 网关）：
  - 符号用 RAW（ID 形如 `IWM   261103P00265000=OPT.AMEX`）。SIMPLIFIED 下美股期权的 OSI ID 反查不出合约（IB 200），
    执行端拿价差的腿去查合约时就拒单；RAW 的 ID 带 localSymbol 与证券类型，能反查。
  - 期权按带行权价的合约字典点名请求（request_instruments 的 params["ib_contracts"]），38 个约 4 秒；
    build_options_chain 建整条链 60 秒内建不完，开仓用不上。
  - 启动对账要先加载当天全部组合单的价差合约（见 today_spreads）。"""
from __future__ import annotations

import asyncio
import os
import sys

from nautilus_trader.adapters import interactive_brokers as ib
from nautilus_trader.common import Environment, LoggerConfig
from nautilus_trader.live import LiveNode
from nautilus_trader.model import ClientId, InstrumentId, TraderId, new_generic_spread_id

HOST = "127.0.0.1"
PORTS = {"dry": 4002, "paper": 4002, "live": 4001}     # dry 连 paper 网关、照常对账，只是不下单
IB_CLIENT = ClientId.from_str("IB")
# 中文环境的网关报中文时区名，ibapi 不认；按网关所在机器的时区登记。网关换成英文环境后这行可删
os.environ.setdefault("IBAPI_TIMEZONE_ALIASES", "台北标准时间=Asia/Taipei")


def check_mode(mode: str) -> None:
    if mode not in PORTS:
        raise SystemExit(f"--mode 只能是 {list(PORTS)}")
    if mode == "live" and os.environ.get("IB_LIVE") != "1":
        raise SystemExit("live 需要 --mode live 且环境变量 IB_LIVE=1")
    if not os.environ.get("IB_ACCOUNT"):
        raise SystemExit("需要环境变量 IB_ACCOUNT（dry 也要：对账取持仓）")


def provider_config(load_ids=()) -> ib.InteractiveBrokersInstrumentProviderConfig:
    return ib.InteractiveBrokersInstrumentProviderConfig(symbology_method=ib.SymbologyMethod.RAW, load_ids=set(load_ids))


def today_spreads(port: int, client_id: int) -> set[InstrumentId]:
    """当天全部组合单（已完成 + 在挂）的价差合约 ID。rc8 的执行端连接时只为其中一种价差加载合约（不同腿的组合单 BAG conId 都是 0），
    其余组合单在启动对账时找不到合约，整个对账失败、节点起不来；把它们放进 load_ids 预先加载就能过（2026-10-30 实测）。
    Nautilus 在节点起来前没有列订单的接口，列单用 ib_async（只读）；腿的 InstrumentId 由 Nautilus 自己的 provider 按 conId 解析。"""
    from ib_async import IB

    conn = IB()
    conn.connect(HOST, port, clientId=client_id, readonly=True, timeout=10)
    try:
        conn.reqAllOpenOrders()
        trades = conn.reqCompletedOrders(apiOnly=False) + conn.openTrades()
    finally:
        conn.disconnect()
    combos = {tuple((x.conId, x.ratio if x.action == "BUY" else -x.ratio) for x in t.contract.comboLegs)
              for t in trades if t.contract.secType == "BAG"}
    if not combos:
        return set()

    async def resolve() -> dict:
        pc = provider_config()
        client = ib.HistoricalInteractiveBrokersClient(ib.InteractiveBrokersInstrumentProvider(pc),
                                                      ib.InteractiveBrokersDataClientConfig(
                                                          host=HOST, port=port, client_id=client_id + 1, instrument_provider=pc))
        legs = await client.request_instruments(contracts=[{"conId": c, "exchange": "SMART"}
                                                           for c in {c for legs in combos for c, _ in legs}])
        return {i.info["contract"]["conId"]: i.id for i in legs}

    ids = asyncio.run(resolve())
    return {new_generic_spread_id([(ids[c], r) for c, r in legs]) for legs in combos}


def build_node(mode: str, name: str = "IWMW-LIVE", client_base: int = 300) -> LiveNode:
    """client_base：同一网关上每个进程的 IB client_id 要不同（行情 + 1、执行 + 2、启动前列组合单 + 3 / + 4）。"""
    check_mode(mode)
    port = PORTS[mode]
    pc = provider_config(today_spreads(port, client_base + 3))
    return (LiveNode.builder(name, TraderId.from_str(f"{name}-001"), Environment.LIVE)
            .with_logging(LoggerConfig(is_colored=sys.stdout.isatty()))          # 写进文件时不要 ANSI 颜色码
            .with_reconciliation(True)
            .with_timeout_connection(20)
            .add_data_client(None, ib.InteractiveBrokersDataClientFactory(), ib.InteractiveBrokersDataClientConfig(
                host=HOST, port=port, client_id=client_base + 1, market_data_type=ib.MarketDataType.REALTIME,
                instrument_provider=pc))
            .add_exec_client(None, ib.InteractiveBrokersExecutionClientFactory(), ib.InteractiveBrokersExecutionClientConfig(
                host=HOST, port=port, client_id=client_base + 2, account_id=os.environ["IB_ACCOUNT"], instrument_provider=pc))
            .build())
