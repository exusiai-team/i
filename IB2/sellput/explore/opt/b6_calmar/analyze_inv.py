import polars as pl, numpy as np, pandas as pd
pd.set_option("display.width",250); pd.set_option("display.max_columns",40)
r=pd.read_csv("inverse_b4.csv"); f=pd.read_csv("leverage_fine.csv")
K=["basis","slip","capital"]
r["calmar"]=r.cagr/r.dd.abs()
b4=r[r.cand=="b4"].set_index(K); b4n=r[r.cand=="b4_nocaps"].set_index(K)
out=[]
for _,x in r.iterrows():
    key=(x.basis,x.slip,x.capital)
    # same-CAGR uniform control: interpolate Calmar along B4 x k curve (same caps mode)
    mode="caps" if x.cand.endswith("_caps") or x.cand=="b4" else "nocaps"
    g=f[(f.basis==x.basis)&(f.slip==x.slip)&(f.capital==x.capital)&(f["mode"]==mode)].sort_values("cagr")
    g=g.assign(cal=g.cagr/g.dd.abs())
    ctrl=np.interp(x.cagr,g.cagr,g.cal) if g.cagr.min()<=x.cagr<=g.cagr.max() else np.nan
    out.append(dict(cand=x.cand,basis=x.basis,slip=x.slip,capital=x.capital,cagr=x.cagr,dd=x.dd,calmar=x.calmar,ratio_vs_b4=x.calmar/b4.loc[key,"calmar"],
        ratio_vs_b4_nocaps=x.calmar/b4n.loc[key,"calmar"],calmar_uniform_samecagr=ctrl,ratio_vs_uniform=x.calmar/ctrl if ctrl==ctrl else np.nan,
        fri_excess_pp=x.fri_excess_pp,mon_excess_pp=x.mon_excess_pp,fri_oog=x.fri_oog,mon_oog=x.mon_oog,dcagr=(x.cagr-b4.loc[key,"cagr"])*100,ddd=(x.dd-b4.loc[key,"dd"])*100))
o=pd.DataFrame(out); o.to_csv("inverse_b4_analysis.csv",index=False)
s=o.groupby("cand").agg(n_above_b4=("ratio_vs_b4",lambda s:int((s>1).sum())),med_ratio_b4=("ratio_vs_b4","median"),min_ratio_b4=("ratio_vs_b4","min"),
  med_ratio_b4_nocaps=("ratio_vs_b4_nocaps","median"),med_ratio_uniform=("ratio_vs_uniform","median"),n_ratio_uni_gt1=("ratio_vs_uniform",lambda s:int((s>1).sum())),
  med_dcagr=("dcagr","median"),med_ddd=("ddd","median"),med_cagr=("cagr","median"),med_dd=("dd","median"),med_calmar=("calmar","median"),
  fri_excess_max=("fri_excess_pp","max"),mon_excess_max=("mon_excess_pp","max"),fri_oog_worst=("fri_oog","min"),mon_oog_worst=("mon_oog","min"))
print(s.round(3).T.to_string())
print(o[o.cand.isin(["inv_total_caps","inv_market_caps"])][["cand","basis","slip","capital","cagr","dd","calmar","ratio_vs_b4"]].round(3).to_string())
