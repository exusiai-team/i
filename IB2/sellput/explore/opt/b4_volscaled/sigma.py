"""sigma_t per symbol: ATM IV (avg of call/put at strike nearest F) of the expiry whose T is closest to 30/365 among T>=14/365."""
import polars as pl
from pathlib import Path
E = Path(__file__).resolve().parent.parent / "_enriched"
def sigma(sym):
    d = pl.read_parquet(E / f"{sym}_dte50.parquet").filter(pl.col("iv").is_finite() & (pl.col("T") >= 14/365) & (pl.col("iv") > 0.02) & (pl.col("iv") < 3))
    d = d.with_columns((pl.col("strike") - pl.col("F")).abs().alias("m"), (pl.col("T") - 30/365).abs().alias("tt"))
    d = d.filter(pl.col("tt") == pl.col("tt").min().over("date"))
    d = d.filter(pl.col("m") == pl.col("m").min().over("date"))
    g = d.group_by("date").agg(pl.col("iv").mean().alias("iv"), pl.col("T").first().alias("T")).sort("date")
    return {r["date"]: r["iv"] for r in g.iter_rows(named=True)}, g
if __name__ == "__main__":
    for s in ("IWM", "SPY"):
        m, g = sigma(s); print(s, g.height, g["date"].min(), g["date"].max(), g["iv"].describe())
