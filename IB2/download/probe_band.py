"""1 秒报价带（B2 / B4）请求方式的短测速：每组 8 个请求、4 并发、限时，逐请求打明细，总共 1–2 分钟。
python -B IB2/download/probe_band.py      （占 ThetaData 会话：不能和下载同时跑；云端由 cloud.py 见 PROBE_ONCE 时开跑前调用）

第一轮（2026-12-01 17:13，issue #10）：逐行权价 1s 4 并发 1.48 s/次、1 并发 1.49 s（槽真并行）；1m 0.08 s；
单到期行权价通配 > 50 s。第二轮（本文件 main）要分开的：
  E/H  同一批请求冷跑与立刻重跑 —— 服务端缓存有多大（生产里开头每次 0.5 s、之后 1.0 s，猜是缓存）
  E/N  旧日期与近期日期 —— 近期是否更便宜
  F    1s 只取 1 小时 —— 每次耗时是否随时间窗长短变（能否只请求需要的时段）
  G    tick 全天 —— 与 1s 比每次耗时（tick 行多，但服务端不用聚合）
  S/M  同一行权价连续 8 天 对 同日 8 个行权价 —— 请求排序能否吃到服务端局部性
"""
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tdxclient
import thetadl as T
from paths import ENV

D = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else date(2024, 6, 12)
SYM, P = 'QQQ', {'max_dte': 10, 'band': 5, 'nexp': 3, 'interval': '1s', 'start': '0930', 'end': '1615'}
LIMIT = 50            # 每种切法最多等这么多秒（到点不再发新请求；在途的请求照常收完再计）
T0 = time.monotonic()


def quote(c, e, k, interval='1s', strike=True):
    kw = {'symbol': SYM, 'expiration': e, 'right': 'both', 'date': D, 'interval': interval,
          'start_time': T._hms(P['start']), 'end_time': T._hms(P['end'])}
    if strike:
        kw['strike'] = f'{k:.3f}'
    return c.option_history_quote(**kw)


def variant(name, c, calls, conc):
    """calls: [(标签, 无参函数)]；并发 conc 个，LIMIT 秒后不再发新的。"""
    times, rows, lock, start = [], [0], threading.Lock(), time.monotonic()

    def one(i, label, fn):
        if time.monotonic() - start > LIMIT:
            return
        t = time.monotonic()
        try:
            n, err = fn().height, ''
        except Exception as e:  # noqa: BLE001
            n, err = 0, f' 错 {type(e).__name__} {str(e)[:80]}'
        dt = time.monotonic() - t
        with lock:
            times.append(dt)
            rows[0] += n
        print(f'  {name} #{i} {label} 并发{conc} {dt:.2f}s {n}行{err}', flush=True)
    with ThreadPoolExecutor(conc) as pool:
        wait([pool.submit(one, i, label, fn) for i, (label, fn) in enumerate(calls)])
    wall = time.monotonic() - start
    if times:
        q = statistics.quantiles(times, n=10) if len(times) > 1 else [times[0]] * 9
        print(f'== {name}：{len(times)} 次 · 墙钟 {wall:.1f}s · 每次 p50 {statistics.median(times):.2f}s p90 {q[8]:.2f}s'
              f' 最长 {max(times):.2f}s · {rows[0]} 行 · {rows[0] / wall / 1e3:.0f} 千行/s'
              f' · 每次 {rows[0] / len(times) / 1e3:.1f} 千行（累计 {time.monotonic() - T0:.0f}s）', flush=True)


def pick(c, d, n=8):
    """d 那天最近到期、ATM 附近 n 个行权价（列合约用一次当天 EOD）。"""
    cs = T._band_contracts(c, SYM, d, P)
    near = [x for x in cs if x[0] == min(e for e, _ in cs)]
    mid = len(near) // 2
    return near[max(0, mid - n // 2):mid + n // 2]


def at(c, d, e, k, interval='1s', start='0930', end='1615'):
    return c.option_history_quote(symbol=SYM, expiration=e, strike=f'{k:.3f}', right='both', date=d,
                                  interval=interval, start_time=T._hms(start), end_time=T._hms(end))


def main():
    """第二轮（2026-12-01）：冷 / 热、近期 / 旧日期、时间窗长短、tick 对 1s、同合约连续日 对 同日多合约。
    每组 8 个请求、4 并发，各用没请求过的日子，避免服务端缓存互相污染。"""
    c = tdxclient.Client(ENV, slots=4)
    first = c.meter.snapshot()
    old, new, win, tick, seq = date(2024, 3, 13), date(2026, 9, 16), date(2024, 3, 20), date(2024, 3, 27), date(2024, 4, 3)
    a = pick(c, old)
    variant('E 旧日期 1s 全天（冷）', c, [(f'{old} {k}', lambda e=e, k=k: at(c, old, e, k)) for e, k in a], 4)
    variant('H 同一批立刻重跑（热）', c, [(f'{old} {k}', lambda e=e, k=k: at(c, old, e, k)) for e, k in a], 4)
    b = pick(c, new)
    variant('N 近期日期 1s 全天（冷）', c, [(f'{new} {k}', lambda e=e, k=k: at(c, new, e, k)) for e, k in b], 4)
    w = pick(c, win)
    variant('F 1s 只取 0930-1030（冷）', c, [(f'{win} {k}', lambda e=e, k=k: at(c, win, e, k, end='1030')) for e, k in w], 4)
    t = pick(c, tick)
    variant('G tick 全天（冷）', c, [(f'{tick} {k}', lambda e=e, k=k: at(c, tick, e, k, 'tick')) for e, k in t], 4)
    s1 = pick(c, seq)
    days = [seq + timedelta(days=i) for i in range(1, 13) if (seq + timedelta(days=i)).weekday() < 5][:8]
    k0 = s1[len(s1) // 2]
    near = [(d, min(e for e, _ in T._band_contracts(c, SYM, d, P))) for d in days]   # 各天最近到期（先列好，不计时）
    variant('S 同行权价 连续 8 天（冷）', c, [(f'{d} {k0[1]}', lambda d=d, e=e: at(c, d, e, k0[1])) for d, e in near], 4)
    variant('M 同日 8 个行权价（冷，对照 S）', c, [(f'{seq} {k}', lambda e=e, k=k: at(c, seq, e, k)) for e, k in s1], 4)
    print(f'全程诊断（SDK 计量）：{tdxclient.diagnose(first, c.meter.snapshot())}', flush=True)


if __name__ == '__main__':
    main()
    sys.stdout.flush()
    import os
    os._exit(0)          # C 若超时还在收流，不等它
