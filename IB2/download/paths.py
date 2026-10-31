"""IB2 数据根目录：下载模块与研究库都从这里导入，只在此处定义一次。布局见 IB2/AGENTS.md 八与 download/hive.py。"""
from pathlib import Path

IB2 = Path(__file__).resolve().parents[1]
DATA = IB2 / "data"          # 只放数据源下载的原始数据
EXTRA = DATA / "extra"       # 全部数据的 hive 根（<数据集>/underlying=/[year=/[month=/]]，分区深度见 hive.LAYOUT；hive.py 读写），同步到 HF bucket 的 extra/
LOCAL = DATA / "local"       # 只留本机、不同步 bucket 的数据，同样的 hive 布局（hive.py 读写时传 root=LOCAL）：ib_<bar>
ENV = IB2 / ".env"           # THETADATA_API_KEY
