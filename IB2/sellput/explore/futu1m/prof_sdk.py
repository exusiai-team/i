"""#futu 1m：剖析官方 SDK request_history_kline 一个月（QQQ 2026-09，含盘前盘后）的耗时去向。"""
import sys
import time
from pathlib import Path

from futu import AuType, KLType, OpenQuoteContext, RET_OK
from pyinstrument import Profiler

HERE = Path(__file__).parent
sym = sys.argv[1] if len(sys.argv) > 1 else 'US.QQQ'
q = OpenQuoteContext(host='127.0.0.1', port=11111)
p = Profiler(interval=0.001)
p.start()
t = time.perf_counter()
ret, d, key = q.request_history_kline(sym, start='2026-09-01', end='2026-09-30', ktype=KLType.K_1M, autype=AuType.NONE,
                                      max_count=None, extended_time=True)
wall = time.perf_counter() - t
p.stop()
q.close()
print(ret, len(d), f'{wall:.2f}s')
(HERE / 'prof_sdk.txt').write_text(p.output_text(unicode=True, show_all=False), encoding='utf-8')
