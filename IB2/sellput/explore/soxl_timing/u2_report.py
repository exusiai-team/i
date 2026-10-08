"""u2_select.csv 的旧口径 / U 并排紧凑表：每行 = 一个配置。
问题：同一配置从旧口径换到 U，名次和门槛是否翻转。
格式：名称 | 旧 年化/回撤/Sharpe/较差段Sharpe | U 年化/回撤/Sharpe/较差段Sharpe | U 的 P0/DEV/REP 年化 | U 笔数 [| 逐笔 mean ror / 每持有日 ror（旧→U）]
输出 u2_report.txt。
用法（在 soxl_timing 下）：PYTHONUTF8=1 ../../../.venv/Scripts/python.exe -B u2_report.py
"""
from pathlib import Path
import polars as pl

HERE = Path(__file__).resolve().parent
df = pl.read_csv(HERE / "u2_select.csv", infer_schema_length=None)
o = df.filter(pl.col("basis") == "old")
u = df.filter(pl.col("basis") == "U")
m = o.join(u, on=["sec", "frac", "name"], suffix="_u")
pct = lambda v: f"{v * 100:6.1f}%"
with open(HERE / "u2_report.txt", "w", encoding="utf-8") as fh:
    for sec in m["sec"].unique(maintain_order=True):
        for fr in (False, True):
            x = m.filter((pl.col("sec") == sec) & (pl.col("frac") == fr))
            if x.is_empty():
                continue
            fh.write(f"\n=== {sec} ({'小数张' if fr else '整数张 $25k'})  旧[年化 回撤 Sh 较差段Sh] | U[同] | U P0/DEV/REP | n\n")
            for r in x.iter_rows(named=True):
                s = (f"{r['name']:<38} 旧[{pct(r['cagr_FULL'])} {pct(r['dd_FULL'])} {r['sh_FULL']:5.2f} {r['sh_min']:5.2f}] "
                     f"U[{pct(r['cagr_FULL_u'])} {pct(r['dd_FULL_u'])} {r['sh_FULL_u']:5.2f} {r['sh_min_u']:5.2f}] "
                     f"{pct(r['cagr_P0_u'])}/{pct(r['cagr_DEV_u'])}/{pct(r['cagr_REP_u'])} n{r['n_FULL_u']}")
                if r.get("t_n") is not None:
                    s += f" | 逐笔 n{r['t_n']} mean {r['t_mean']:.3f}→{r['t_mean_u']:.3f} perday {r['t_perday']:.4f}→{r['t_perday_u']:.4f}"
                fh.write(s + "\n")
print("ok")
