"""下载流程 A/B：QQQ 1 分钟 NBBO 小样本（默认 dte2、4 天），比较旧代码（main，spawn 子进程）与新代码（单进程线程池）。
输出写到本目录 _out/<tag>/（临时 hive 根，不碰 data/extra）；pyinstrument 报告写 _out/<tag>/profile.txt。

python sellput/explore/redis_dl/bench.py --code new|old [--tag x] [--dte 2] [--start 2026-10-20] [--end 2026-10-23]   （在 IB2 目录运行）
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from datetime import date
from pathlib import Path

os.environ.setdefault('THETADATA_TIER', 'value')
HERE = Path(__file__).resolve().parent
IB2 = HERE.parents[2]
OLD = IB2 / 'temp' / 'dl-main' / 'IB2' / 'download'     # git worktree add IB2/temp/dl-main main

PARAMS = {'max_dte': 2, 'strike_range': None, 'right': 'both', 'interval': '1m', 'start': '0930', 'end': '1600'}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--code', choices=['new', 'old'], default='new')
    ap.add_argument('--tag', default=None)
    ap.add_argument('--slots', type=int, default=2)
    ap.add_argument('--dte', type=int, default=2)
    ap.add_argument('--syms', nargs='+', default=['QQQ'])
    ap.add_argument('--start', type=date.fromisoformat, default=date(2026, 10, 20))
    ap.add_argument('--end', type=date.fromisoformat, default=date(2026, 10, 23))
    a = ap.parse_args()
    sys.path.insert(0, str(OLD if a.code == 'old' else IB2 / 'download'))
    import thetadl as T
    from pyinstrument import Profiler
    T.ENV = IB2 / '.env'
    root = HERE / '_out' / (a.tag or a.code)
    shutil.rmtree(root, ignore_errors=True)
    jobs = [T.job_at('option-quote', s, a.start, a.end, {**PARAMS, 'max_dte': a.dte}, root) for s in a.syms]
    log = lambda s: print(s, flush=True)
    events = []                             # (事件, 时刻)：槽 acquire / release、解码 start / end
    if a.code == 'new':
        import contextlib
        import thetadecode
        original_slot, original_decode = T.request_slot, thetadecode.decode

        @contextlib.contextmanager
        def traced_slot(*args, **kwargs):
            with original_slot(*args, **kwargs):
                events.append(('acq', time.perf_counter()))
                release = T._LOCAL.release_slot
                done = []

                def traced_release():
                    if not done:
                        done.append(1)
                        events.append(('rel', time.perf_counter()))
                    release()
                T._LOCAL.release_slot = traced_release
                try:
                    yield
                finally:
                    traced_release()

        def traced_decode(responses):
            events.append(('dec0', time.perf_counter()))
            try:
                return original_decode(responses)
            finally:
                events.append(('dec1', time.perf_counter()))
        T.request_slot, thetadecode.decode = traced_slot, traced_decode
    t0 = time.monotonic()
    with T.SingleSession(root):
        client = T.make_client('value')
        t_login = time.monotonic() - t0
        if a.code == 'old':
            dl = T.Downloader(client, slots=a.slots, log=log,
                              client_factory=T.SharedSession.of(client) if a.slots > 1 else None)
        else:
            dl = T.Downloader(client, slots=a.slots, log=log)
        prof = Profiler(interval=0.001)
        t0 = time.monotonic()
        with prof:
            p0 = time.perf_counter()
            stats = dl.run(jobs, workers=a.slots * T.OVERSUB)
            p1 = time.perf_counter()
        t1 = time.monotonic()
    cpu = os.times()
    size = sum(j.path.stat().st_size for j in jobs if j.path.exists())
    print(f'{a.code}: rows={stats["rows"]:,} file={size / 1e6:.1f}MB wall={t1 - t0:.1f}s login={t_login:.1f}s '
          f'sdk_req_sum={stats["request_seconds"]:.1f}s retries={stats["retries"]} '
          f'proc_cpu={cpu.user + cpu.system:.1f}s children_cpu={cpu.children_user + cpu.children_system:.1f}s')
    (root / 'profile.txt').write_text(prof.output_text(unicode=True), encoding='utf-8')
    if events:
        # 槽占用：任一时刻在途请求数，按时间积分；空槽时间 = slots × 跨度 − 占用
        span0 = min(t for _, t in events)
        span1 = max(t for e, t in events if e == 'rel')
        busy = level = 0.0
        last, n, decoding, overlap, dlast = span0, 0, 0, 0.0, span0
        for e, t in sorted(events, key=lambda x: x[1]):
            busy += n * (t - last)
            overlap += (t - dlast) * (decoding > 0 and n > 0)
            last = dlast = t
            n += {'acq': 1, 'rel': -1}.get(e, 0)
            decoding += {'dec0': 1, 'dec1': -1}.get(e, 0)
        dec = sum(t1_ - t0_ for (e0, t0_), (e1, t1_) in zip(
            sorted([x for x in events if x[0] == 'dec0'], key=lambda x: x[1]),
            sorted([x for x in events if x[0] == 'dec1'], key=lambda x: x[1])))
        span = span1 - span0
        print(f'run {p1 - p0:.1f}s = 首次拿槽前 {span0 - p0:.1f}s + 下载期 {span:.1f}s + 末次放槽后收尾 {p1 - span1:.1f}s；'
              f'下载期槽占用 {busy:.1f}s / ({a.slots}×{span:.1f}s) = {busy / (a.slots * span):.0%}；'
              f'解码累计 {dec:.1f}s，其中与在途请求重叠 {overlap:.1f}s')


if __name__ == '__main__':
    main()
