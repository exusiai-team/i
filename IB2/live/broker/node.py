"""Nautilus 节点与 IB 连接（README 三：dry / paper / live）。账号不进仓库：IB_ACCOUNT 写在 live/.env（paper 的 DU…）。

IB 适配层的实测结论（nautilus_trader 2.0.0rc8、2026-10-30 paper 网关）：
  - 符号用 RAW（ID 形如 `IWM   261103P00265000=OPT.AMEX`）。SIMPLIFIED 下美股期权的 OSI ID 反查不出合约（IB 200），
    执行端拿价差的腿去查合约时就拒单；RAW 的 ID 带 localSymbol 与证券类型，能反查。
  - 期权按带行权价的合约字典点名请求（request_instruments 的 params["ib_contracts"]），38 个约 4 秒；
    build_options_chain 建整条链 60 秒内建不完，开仓用不上。
  - 启动对账要先加载当天全部组合单的价差合约（见 today_spreads）。"""
from __future__ import annotations

import asyncio
import os
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from nautilus_trader.adapters import interactive_brokers as ib
from nautilus_trader.common import Environment, FileWriterConfig, LoggerConfig, LogLevel
from nautilus_trader.live import LiveNode
from nautilus_trader.model import ClientId, InstrumentId, TraderId, new_generic_spread_id

from live.journal import ET, RUNS

HOST = "127.0.0.1"
PORTS = {"dry": 4002, "paper": 4002, "live": 4001}     # dry 默认连 paper 网关、照常对账，只是不下单
# dry 可改连真账户网关：真账户网关（或手机等别的会话）登录着时，paper 共享的行情会被停（IB 10197 competing live session），
# 这时手动下单看价要连真账户网关
GATEWAYS = {"paper": 4002, "live": 4001}
LIVE_PORTS = {4001}                                     # 连这些端口用真账户 IB_LIVE_ACCOUNT，其余用 paper 的 IB_ACCOUNT
IB_CLIENT = ClientId.from_str("IB")
ENV = Path(__file__).resolve().parents[1] / ".env"          # IB_ACCOUNT / IB_LIVE_ACCOUNT / IB_LIVE（不入库，模板 .env.example）；终端里已设的变量优先
load_dotenv(ENV)
# 网关报 Windows 时区名（中文环境“台北标准时间”、英文环境“Taiwan Standard Time”），ibapi 不认；按网关所在机器的时区登记，
# 多条用分号隔开（逗号不认，2026-10-30 实测）
os.environ.setdefault("IBAPI_TIMEZONE_ALIASES", "台北标准时间=Asia/Taipei;Taiwan Standard Time=Asia/Taipei")


def check_mode(mode: str, port: int) -> str:
    """检查模式与账号，返回该端口对应的账号。"""
    if mode not in PORTS:
        raise SystemExit(f"--mode 只能是 {list(PORTS)}")
    if mode == "live" and os.environ.get("IB_LIVE") != "1":
        raise SystemExit(f"live 需要 --mode live 且 IB_LIVE=1（写在 {ENV}）")
    var = "IB_LIVE_ACCOUNT" if port in LIVE_PORTS else "IB_ACCOUNT"
    if not os.environ.get(var):
        raise SystemExit(f"连端口 {port} 需要 {var}（写在 {ENV}，照 .env.example；dry 也要：对账取持仓）")
    return os.environ[var]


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


def log_path() -> Path:
    """Nautilus 的日志文件：终端上看到的是 naulog.Tail 压过的事件行，原文在这里。"""
    return RUNS / f"nautilus-{datetime.now(ET).date()}.log"


def build_node(mode: str, name: str = "IWMW-LIVE", client_base: int = 300, gateway: str | None = None) -> LiveNode:
    """client_base：同一网关上每个进程的 IB client_id 要不同（行情 + 1、执行 + 2、启动前列组合单 + 3 / + 4）。
    gateway：只给 dry 用（GATEWAYS）。Nautilus 不写终端，INFO 起全量写 log_path()；终端由 naulog.Tail 挑级别改写后再打。"""
    if gateway and mode != "dry":
        raise SystemExit("--gateway 只用于 dry（paper / live 模式的网关由模式决定）")
    port = GATEWAYS[gateway] if gateway else PORTS.get(mode, 0)
    account = check_mode(mode, port)
    pc = provider_config(today_spreads(port, client_base + 3))
    RUNS.mkdir(exist_ok=True)
    return (LiveNode.builder(name, TraderId.from_str(f"{name}-001"), Environment.LIVE)
            .with_logging(LoggerConfig(stdout_level=LogLevel.OFF, fileout_level=LogLevel.INFO, is_colored=False,
                                       file_config=FileWriterConfig(str(RUNS), log_path().stem), fileout_sync_on_flush=True))
            .with_reconciliation(True)
            .with_timeout_connection(20)
            .add_data_client(None, ib.InteractiveBrokersDataClientFactory(), ib.InteractiveBrokersDataClientConfig(
                host=HOST, port=port, client_id=client_base + 1, market_data_type=ib.MarketDataType.REALTIME,
                instrument_provider=pc))
            .add_exec_client(None, ib.InteractiveBrokersExecutionClientFactory(), ib.InteractiveBrokersExecutionClientConfig(
                host=HOST, port=port, client_id=client_base + 2, account_id=account, instrument_provider=pc))
            .build())
