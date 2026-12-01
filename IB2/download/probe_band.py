"""1 秒报价带（B2 / B4）请求方式的短测速：一个交易日、每种切法限时，逐请求打明细，总时长 ≤ 约 4 分钟。
python -B IB2/download/probe_band.py [YYYY-MM-DD]     （占 ThetaData 会话：不能和下载同时跑）

要回答的四件事（结论写进 .agents/notes/implemented/process/2026-12-01-theta-cloud-queue-actions.md）：
  A 现行：逐「行权价·日」call+put 一请求，4 并发 —— Actions 直连下每次多久、行/秒多少（基线）
  B 同样请求 1 并发 —— 与 A 的每次耗时比：A ≈ B 说明 4 个槽真并行；A ≈ 4×B 说明服务端按账户串行，槽没用
  C 单到期日、行权价通配、全天 1 秒（不带 strike_range）—— 一个请求拿整条到期日，能否快过逐行权价
  D 逐行权价 1 分钟 —— 请求的固定开销（行数是 1 秒的 1/60，耗时差多少就是按行计的成本）
每个请求一行：切法、序号、并发、耗时、行数；每种切法一行汇总（p50 / p90 / 行/秒 / 墙钟）。
"""
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date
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


def main():
    c = tdxclient.Client(ENV, slots=4)
    first = c.meter.snapshot()
    t = time.monotonic()
    contracts = T._band_contracts(c, SYM, D, P)
    exps = sorted({e for e, _ in contracts})
    print(f'{SYM} {D}：{len(contracts)} 个 (到期日, 行权价)，到期日 {exps}，列合约 {time.monotonic() - t:.1f}s', flush=True)
    near = [x for x in contracts if x[0] == exps[0]]
    mid = len(near) // 2
    atm = near[max(0, mid - 6):mid + 6]                      # 最近到期、ATM 附近 12 个
    far = [x for x in contracts if x[0] == exps[-1]][:12]    # 最远到期 12 个（看行权价远近、到期远近的影响）
    variant('A 逐行权价 1s 4并发', c, [(f'{e} {k}', lambda e=e, k=k: quote(c, e, k)) for e, k in atm + far], 4)
    variant('B 逐行权价 1s 1并发', c, [(f'{e} {k}', lambda e=e, k=k: quote(c, e, k)) for e, k in atm[:4]], 1)
    variant('D 逐行权价 1m 4并发', c, [(f'{e} {k}', lambda e=e, k=k: quote(c, e, k, '1m')) for e, k in atm[:8]], 4)
    box = {}
    t = time.monotonic()
    th = threading.Thread(target=lambda: box.update(df=quote(c, exps[0], None, strike=False)), daemon=True)
    th.start()
    th.join(LIMIT)
    dt = time.monotonic() - t
    if 'df' in box:
        n = box['df'].height
        print(f'== C 单到期通配 1s：1 次 {dt:.1f}s · {n} 行 · {n / dt / 1e3:.0f} 千行/s', flush=True)
    else:
        print(f'== C 单到期通配 1s：超过 {LIMIT}s 未返回（放弃）', flush=True)
    print(f'全程诊断（SDK 计量）：{tdxclient.diagnose(first, c.meter.snapshot())}', flush=True)


if __name__ == '__main__':
    main()
    sys.stdout.flush()
    import os
    os._exit(0)          # C 若超时还在收流，不等它
