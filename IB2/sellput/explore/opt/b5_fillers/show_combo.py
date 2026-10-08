import polars as pl
pl.Config.set_tbl_width_chars(250); pl.Config.set_tbl_cols(20); pl.Config.set_tbl_rows(80)
r = pl.read_csv("out/rows_combo.csv")
for n in ("COMBO spy_mon1_w4+iwm_fri3_w4",):
    g = r.filter(pl.col("name") == n)
    print(g.select("basis","slip","cap",(pl.col("cagr")*100).round(1),(pl.col("dd")*100).round(2),(pl.col("d_cagr")*100).round(2),(pl.col("d_dd")*100).round(2),(pl.col("d_REP")*100).round(1),"dual","dominated","cut","cut_b4",(pl.col("worst_fri")*100).round(1),(pl.col("worst_mon")*100).round(1),"cap_ok"))
