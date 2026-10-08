"""Paired live probe: how long one request holds the account slot — SDK public method (stream + inline decode)
vs thetadl raw path (stream only; decode after release). Same request, alternating order, many pairs."""
import json
import statistics
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

import polars as pl
from polars.testing import assert_frame_equal

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3] / "download"))
sys.path.insert(0, str(HERE))
import fast_decode as F
import thetadl as T

PAIRS = int(sys.argv[1]) if len(sys.argv) > 1 else 12
DAYS = [date(2026, 8, d) for d in (3, 4, 5, 6, 7, 10, 11, 12, 13, 14, 17, 18)]
client = T.make_client()
raw = F.raw_view(client)
rows = []
with T.SingleSession():
    for i in range(PAIRS):
        day = DAYS[i % len(DAYS)]
        kw = dict(start_date=day, end_date=day, symbol='QQQ', expiration='*', right='both', max_dte=60, strike_range=None)
        result = {}
        for variant in (('sdk', 'raw') if i % 2 == 0 else ('raw', 'sdk')):
            with T.request_slot(0):
                t0 = time.monotonic()
                out = (client if variant == 'sdk' else raw).option_history_eod(**kw)
                hold = time.monotonic() - t0
            t1 = time.monotonic()
            frame = out if variant == 'sdk' else F.decode_chunks(out)
            result[variant] = dict(hold=hold, decode_after=time.monotonic() - t1, frame=frame)
        assert_frame_equal(result['raw']['frame'], result['sdk']['frame'], check_exact=True)
        rows.append(dict(day=str(day), rows=result['sdk']['frame'].height,
                         sdk_hold=result['sdk']['hold'], raw_hold=result['raw']['hold'],
                         raw_decode_after_release=result['raw']['decode_after']))
        print(json.dumps(rows[-1]), flush=True)
diff = [r['sdk_hold'] - r['raw_hold'] for r in rows]
summary = dict(pairs=len(rows), median_rows=statistics.median(r['rows'] for r in rows),
               median_sdk_hold=statistics.median(r['sdk_hold'] for r in rows),
               median_raw_hold=statistics.median(r['raw_hold'] for r in rows),
               median_paired_saving=statistics.median(diff), mean_paired_saving=statistics.mean(diff),
               pairs_raw_faster=sum(d > 0 for d in diff),
               median_raw_decode_after_release=statistics.median(r['raw_decode_after_release'] for r in rows),
               finished_utc=datetime.now(timezone.utc).isoformat())
print(json.dumps(summary, indent=2))
(HERE / 'slot_hold.json').write_text(json.dumps(dict(summary=summary, pairs=rows), indent=2), encoding='utf-8')
