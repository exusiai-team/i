"""Value 订阅期下载清单（issue #7）：标的 × 子命令 × 年批次，带优先级与估算，run.py 按它续传执行。
python -B IB2/sellput/explore/theta_value/manifest.py        写 manifest.parquet 并打印各任务汇总（不联网）

与已删的 IB2/TODO.md 三（git d2c6e57）的差别（依据 2026-10-08 首日实测，见 issue #4 #9）：
- 没有 option-greeks1：Value 无权限。
- EOD 从 2020-01 下到最近一个完整交易日（云端没有 2023-06 以后的旧文件，研究要连续样本）。
- RUTW 到期日当天的全天报价用 dte1 全天下载代替：SDK 把 max_dte=0 当成不过滤（`if max_dte:`），
  dte1 每天都含当天到期的合约，到期日之外多下了次日到期的合约。
- 其余条目与 TODO 一致（用户 2026-10-08：TODO 里要下的全部都要下），包括 SOXL put-eod、五个时点的 at-time。
- P5 是 TODO 之外、用户 2026-10-12 追加的 SOXX、SOXL，排在已完成的 P0–P4 之后，不改动旧批次的名字。
- P6–P9 是用户 2026-10-13 交给 agent 自选的补充（宽 dte 的 EOD、更多流动性高的标的、更多全天 1 分钟报价），
  只跑新批次：`run.py --priority P6 P7 P8 P9`。
- 盘中块按年分批：每批下完就同步到 HF，磁盘不够时可以释放本地文件。
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import polars as pl

HERE = Path(__file__).resolve().parent
IB2 = HERE.parents[2]
sys.path.insert(0, str(IB2 / 'download'))
import thetadl as T  # noqa: E402
from paths import THETA_EXTRA  # noqa: E402

FIRST = T.TIERS['value'][1]
MANIFEST = HERE / 'manifest.parquet'
FULL, TAIL = '0930-1600', '1500-1600'

TIMES = ['--times', '1530', '1545', '1550', '1555', '1600']

# (优先级, thetadl 子命令, 目标 SYM:DTE, 起点, 额外参数, 是否从近往远, 终点；None 为最近一个完整交易日)
TASKS = [
    ('P0', 'option-eod', ['IWM:50', 'SPY:50', 'QQQ:50', 'SPXW:60', 'RUTW:50', 'SOXL:45'], FIRST, [], False, None),
    ('P0', 'put-eod', ['SOXL:45'], FIRST, [], False, None),
    ('P0', 'option-oi', ['IWM:50', 'SPY:50', 'RUTW:50', 'SPXW:50', 'QQQ:50'], FIRST, [], False, None),
    ('P1', 'option-quote', ['IWM:10'], date(2021, 6, 1), ['--window', FULL], True, None),
    ('P1', 'option-quote', ['SPY:10'], FIRST, ['--window', FULL], True, None),
    ('P2', 'option-quote', ['RUTW:10'], date(2021, 1, 1), ['--window', TAIL], True, None),
    ('P2', 'option-quote', ['RUTW:1'], date(2021, 1, 1), ['--window', FULL], True, date(2024, 6, 30)),
    ('P2', 'option-quote', ['SOXL:30'], FIRST, ['--window', FULL], True, None),
    ('P3', 'option-quote', ['SPXW:10'], FIRST, ['--window', TAIL], True, None),
    ('P3', 'option-quote', ['QQQ:10'], FIRST, ['--window', TAIL], True, None),
    ('P3', 'option-eod', ['VIX:120'], FIRST, [], False, None),
    # at-time 每个请求约 6 秒，5 个时点共约 4 万次请求、两个槽约 40 小时，排在最后。2026-10-09 实测 SPY 2026-01-02/05/06 的
    # 15:30：at-time 与 1 分钟报价 15:30 那行在 dte10 内的 7,244 个合约上 bid/ask/size/exchange/condition 逐值相同；
    # at-time 多出的是服务端不按 max_dte 过滤的远月合约，和每个合约最后一次报价变化的时间戳。
    ('P4', 'option-at-time', ['SPY:10', 'SPXW:10'], FIRST, TIMES, True, None),
    ('P4', 'option-at-time', ['IWM:10', 'RUTW:10', 'QQQ:10'], date(2021, 1, 1), TIMES, True, None),
    # 用户 2026-10-12 要求 SOXX、SOXL 照同样的集合下载。SOXL 已有 EOD dte45、put-eod 和 dte30 全天 1 分钟报价（含 dte10），
    # 这里只补它缺的持仓量与 at-time；SOXX 从零补齐 EOD、持仓量、全天 1 分钟报价和 at-time。
    ('P5', 'option-eod', ['SOXX:50'], FIRST, [], False, None),
    ('P5', 'option-oi', ['SOXX:50', 'SOXL:50'], FIRST, [], False, None),
    ('P5', 'option-quote', ['SOXX:10'], FIRST, ['--window', FULL], True, None),
    ('P5', 'option-at-time', ['SOXX:10', 'SOXL:10'], FIRST, TIMES, True, None),
    # P6–P9 是用户 2026-10-13 让我自选的补充：订阅只有一个月，趁到期前把流动性高的期权尽量下全，为以后的方向留料。
    # 2026-10-13 单日实测（2025-10-01）：EOD 全链每个标的 0.3–9 秒；1 分钟全天 dte10 QQQ 7 秒、SPXW 56 秒、TSLA 15 秒、
    # NVDA 9 秒；SPY dte60 5 分钟 13–28 秒。便宜而用途最广的先下。
    # P6：EOD 与持仓量。四个指数系标的放宽到 400 天（含一年内的 LEAPS，做期限结构、长 dte），SPX 是 AM 结算的月度合约；
    # 其余是成交量靠前的 ETF 与个股，dte120。标的价格不在这里：股票、指数订阅都是免费档，用 IB / yfinance。
    ('P6', 'option-eod', ['SPY:400', 'QQQ:400', 'IWM:400', 'SPXW:400', 'SPX:400', 'VIX:240'], FIRST, [], False, None),
    ('P6', 'option-oi', ['SPY:400', 'QQQ:400', 'IWM:400', 'SPXW:400', 'SPX:400', 'VIX:240'], FIRST, [], False, None),
    ('P6', 'option-eod', LIQUID := ['TSLA:120', 'NVDA:120', 'AAPL:120', 'AMD:120', 'AMZN:120', 'META:120', 'MSFT:120',
                                    'GOOGL:120', 'NFLX:120', 'AVGO:120', 'MU:120', 'INTC:120', 'BAC:120', 'PLTR:120',
                                    'COIN:120', 'MSTR:120', 'TLT:120', 'GLD:120', 'SLV:120', 'HYG:120', 'EEM:120',
                                    'FXI:120', 'XLF:120', 'XLE:120', 'SMH:120', 'KRE:120', 'XBI:120', 'GDX:120',
                                    'TQQQ:120', 'SQQQ:120', 'UVXY:120', 'USO:120', 'ARKK:120', 'DIA:120'],
     FIRST, [], False, None),
    ('P6', 'option-oi', LIQUID, FIRST, [], False, None),
    # P7：已有尾盘的 QQQ、SPXW 补全天 1 分钟（同一份 dte10），IWM 补 2021-06 以前（含 2020-03 疫情急跌）。
    ('P7', 'option-quote', ['QQQ:10'], FIRST, ['--window', FULL], True, None),
    ('P7', 'option-quote', ['IWM:10'], FIRST, ['--window', FULL], True, date(2021, 5, 31)),
    ('P7', 'option-quote', ['SPXW:10'], FIRST, ['--window', FULL], True, None),
    # P8：个股与非股票 ETF 的全天 1 分钟 dte10（周度到期、财报、0DTE 方向）。标的价格同样走 IB / yfinance。
    ('P8', 'option-quote', ['TSLA:10', 'NVDA:10', 'AAPL:10', 'AMD:10', 'AMZN:10', 'META:10', 'MSFT:10', 'GOOGL:10'],
     FIRST, ['--window', FULL], True, None),
    ('P8', 'option-quote', ['GLD:10', 'TLT:10', 'SLV:10', 'TQQQ:10'], FIRST, ['--window', FULL], True, None),
    # P9：dte10 以外的盘中路径，给 30–60 天的策略用。按"宁可下宽集合"仍取 1 分钟：5 分钟能从 1 分钟本地派生，反过来不行。
    # 单日实测 SPY dte60 约 5,500 个合约，是 dte10 的两倍；体积最大，排在最后。
    ('P9', 'option-quote', ['SPY:60', 'QQQ:60', 'IWM:60', 'VIX:60'], FIRST, ['--window', FULL], True, None),
    ('P9', 'option-quote', ['SPXW:60'], FIRST, ['--window', FULL], True, None),
]


def batches(end: date | None = None):
    """每个任务按自然年切批；盘中任务从近往远。批次即一次 thetadl 调用的 --start/--end。"""
    end = end or T.last_complete_day()
    order = 0
    for priority, endpoint, targets, start, extra, newest_first, stop in TASKS:
        last = min(stop or end, end)
        years = list(range(start.year, last.year + 1))
        for year in (reversed(years) if newest_first else years):
            a, b = max(start, date(year, 1, 1)), min(last, date(year, 12, 31))
            yield dict(order=order, priority=priority, endpoint=endpoint, targets=targets, extra=extra, start=a, end=b,
                       batch=f"{priority}_{endpoint}_{'-'.join(t.replace(':', '') for t in targets)}_{year}")
            order += 1


def argv(row) -> list[str]:
    """该批次的 thetadl 命令行参数（缓存根固定为 data/extra/theta/raw）。
    batches() 的行里 targets / extra 是列表，manifest.parquet 的行里是空格连接的字符串，两种都接受。"""
    targets, extra = (v.split() if isinstance(v, str) else v for v in (row['targets'], row['extra']))
    return [row['endpoint'], *targets, *extra, '--tier', 'value', '--start', str(row['start']),
            '--end', str(row['end']), '--cache', str(THETA_EXTRA)]


def plan_jobs(row) -> list[T.Job]:
    """复用 thetadl.main 的参数解析：只解析、不联网，拿到该批次的全部月块。"""
    jobs = []
    real = T.plan_series

    def capture(*args, **kwargs):
        out = real(*args, **kwargs)
        jobs.extend(out)
        return out
    T.plan_series = capture
    try:
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            T.main(argv(row) + ['--plan'])
    finally:
        T.plan_series = real
    return jobs


def build(end: date | None = None) -> pl.DataFrame:
    rows = []
    for row in batches(end):
        jobs = plan_jobs(row)
        est = [T.estimate(j) for j in jobs]
        rows.append({**{k: v for k, v in row.items() if k not in ('targets', 'extra')},
                     'targets': ' '.join(row['targets']), 'extra': ' '.join(row['extra']),
                     'blocks': len(jobs), 'paths': json.dumps([str(j.path.relative_to(IB2)) for j in jobs]),
                     'est_requests': sum(e[0] for e in est), 'est_rows': sum(e[1] for e in est),
                     'est_bytes': sum(e[2] for e in est)})
    return pl.DataFrame(rows)


def main():
    df = build()
    df.write_parquet(MANIFEST)
    summary = (df.group_by('priority', 'endpoint', 'targets', 'extra', maintain_order=True)
               .agg(pl.len().alias('batches'), pl.col('blocks').sum(), pl.col('est_requests').sum(),
                    (pl.col('est_rows').sum() / 1e6).round(0).alias('est_Mrows'),
                    (pl.col('est_bytes').sum() / 1e9).round(2).alias('est_GB')))
    with pl.Config(tbl_rows=50, tbl_cols=20, tbl_width_chars=200):
        print(summary)
    print(f'{MANIFEST.relative_to(IB2)}：{df.height} 批，估算 {df["est_bytes"].sum() / 1e9:.1f} GB（按每天合约数上沿，偏多）')


if __name__ == '__main__':
    main()
