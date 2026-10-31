"""终端输出（rich）：事件行、挂单期底部面板、结果表。与策略、Nautilus 都无关。

  事件行  HH:MM:SS  job  kind  detail    时刻、Job、kind 三列定宽，detail 是最后一列自由文本；Job 列宽随见过的名字只增不减
  面板    挂单期内固定在屏幕底部原地刷新（rich.Live，transient：全部期满即消失，不留在滚动记录里）；
          输出不是终端（重定向到日志）时不刷新，改由执行端逐单写 tick 行（board.tick_line），与事件行同一套列。
不加颜色、不高亮，表格无边框、纯空格分列；只有超过 board.STALE 秒没更新的腿在终端里显示成暗色。"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from rich.console import Console
from rich.live import Live
from rich.table import Table

ET = ZoneInfo("America/New_York")
KIND_W = 7                                  # reprice / expire / submit 都放得下

console = Console(highlight=False, markup=False, emoji=False, soft_wrap=True)
if not console.is_terminal:
    console.width = 200                     # 日志里表格不按 80 列折行

_job_w = 9


def job_width(names=()) -> int:
    """Job 列宽：只增不减（执行端排完 Job 后先报一次全部名字，免得前几行窄）。"""
    global _job_w
    _job_w = max([_job_w, *map(len, names)])
    return _job_w


def line(now: datetime, job: str, kind: str, detail: str = "") -> str:
    w = job_width([job])
    return f"{now:%H:%M:%S}  {job or '-':<{w}}  {kind:<{KIND_W}}  {detail}".rstrip()


def event(job: str, kind: str, detail: str = "", now: datetime | None = None):
    console.print(line(now or datetime.now(ET), job, kind, detail))


def table(headers: list[str], rows: list[list[str]], right=()) -> Table:
    """无边框、纯空格分列的表；right 里的列右对齐。"""
    t = Table(box=None, pad_edge=False, show_edge=False, header_style="")
    for h in headers:
        t.add_column(h, justify="right" if h in right else "left", no_wrap=True)
    for r in rows:
        t.add_row(*r)
    return t


class Board:
    """挂单期面板：终端里是底部原地刷新的 Live，事件行照常在它上方滚动。"""

    def __init__(self):
        self.live: Live | None = None

    def show(self, renderable):
        if self.live is None:
            self.live = Live(console=console, auto_refresh=False, transient=True)
            self.live.start()
        self.live.update(renderable, refresh=True)

    def close(self):
        if self.live is not None:
            self.live.stop()
            self.live = None
