"""#futu 1m：worker 里的本地开销（pandas→polars、zstd 19 写盘），并核对落盘文件与直接调 SDK 的结果逐值相同。"""
import io
import sys
import time
from pathlib import Path

import polars as pl
from futu import AuType, KL_FIELD, KLType, OpenQuoteContext, RET_OK
from pyinstrument import Profiler

HERE = Path(__file__).parent
root = HERE / sys.argv[1]
q = OpenQuoteContext(host='127.0.0.1', port=11111)
for sym in ('QQQ', 'SOXL'):
    ret, pdf, _ = q.request_history_kline(f'US.{sym}', start='2026-09-01', end='2026-09-30', ktype=KLType.K_1M,
                                          autype=AuType.NONE, fields=[KL_FIELD.ALL], max_count=None, extended_time=True)
    assert ret == RET_OK
    f = root / f'ohlc_1m/underlying={sym}/year=2026/month=09/{sym}_ohlc_1m_ext_202609.parquet'
    disk = pl.read_parquet(f)
    p = Profiler(interval=0.0005)
    p.start()
    t0 = time.perf_counter(); df = pl.from_pandas(pdf); t1 = time.perf_counter()
    for lvl in (19, 9, 3):
        b = io.BytesIO(); t = time.perf_counter(); df.write_parquet(b, compression='zstd', compression_level=lvl)
        print(f'{sym} zstd{lvl}: {time.perf_counter() - t:.3f}s {b.tell() / 1e6:.2f} MB')
    p.stop()
    print(f'{sym}: {df.height} 行，from_pandas {t1 - t0:.3f}s，落盘 {f.stat().st_size / 1e6:.2f} MB，'
          f'与 SDK 直接取的逐值相同 {disk.equals(df)}（schema 相同 {disk.schema == df.schema}）')
q.close()
(HERE / 'prof_local.txt').write_text(p.output_text(unicode=True), encoding='utf-8')
