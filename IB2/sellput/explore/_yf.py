"""yfinance 长历史日线的转引入口（实现与缓存规则见 IB2/download/yfdata.py）：
  yf_close(sym) → data/yf/adj_<sym>.parquet（复权收盘）
  yfraw(sym)    → data/yf/raw_<sym>.parquet（不复权，VIX 存为 raw_VIX）"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "download"))
from paths import YF  # noqa: E402,F401
from yfdata import yf_close, yfraw  # noqa: E402,F401
