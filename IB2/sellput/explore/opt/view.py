"""扫描结果速览：python view.py out/s01.parquet [排序列] [筛选表达式]"""
import sys

import polars as pl

df = pl.read_parquet(sys.argv[1])
key = sys.argv[2] if len(sys.argv) > 2 else "is_ratio"
if len(sys.argv) > 3:
    df = df.filter(eval(sys.argv[3], {"pl": pl}))
cols = ["name", "n", "win", "avg_credit_risk", "is_ann", "is_mdd", "is_ratio", "is_sharpe", "oos_ann", "oos_mdd",
        "oos_ratio", "oos_sharpe", "all_ratio", "all_worst_d"]
cols = [c for c in cols if c in df.columns]
with pl.Config(tbl_rows=60, tbl_width_chars=250, float_precision=3, fmt_str_lengths=40):
    print(df.sort(key, descending=True, nulls_last=True).select(cols).head(40))
