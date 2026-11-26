"""开跑前自检（--doctor）：账号、网关端口、时区别名、残留挂单，一项一行。不建节点、不下单，只读连网关。
会话里反复踩过的坑（10197、326、时区名、残留单）都在这里先报出来，对照表见 live/README.md 三。"""
from __future__ import annotations

import os
import socket
import time

from live.broker.node import ENV, GATEWAYS, HOST


def tz_aliases(env: str | None = None) -> dict[str, str]:
    """IBAPI_TIMEZONE_ALIASES 解析成 {Windows 名: IANA 名}；多条用分号隔开（node.py）。"""
    raw = os.environ.get("IBAPI_TIMEZONE_ALIASES", "") if env is None else env
    return dict(x.split("=", 1) for x in raw.split(";") if "=" in x)


def local_tz() -> str:
    """本机 Windows 时区名（网关和本进程在同一台机器上，网关报的就是它）。"""
    return time.tzname[0]


def port_open(port: int, timeout: float = 1.0) -> bool:
    with socket.socket() as s:
        s.settimeout(timeout)
        return s.connect_ex((HOST, port)) == 0


def open_orders(port: int, client_id: int) -> list[str]:
    """网关上全部在挂的单（含别的 client_id 留下的）。"""
    from ib_async import IB

    conn = IB()
    conn.connect(HOST, port, clientId=client_id, readonly=True, timeout=10)
    try:
        conn.reqAllOpenOrders()
        return [f"{t.order.action} {t.order.totalQuantity:g} {t.contract.localSymbol or t.contract.secType} "
                f"@{t.order.lmtPrice:g} client={t.order.clientId}" for t in conn.openTrades()]
    finally:
        conn.disconnect()


def run(client_base: int = 300) -> int:
    """逐项打 ok / FAIL / warn；有 FAIL 返回 1。"""
    bad = 0

    def say(state: str, item: str, detail: str = ""):
        nonlocal bad
        bad += state == "FAIL"
        print(f"{state:<4}  {item:<15}  {detail}".rstrip())

    for var in ("IB_ACCOUNT", "IB_LIVE_ACCOUNT"):
        v = os.environ.get(var)
        say("ok" if v else "warn", var, v or f"没填（{ENV}）：连 {'4002' if var == 'IB_ACCOUNT' else '4001'} 时启动会报错")
    tz, al = local_tz(), tz_aliases()
    say("ok" if tz in al else "FAIL", "timezone", f"{tz} → {al[tz]}" if tz in al else
        f"{tz} 不在 IBAPI_TIMEZONE_ALIASES，ibapi 会报 unrecognized timezone；加进 broker/node.py（分号隔开）")
    up = []
    for name, port in GATEWAYS.items():
        if port_open(port):
            up.append(port)
            say("ok", f"gw {name}", f"{HOST}:{port} 可连")
        else:
            say("warn", f"gw {name}", f"{HOST}:{port} 连不上（网关没开或 API 端口没启用）")
    if not up:
        say("FAIL", "gateway", "两个网关都连不上：只能跑 uv run python -m pytest live/tests -q")
    for port in up:
        try:
            orders = open_orders(port, client_base + 5)
        except Exception as e:                  # 326 = client_id 已被占用：别的进程还连着，换 --client-base
            say("FAIL", f"orders {port}", f"{type(e).__name__}: {e}（326 = client_id 被占，换 --client-base）")
            continue
        say("warn" if orders else "ok", f"orders {port}",
            "; ".join(orders) if orders else "没有在挂的单")
    return 1 if bad else 0
