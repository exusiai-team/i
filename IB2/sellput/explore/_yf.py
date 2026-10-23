"""yfinance 长历史日线的转引入口（实现与缓存规则见 IB2/download/yfdata.py）：
  yf_close(sym) → hive yf_adj（复权收盘）
  yfraw(sym)    → hive yf_raw（不复权，VIX 记为 VIX）"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "download"))
from yfdata import yf_close, yfraw  # noqa: E402,F401
