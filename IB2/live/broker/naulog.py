"""Nautilus / IB 日志改写成事件行。Nautilus 不再写终端（stdout_level = OFF），INFO 起全量写 runs/nautilus-<美东日期>.log；
这里起一个线程跟读这个文件，只挑 show 里的级别（dry 只看 error，paper / live 加 warn），每条压成一行 `时刻  -  error  10197 一句话（BTC.USD ETH.USD）`：
  - 认得的 IB 代码换成一句话（HINTS），不认得的写 IB 的原话；
  - 同一批里同一代码的多个合约合并成一行；REPEAT 秒内重复的同一条不再打；
  - 没有 IB 代码的写 组件末段: 原话，超长截断。
原文全在日志文件里，查问题去那里看。"""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path

from live import console

POLL = 0.3                                  # 秒
REPEAT = 60.0                               # 秒：同一条多久内不重复打
WIDTH = 200
LINE = re.compile(r"^(\S+) \[(\w+)\] (\S+?): (.*)$")
CODE = re.compile(r'code: (\d+), message: "([^"]*)"|\[(\d+)\] (.*)')
SYMBOL = re.compile(r"for (.+?)=")         # BTC.USD=CRYPTO.PAXOS → BTC.USD；IWM   261103P00265000=OPT.AMEX → IWM 261103P00265000
KIND = {"ERROR": "error", "WARN": "warn", "WARNING": "warn", "INFO": "info", "DEBUG": "debug"}
HINTS = {
    10197: "真账户在别处登录，paper 没行情：退出别处的会话，或 --gateway live",
    326: "client_id 被占用（另一个进程在用）：换 --client-base",
    502: "连不上网关：IB Gateway 开着吗、端口对吗",
    504: "没连上网关",
    1100: "网关与 IB 服务器断线",
    1101: "网关与 IB 重新连上（行情要重订）",
    1102: "网关与 IB 重新连上",
    2100: "另一个客户端接管了账户推送（无害）",
    2103: "行情农场断开",
    2104: "行情农场已连接",
    2105: "历史数据农场断开",
    2106: "历史数据农场已连接",
    2119: "行情农场连接中",
    2158: "证券定义服务器已连接",
    200: "查不到这个合约",
    354: "没有订阅这项行情",
}


def parse(line: str) -> tuple[str, str, str, str] | None:
    """一行 Nautilus 日志 → (kind, 去重键, 说明, 合约)；不是日志行（续行等）给 None。"""
    m = LINE.match(line.rstrip())
    if not m:
        return None
    level, comp, msg = m.group(2), m.group(3), m.group(4)
    kind = KIND.get(level, level.lower())
    sym = " ".join(s.group(1).split()) if (s := SYMBOL.search(msg)) else ""
    c = CODE.search(msg)
    if c:
        code, raw = int(c.group(1) or c.group(3)), (c.group(2) or c.group(4)).strip()
        if code in HINTS and not sym and ":" in raw:
            sym = raw.rsplit(":", 1)[1].strip()                 # 2104 市场数据场连接正常:usopt → 合并进括号的 usopt
        return kind, f"{kind}:{code}", f"{code} {HINTS.get(code) or raw}", sym
    text = f"{comp.split('::')[-1].split('.')[-1]}: {msg}"
    text = text if len(text) <= WIDTH else text[:WIDTH - 3] + "..."
    return kind, f"{kind}:{text}", text, sym


def compact(lines: list[str]) -> list[tuple[str, str, str]]:
    """一批日志行 → [(kind, 去重键, 事件详情)]：同键合并，合约列在括号里。"""
    groups: dict[str, list] = {}
    for x in lines:
        p = parse(x)
        if p is None:
            continue
        kind, key, text, sym = p
        g = groups.setdefault(key, [kind, text, []])
        if sym and sym not in g[2]:
            g[2].append(sym)
    return [(k, key, text + (f"（{' '.join(syms)}）" if syms else "")) for key, (k, text, syms) in groups.items()]


class Tail(threading.Thread):
    """跟读 Nautilus 日志文件（从启动时的文件末尾开始），每 POLL 秒把新行压成事件行打出来。"""

    def __init__(self, path: Path, show=("error", "warn")):
        super().__init__(daemon=True)
        self.path, self.show, self.done, self.seen = path, set(show), threading.Event(), {}
        self.pos = path.stat().st_size if path.exists() else 0
        self.rest = ""

    def _drain(self):
        if not self.path.exists():
            return
        with open(self.path, encoding="utf-8", errors="replace") as f:
            f.seek(self.pos)
            chunk = f.read()
            self.pos = f.tell()
        lines = (self.rest + chunk).split("\n")
        self.rest = lines.pop()                             # 最后一段可能还没写完
        now = time.monotonic()
        for kind, key, detail in compact(lines):
            if kind in self.show and now - self.seen.get(key, -REPEAT) >= REPEAT:
                self.seen[key] = now
                console.event("", kind, detail)

    def run(self):
        while not self.done.wait(POLL):
            self._drain()

    def close(self):
        self.done.set()
        self.join(timeout=2)
        self._drain()
