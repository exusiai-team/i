"""C01：卖方价差 + λ×对冲腿 组合（逐日 P&L 相加，资本 = 两者平均在场风险之和）。λ 只在 IS 上选。"""
import numpy as np, polars as pl
from data import ENRICHED
from strat import IS_END, OOS_START
cal = sorted(pl.read_parquet(ENRICHED / "SPXW_dte60.parquet", columns=["date"])["date"].unique().to_list())
c = np.array(cal)
S = np.load("out/s01_pnl.npz"); H = np.load("out/s03_pnl.npz")
def m(p, cap, mask):
    p = p[mask]; cum = np.cumsum(p); dd = (cum - np.maximum.accumulate(np.concatenate([[0], cum]))[1:]).min()
    ann = p.mean() * 252 / cap
    return ann, dd / cap, ann / (-dd / cap) if dd < 0 else np.inf, p.mean() / p.std() * np.sqrt(252)
IS, OOS, ALL = c <= IS_END, c >= OOS_START, np.ones(len(c), bool)
shorts = ["put|30|0.05|0.04|hold", "put|30|0.1|0.04|tp50", "put|30|0.15|0.04|tp50", "put|45|0.05|0.04|tp50t", "put|14|0.1|0.04|tp50"]
hedges = [k for k in H.files if "|14|" not in k]
rows = []
for s in shorts:
    ps, rs = S[s]
    for h in hedges:
        ph, rh = H[h]
        for lam in [0, 0.02, 0.05, 0.1, 0.2]:
            # λ = 对冲腿平均在场借方 / 卖方平均在场风险
            k = lam * rs.mean() / max(rh.mean(), 1e-12)
            p, cap = ps + k * ph, rs.mean() + k * rh.mean()
            r = {"short": s, "hedge": h, "lam": lam}
            for tag, mk in (("is", IS), ("oos", OOS), ("all", ALL)):
                a, d, q, sh = m(p, cap, mk); r.update({f"{tag}_ann": a, f"{tag}_mdd": d, f"{tag}_ratio": q, f"{tag}_sh": sh})
            rows.append(r)
d = pl.DataFrame(rows)
best = d.sort("is_ratio", descending=True).group_by("short", maintain_order=True).head(3)
with pl.Config(tbl_rows=30, tbl_width_chars=260, float_precision=2, fmt_str_lengths=30):
    print(d.filter(pl.col("lam") == 0).unique("short").select("short", "is_ratio", "oos_ratio", "all_ann", "all_mdd", "all_ratio", "all_sh"))
    print(best.select("short", "hedge", "lam", "is_ratio", "oos_ratio", "all_ann", "all_mdd", "all_ratio", "all_sh"))
