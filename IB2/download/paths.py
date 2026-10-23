"""IB2 数据根目录：下载模块与研究库都从这里导入，只在此处定义一次。布局见 IB2/AGENTS.md。"""
from pathlib import Path

IB2 = Path(__file__).resolve().parents[1]
DATA = IB2 / "data"          # 只放数据源下载的原始数据
THETA_LEGACY = DATA / "theta"  # 旧 slim 快照只保留，不作为原始数据回退
THETA = THETA_LEGACY / "raw"  # hive 外的 ThetaData 原始响应（股票 / 指数 EOD、at-time、非 1m 报价）：<SYM>/、earn/
EXTRA = DATA / "extra"       # hive 根（同步到 HF bucket 的 extra/）：option_eod/ option_oi/ option_quote_1m/ ohlc_1m/ ref/
STAGING = EXTRA / "_staging"  # 下载器的未完成块（区间文件、_partial、水位、分片）：<SYM>/，不发布
IB_DATA = DATA / "ib"        # IB 历史 K 线
YF = DATA / "yf"             # yfinance 日线、财报日期
ENV = IB2 / ".env"           # THETADATA_API_KEY
