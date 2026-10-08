"""长腿按宽度（现价比例）选 vs 按 Δ 选；小数张数 + $25k 整数张数。"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _base import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录
daily, q, feats, ch = load_local("SOXL")
F = feats_plus(daily, q, feats)
al = allow_by(F, pl.col("vrp") >= 0.15)
rows = []
for dte in ((11, 14, 18), (18, 21, 25)):
    for tp in (0.5, 0.7):
        for lw in ("d0.10", "d0.15", "w0.05", "w0.075", "w0.10", "w0.125", "w0.15"):
            kw = dict(long_delta=float(lw[1:])) if lw[0] == "d" else dict(long_delta=None, width=float(lw[1:]))
            sp = replace(SP.FINAL, dte=dte, tp=tp, **kw)
            r = evaluate(ch, daily, F, sp, al)
            ri = evaluate(ch, daily, F, sp, al, frac=False)
            rows.append(dict(dte=dte[1], tp=tp, long=lw, **r, **{f"i_{k}": v for k, v in ri.items() if k.startswith(("cagr", "sh_min", "dd", "n_"))}))
t = pl.DataFrame(rows)
t.write_parquet(HERE / "e10.parquet")
print(t.select("dte", "tp", "long", "sh_min", "sh_P0", "sh_DEV", "sh_REP", "cagr_P0", "cagr_DEV", "cagr_REP", "dd_DEV", "dd_REP", "n_DEV", "n_REP").sort("sh_min", descending=True))
print(t.select("dte", "tp", "long", "i_sh_min", "i_cagr_P0", "i_cagr_DEV", "i_cagr_REP", "i_dd_P0", "i_dd_DEV", "i_dd_REP", "i_n_P0", "i_n_DEV", "i_n_REP").sort("i_sh_min", descending=True))
