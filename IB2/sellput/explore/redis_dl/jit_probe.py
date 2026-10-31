"""新进程里第一次调用 thetadecode.decode 要多久（numba 编译 / 读缓存）。连跑两次看缓存是否命中。"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'download'))
t0 = time.perf_counter()
import thetadecode as d  # noqa: E402
import zstandard  # noqa: E402
from thetadata._proto import endpoints_pb2 as pb  # noqa: E402

t1 = time.perf_counter()
table = pb.DataTable(headers=['symbol', 'timestamp', 'bid', 'size'])
for i in range(3):
    row = table.data_table.add()
    row.values.add(text='QQQ')
    row.values.add(timestamp=pb.ZonedDateTime(epoch_ms=1760000000000 + i, zone=0))
    row.values.add(price=pb.Price(value=123 + i, type=8))
    row.values.add(number=i)
resp = pb.ResponseData(compressed_data=zstandard.ZstdCompressor().compress(table.SerializeToString()))
resp.compression_description.algo = pb.CompressionAlgo.ZSTD
t2 = time.perf_counter()
df = d.decode([resp])
t3 = time.perf_counter()
d.decode([resp])
t4 = time.perf_counter()
print(f'import {t1 - t0:.2f}s  first decode {t3 - t2:.2f}s  second {t4 - t3:.3f}s  rows={df.height}')
