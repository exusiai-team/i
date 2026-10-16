"""IB2 数据根目录：下载模块与研究库都从这里导入，只在此处定义一次。布局见 IB2/AGENTS.md。"""
from pathlib import Path

IB2 = Path(__file__).resolve().parents[1]
DATA = IB2 / "data"          # 只放数据源下载的原始数据
THETA_LEGACY = DATA / "theta"  # 旧 slim 快照只保留，不作为原始数据回退
THETA = THETA_LEGACY / "raw"  # ThetaData SDK 完整原始响应：<SYM>/、earn/
THETA_EXTRA = DATA / "extra" / "theta" / "raw"  # Value 订阅期补下的原始响应（2020 起），同步到 HF bucket
EXTRA = DATA / "extra"       # 2026-10-16 起新下的 Value 原始响应直接放 extra/<SYM>/（参考资料 extra/ref/），文件名同上
IB_DATA = DATA / "ib"        # IB 历史 K 线
YF = DATA / "yf"             # yfinance 日线、财报日期
ENV = IB2 / ".env"           # THETADATA_API_KEY
