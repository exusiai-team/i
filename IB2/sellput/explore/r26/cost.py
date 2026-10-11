"""#41 第26轮诊断：开仓时刻两腿的中间价净价 vs 对手价净价，对手价让掉的权利金比例（give）。用法：python -B sellput/explore/r26/cost.py [变体]"""
import sys, polars as pl, numpy as np
sys.path.insert(0,'/home/user/i/IB2'); sys.path.insert(0,'/home/user/i/IB2/sellput/explore/r26')
from anatomy import parse_legs, OUT
from scripts.__main__ import CACHE, load_market
from scripts.engine.contract import OptionContract
from scripts.plugin import registry
from scripts import spec
name=sys.argv[1] if len(sys.argv)>1 else 'VS15'
m=load_market([registry.get(name)])
t=pl.read_parquet(CACHE/f'{name}_FULL_25000'/'trades.parquet')
rows=[]
for r in t.iter_rows(named=True):
    u,E,Ks,Kl=parse_legs(r['legs']); day=r['opened'].date(); mi=r['opened'].time(); mi=None if mi>=spec.MARKET_CLOSE else mi
    b,a=m.quotes([OptionContract(u,E,Ks,'P'),OptionContract(u,E,Kl,'P')],day,mi)
    mid=(b[0]+a[0])/2-(b[1]+a[1])/2; nat=b[0]-a[1]
    rows.append(dict(id=r['id'],mid=mid,nat=nat,give=(mid-nat)/mid if mid>0 else None, sh_spread=(a[0]-b[0]), lg_spread=(a[1]-b[1])))
c=pl.DataFrame(rows); c.write_parquet(OUT/f'cost_{name}.parquet')
x=pl.read_parquet(OUT/f'anatomy_{name}.parquet').join(c,on='id')
pl.Config.set_tbl_rows(60); pl.Config.set_tbl_width_chars(250)
for tag in ['iwm_fri2_d25_w2','iwm_mon1_d25_w8','iwm_mon2_d10_w8','spy_fri2_d15_w2','spy_thu6_d40_w16']:
    y=x.filter(pl.col('tag')==tag).with_columns(q=pl.col('give').qcut(3,labels=['lo','mid','hi']))
    print(tag, y.group_by('q').agg(pl.len(),pl.col('give').median().round(3).alias('g'),pl.col('ret_risk').mean().round(4).alias('rr'),(pl.col('pnl')<0).mean().round(2).alias('lr'),pl.col('pnl').sum().round(0).alias('pnl')).sort('q').rows())
