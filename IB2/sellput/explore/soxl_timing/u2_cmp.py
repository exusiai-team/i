"""s06 / s09 / s10 账户级结果的旧口径 | U 并排紧凑表（读 s0x.parquet 与 u2_s0x.parquet，只读不重算）。
问题：笔记里排班（s06）、C+W1 与 W1+W2（s09）、门槛 / 倾斜 / 仓位前沿（s10）三张账户表，从旧口径换到 U 后名次与门槛是否翻转。
列：年化 / 回撤 / Sharpe / 较差段 Sharpe | P0 / DEV / REP 年化 | 笔数。输出 u2_cmp.txt。
用法（在 soxl_timing 下）：PYTHONUTF8=1 ../../../.venv/Scripts/python.exe -B u2_cmp.py
"""
from pathlib import Path
import polars as pl

HERE = Path(__file__).resolve().parent
pct = lambda v: f"{v * 100:6.1f}%"
with open(HERE / "u2_cmp.txt", "w", encoding="utf-8") as fh:
    for n in ("s06", "s09", "s10"):
        o = pl.read_parquet(HERE / f"{n}.parquet")
        u = pl.read_parquet(HERE / f"u2_{n}.parquet")
        m = o.join(u, on="name", suffix="_u", how="full", coalesce=True)
        fh.write(f"\n=== {n}  旧[年化 回撤 Sh 较差段Sh] | U[同] | U P0/DEV/REP | n | 在场峰值 最差月(U)\n")
        for r in m.sort("cagr_FULL_u", descending=True, nulls_last=True).iter_rows(named=True):
            if r["cagr_FULL"] is None or r["cagr_FULL_u"] is None:
                fh.write(f"{r['name']}  (只在一边)\n")
                continue
            fh.write(f"{r['name']:<44} 旧[{pct(r['cagr_FULL'])} {pct(r['dd_FULL'])} {r['sh_FULL']:5.2f} {r['sh_min']:5.2f}] "
                     f"U[{pct(r['cagr_FULL_u'])} {pct(r['dd_FULL_u'])} {r['sh_FULL_u']:5.2f} {r['sh_min_u']:5.2f}] "
                     f"{pct(r['cagr_P0_u'])}/{pct(r['cagr_DEV_u'])}/{pct(r['cagr_REP_u'])} n{r['n_FULL_u']} "
                     f"{r['peak_risk_u']:.2f} {r['worst_m_u']:.3f}\n")
print("ok")
