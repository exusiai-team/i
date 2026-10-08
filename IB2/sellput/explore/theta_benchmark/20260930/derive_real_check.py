"""Run thetadl.derive on real cached supersets (temp copies) and compare month by month with the files that were
actually downloaded from ThetaData for the smaller dataset. Also derives stock year files from the old range-named
files and compares them with a fresh download of the same years. Writes derive_real_check.json."""
import json
import shutil
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

import polars as pl
from polars.testing import assert_frame_equal

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3] / "download"))
import thetadl as T

CASES = [('QQQ', 'QQQ_eod_dte50_', 'put-eod', {'max_dte': 45}), ('SPY', 'SPY_eod_dte50_', 'put-eod', {'max_dte': 45}),
         ('IWM', 'IWM_eod_dte50_', 'put-eod', {'max_dte': 45}), ('SOXL', 'SOXL_put_eod_dte45_', 'put-eod', {'max_dte': 16}),
         ('QQQ', 'QQQ_put_eod_dte45_', 'put-eod', {'max_dte': 16})]
report = {}
with tempfile.TemporaryDirectory(prefix='theta-derive-check-') as tmp:
    for sym, src_prefix, endpoint, params in CASES:
        cache = Path(tmp) / f'{sym}_{src_prefix}{params["max_dte"]}'
        (cache / sym).mkdir(parents=True)
        for f in (T.CACHE / sym).glob(f'{src_prefix}*.parquet'):
            if '_partial' not in f.name:
                shutil.copy2(f, cache / sym / f.name)
        ok = derived = 0
        t0 = time.monotonic()
        for real in sorted((T.CACHE / sym).glob(f'{sym}_put_eod_dte{params["max_dte"]}_*.parquet')):
            tag = real.stem.rsplit('_', 1)[-1]
            if not tag.isdigit() or not (cache / sym / f'{src_prefix}{tag}.parquet').exists():
                continue
            a = date(int(tag[:4]), int(tag[4:]), 1)
            job = T.Job(endpoint, sym, a, T._chunk_end(a, 'month'), cache / sym / real.name, params)
            if T.derive(job) is None:
                raise AssertionError(f'not derived: {real.name}')
            derived += 1
            ref = pl.read_parquet(real).sort('date', 'expiration', 'strike')
            assert_frame_equal(pl.read_parquet(job.path), ref.select(list(T.SCHEMAS['put-eod'])), check_exact=True)
            ok += 1
        report[f'{sym} {src_prefix}* -> put dte{params["max_dte"]}'] = dict(months_equal=ok, derived=derived,
                                                                           seconds=round(time.monotonic() - t0, 2))
        print(report, flush=True)

    # Stock: derive calendar-year files from the old range-named files, compare with a fresh download of the same years.
    cache = Path(tmp) / 'stock'
    (cache / 'QQQ').mkdir(parents=True)
    for f in (T.CACHE / 'QQQ').glob('QQQ_stock_eod_*_*.parquet'):
        shutil.copy2(f, cache / 'QQQ' / f.name)
    jobs = T.plan_series('stock-eod', ['QQQ'], date(2023, 6, 1), date(2025, 12, 31), 'year', {}, cache)
    with T.SingleSession():
        base = T.make_client()
        rows = {}
        for job in jobs:
            assert T.derive(job) is not None and job.done(), job
            fresh = T.Job('stock-eod', 'QQQ', job.a, job.b, Path(tmp) / 'fresh' / job.path.name)
            stats = T.Downloader(base, log=lambda _: None, derive=False).run([fresh])
            assert not stats['fail'], stats
            assert_frame_equal(pl.read_parquet(job.path), pl.read_parquet(fresh.path), check_exact=True)
            rows[job.path.name] = pl.read_parquet(job.path).height
    report['QQQ stock year files derived from old range files == fresh download'] = rows
(HERE / 'derive_real_check.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
print(json.dumps(report, indent=2))
