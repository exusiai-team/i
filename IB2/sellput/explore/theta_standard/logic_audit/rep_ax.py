"""几次开盘很晚的指数：逐笔和日线的成交量对不对得上（对得上就是真的晚开，不是漏数据）。只用扫描结果。"""
from report_util import db, show

con = db()
show(con, '晚开的日子', """select sym, date, tvol, evol, tcnt, ecnt, nboth, only_e, only_e_vol, vol_eq from bday_te where (sym, date) in (('RUT', 20240719), ('RUTW', 20240719), ('RUT', 20220111), ('RUTW', 20220111), ('RUT', 20230524), ('RUTW', 20230524), ('NDX', 20210602), ('NDXP', 20210602), ('XND', 20210602), ('NDX', 20210608), ('NDXP', 20210608), ('XND', 20230705), ('XND', 20250425), ('NDXP', 20180104), ('SPX', 20260825), ('SPXW', 20260825), ('IWM', 20190206), ('JPM', 20190206), ('KRE', 20190206), ('SPX', 20220222), ('RUT', 20220222), ('RUTW', 20220222), ('NDX', 20220222), ('NDXP', 20220222)) order by date, sym""", 60)
