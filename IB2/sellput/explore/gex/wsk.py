# #121 第4轮：见 IWM.md 4.4。在 IB2/ 下运行：uv run python -B sellput/explore/gex/wsk.py
import polars as pl, numpy as np, math, sys
from datetime import date
sys.path.insert(0,'sellput/explore/gex'); sys.path.insert(0,'download'); sys.path.insert(0,'.')
from levels import gam, load_bars
from yfdata import daily
ch=pl.read_parquet('sellput/explore/gex/out/chain_IWM.parquet')
px=daily('IWM').select('date','close').sort('date'); dts,cl=px['date'].to_list(),px['close'].to_numpy()
fr=sorted(set(pl.concat([pl.read_parquet(f'sellput/explore/timing/out/p2_{t}.parquet').select('d') for t in ('1330',)])['d'].to_list()))
bars=load_bars('IWM',fr[0],fr[-1]).filter(pl.col('m')==810); s13=dict(zip(bars['d'].to_list(),bars['close'].to_list()))
rows=[]
for d in fr:
    g=ch.filter((pl.col('d')==d)&((pl.col('exp')-pl.col('d')).dt.total_days()<=7))
    if not g.height or d not in s13: continue
    i=dts.index(d); sd=float(np.std(np.diff(np.log(cl[i-21:i])),ddof=1))
    F0=float(g.sort('exp')['F0'][0]); prev=dts[i-1]
    T=np.maximum(np.array([(e-prev).days for e in g['exp'].to_list()]),0.5)/365  # 同 features.walls：T 从前一日算
    G=gam(F0,g['K'].to_numpy(),g['iv'].to_numpy(),T)*g['oi'].to_numpy()*F0*F0
    by=pl.DataFrame({'K':g['K'],'G':G,'put':g['put']}).filter(pl.col('put')&(pl.col('K')<F0)).group_by('K').agg(pl.col('G').sum()).sort('G',descending=True)
    pw=float(by['K'][0]); S=s13[d]
    rows.append(dict(d=d,pwall=pw,d_pw=math.log(S/pw)/sd))
w=pl.DataFrame(rows)
f=pl.read_parquet('sellput/explore/timing/out/features.parquet').filter(pl.col('t')=='1330').select('d',pl.col('pwall').alias('pw_old'),pl.col('d_pw').alias('dpw_old'))
chk=w.join(f,on='d',how='inner'); print('复现旧 pwall：',chk.height,'天，相同',(chk['pwall']==chk['pw_old']).sum(),'；d_pw 相关',chk.select(pl.corr('d_pw','dpw_old')).item())
p=pl.read_parquet('sellput/explore/timing/out/p2_1330.parquet').select('d','ret')
x=w.join(p,on='d').with_columns(((pl.col('d_pw')>=0)&(pl.col('d_pw')<0.5)).alias('wsk'),
    pl.when(pl.col('d')<date(2024,4,19)).then(pl.lit('a 挂牌前（新样本）')).otherwise(pl.lit('b 挂牌起（定阈值的样本）')).alias('seg'))
# RV60 gate like IWMWG60
rv=[]
for d in x['d'].to_list():
    i=dts.index(d); rv.append(float(np.std(np.diff(np.log(cl[i-61:i])),ddof=1)*math.sqrt(252)))
x=x.with_columns(pl.Series('rv60',rv))
for lab,s in (('不设门槛',x),('RV60<26%',x.filter(pl.col('rv60')<0.26))):
    print('\n',lab)
    print(s.group_by('seg','wsk').agg(pl.len(),pl.col('ret').mean().round(4),pl.col('ret').min().round(3).alias('min'),(pl.col('ret')<-0.3).sum().alias('大亏')).sort('seg','wsk'))
    a=s.filter(pl.col('seg').str.starts_with('a'))
    k,o=a.filter(pl.col('wsk'))['ret'].to_numpy(),a.filter(~pl.col('wsk'))['ret'].to_numpy()
    print('  新样本 跳过组−保留组', round(k.mean()-o.mean(),4), 't', round((k.mean()-o.mean())/math.sqrt(k.var(ddof=1)/len(k)+o.var(ddof=1)/len(o)),2))
print(x.filter(pl.col('ret')<-0.3).select('d','d_pw','ret','rv60').sort('d'))
x=x.with_columns(pl.when(pl.col('d_pw')<0).then(pl.lit('1 墙下')).when(pl.col('d_pw')<0.5).then(pl.lit('2 墙上 0-0.5')).when(pl.col('d_pw')<1.25).then(pl.lit('3 0.5-1.25')).otherwise(pl.lit('4 >1.25')).alias('pos'))
for lab,s in (('不设门槛',x),('RV60<26%',x.filter(pl.col('rv60')<0.26))):
    print(lab); print(s.group_by('pos','seg').agg(pl.len(),pl.col('ret').mean().round(4),(pl.col('ret')<-0.3).sum().alias('big')).sort('seg','pos'))
