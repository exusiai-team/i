"""Live check of thetadl.load_range for the sellput entry points, on a temp copy of the real SOXL cache.

Old options.load_put_eod never cached the running month, so every call re-downloaded it; old margin._theta_stock cached by
the caller's exact range. Measures request counts / wall time per repeated call and checks value equality vs the old path.
"""
import json
import shutil
import sys
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path

import polars as pl
from polars.testing import assert_frame_equal

HERE = Path(__file__).resolve().parent
IB2 = HERE.parents[3]
sys.path.insert(0, str(IB2 / "download"))
import thetadl as T


class Counting:
    def __init__(self, client):
        self.client, self.calls = client, 0

    def option_history_eod(self, **kw):
        self.calls += 1
        return self.client.option_history_eod(**kw)

    def stock_history_eod(self, *a):
        self.calls += 1
        return self.client.stock_history_eod(*a)


def timed(fn):
    t = time.monotonic()
    out = fn()
    return out, round(time.monotonic() - t, 2)


A, B = date(2023, 6, 1), date(2026, 9, 24)
report = {}
with T.SingleSession(), tempfile.TemporaryDirectory(prefix='theta-research-cache-') as tmp:
    cache = Path(tmp)
    (cache / 'SOXL').mkdir()
    for f in (T.CACHE / 'SOXL').glob('SOXL_put_eod_dte45_*.parquet'):
        shutil.copy2(f, cache / 'SOXL' / f.name)
    base = T.make_client()
    month0 = B.replace(day=1)

    # Old load_put_eod: cached months from files + one fresh request for the running month on every call.
    def old_put():
        with T.request_slot():
            raw = base.option_history_eod(start_date=month0, end_date=T.last_complete_day(), symbol='SOXL',
                                          expiration='*', right='put', max_dte=45)
        cur = raw.select(pl.col('created').dt.date().alias('date'), pl.col('expiration').str.to_date(),
                         'strike', 'bid', 'ask', 'close', 'volume', 'bid_size', 'ask_size')
        files = [pl.read_parquet(f).select(cur.columns) for f in sorted((cache / 'SOXL').glob('SOXL_put_eod_dte45_*.parquet'))
                 if '_partial' not in f.name and f.stem.rsplit('_', 1)[-1] < f'{month0:%Y%m}']
        return pl.concat(files + [cur]).filter(pl.col('date').is_between(A, B)).sort('date', 'expiration', 'strike')

    old, old_s = timed(old_put)
    report['put_old_path_per_call'] = dict(seconds=old_s, requests=1, rows=old.height)
    for i, end in enumerate((B, B, T.last_complete_day())):
        c = Counting(base)
        new, s = timed(lambda: T.load_range('put-eod', 'SOXL', A, end, {'max_dte': 45}, cache=cache, client=c)
                       .sort('date', 'expiration', 'strike'))
        report[f'put_new_call{i + 1}'] = dict(end=str(end), seconds=s, requests=c.calls, rows=new.height)
        if end == B:
            assert_frame_equal(new, old, check_exact=True)
        print(report, flush=True)

    # Stock: old _theta_stock named files by the caller's range (365-day segments from start), so a new range downloads again;
    # load_range reuses calendar-year files for any range.
    def old_stock(a, b):
        frames, s, n = [], a, 0
        while s <= b:
            e = min(b, s + timedelta(days=364))
            with T.request_slot():
                frames.append(base.stock_history_eod('SOXL', s, e))
            n, s = n + 1, e + timedelta(days=1)
        return T._slim_stock(pl.concat(frames)), n

    for i, (a, b) in enumerate(((A, B), (date(2024, 3, 1), date(2025, 2, 28)), (date(2025, 7, 1), B))):
        c = Counting(base)
        new, s = timed(lambda: T.load_range('stock-eod', 'SOXL', a, b, cache=cache, client=c))
        (ref, n), ref_s = timed(lambda: old_stock(a, b))
        assert_frame_equal(new, ref, check_exact=True)
        report[f'stock_call{i + 1}'] = dict(range=f'{a}..{b}', new_seconds=s, new_requests=c.calls,
                                            old_seconds=ref_s, old_requests=n, rows=new.height)
        print(report[f'stock_call{i + 1}'], flush=True)
(HERE / 'research_cache_live.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
print(json.dumps(report, indent=2))
