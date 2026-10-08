import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
import time
from _panel import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录
daily, q, feats, ch = load()
t0 = time.time()
p = panel(ch, daily, feats, date(2023, 11, 1), date(2026, 9, 24)).with_columns(period_col())
print("panel", p.shape, time.time() - t0)
p.write_parquet(HERE / "panel_SOXL.parquet")
