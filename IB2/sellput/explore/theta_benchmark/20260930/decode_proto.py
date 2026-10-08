"""Prototype: vectorized decode of captured ResponseData vs SDK _convert_response_stream (exact equality + timing)."""
import pickle
import sys
import time
from pathlib import Path

import polars as pl
from polars.testing import assert_frame_equal

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3] / "download"))
sys.path.insert(0, str(HERE))
import fast_decode as F
import thetadl as T
from thetadata import ThetaClient
from thetadata._proto.endpoints_pb2 import ResponseData

for label in ('week', 'month'):
    raw = pickle.loads((HERE / f'raw_{label}.pkl').read_bytes())
    msgs = []
    for b in raw:
        m = ResponseData()
        m.ParseFromString(b)
        msgs.append(m)
    chunks = [(m.compression_description.algo, m.compressed_data) for m in msgs]
    fake = ThetaClient.__new__(ThetaClient)
    fake.dataframe_type = 'polars'
    t0 = time.perf_counter()
    ref = ThetaClient._convert_response_stream(fake, msgs)
    t_sdk = time.perf_counter() - t0
    t0 = time.perf_counter()
    got = F.decode_chunks(chunks)
    t_fast = time.perf_counter() - t0
    assert_frame_equal(got, ref, check_exact=True)
    saved = pl.read_parquet(HERE / f'sdk_{label}.parquet')
    assert_frame_equal(got, saved, check_exact=True)
    t0 = time.perf_counter()
    sub = F.decode_chunks(chunks, F.COLUMNS['option-eod'])
    t_sub = time.perf_counter() - t0
    assert_frame_equal(T._slim_option(sub), T._slim_option(ref), check_exact=True)
    print(f'{label}: rows={ref.height} sdk={t_sdk:.2f}s fast_all={t_fast:.2f}s fast_needed={t_sub:.2f}s '
          f'x{t_sdk / t_fast:.1f} / x{t_sdk / t_sub:.1f}; schema={dict(got.schema)}', flush=True)
