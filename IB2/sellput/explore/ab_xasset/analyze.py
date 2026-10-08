"""逐笔表 → 跨标的稳健性报告 out/report.md（+ out/*.csv）。只读 out/trades.parquet。

六张表，都不重新选参：
  T1 日历机制：A/B 的核心格子（0.20Δ / 宽 4%）放到每个开仓星期 × h，每个标的的平均 ror 与 t。
  T2 A/B 每条流原样搬过去：n、平均 ror、t、胜率、最差、三段均值，以及这一格的逐笔 Sharpe 在该标的同一 (星期, h) 的
     Δ × 宽度 网格里的分位（1 = 最好）和相邻格子为正的比例（平台还是尖峰）。
  T3 Δ 剖面：主流的 (星期, h, 宽度) 固定，逐笔 Sharpe 随 Δ 的变化；每个标的最优 Δ。
  T4 门槛：每道门槛挡掉的单 vs 放行的单（其余门槛照常），各标的与按日期聚合。
  T5 出场：h ≥ 2 的流持有到期 vs 止盈 30% / 50%。
  T6 机制：短腿 IV² × 日历时间 / 实际 (结算 / 远期 − 1)²，按持有区间。
按日期聚合：同一天各标的的 ror 先取平均再算 t（各标的同一个周末高度相关，逐笔合并会高估显著性）。
"""
from __future__ import annotations

import numpy as np
import polars as pl

import common as C

WD = ["一", "二", "三", "四", "五"]
SLOTS = [(4, 1), (4, 2), (0, 1), (0, 2), (1, 1), (1, 2), (2, 1), (2, 2), (3, 1)]
SLOT_NAME = {(4, 1): "五→一", (4, 2): "五→二", (0, 1): "一→二", (0, 2): "一→三", (1, 1): "二→三", (1, 2): "二→四",
             (2, 1): "三→四", (2, 2): "三→五", (3, 1): "四→五", (3, 6): "四→+6", (4, 5): "五→五"}
ORDER = list(C.UNIVERSE)
MIN_N = 15


def tstat(x: np.ndarray) -> float:
    return x.mean() / x.std(ddof=1) * np.sqrt(len(x)) if len(x) > 2 and x.std() > 0 else np.nan


def summ(d: pl.DataFrame, col: str = "ror") -> dict:
    x = d[col].to_numpy()
    if len(x) == 0:
        return dict(n=0)
    q = np.sort(x)[: max(1, int(np.ceil(0.05 * len(x))))]
    seg = {k: d.filter(pl.col("seg") == k)[col].mean() for k in ("P0", "DEV", "REP")}
    sd = x.std(ddof=1) if len(x) > 1 else np.nan
    return dict(n=len(x), mean=x.mean(), t=tstat(x), sh=x.mean() / sd if sd and sd > 0 else np.nan,
                win=(x > 0).mean(), worst=x.min(), es5=q.mean(), **seg)


def by_date_t(d: pl.DataFrame, col: str = "ror") -> tuple[float, float, int]:
    g = d.group_by("t0").agg(pl.col(col).mean())[col].to_numpy()
    return (g.mean() if len(g) else np.nan), tstat(g), len(g)


def stream_col(tp) -> str:
    return "ror" if tp is None else f"ror_tp{int(tp * 100)}"


def pct(v):
    return "–" if v is None or not np.isfinite(v) else f"{v * 100:+.2f}"


def md(df: pl.DataFrame) -> str:
    cols = df.columns
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in df.iter_rows():
        out.append("| " + " | ".join("–" if v is None else (f"{v:.3g}" if isinstance(v, float) else str(v)) for v in r) + " |")
    return "\n".join(out)


def main():
    T = pl.read_parquet(C.OUT / "trades.parquet")
    syms = [s for s in ORDER if s in set(T["sym"])]
    G = T.filter("gate_ok")
    rep = ["# A/B 参数跨标的稳健性（ab_xasset）\n", f"标的：{', '.join(syms)}；slip 0.5；门槛照 strategy.py；ror 单位 %（每 1 美元最大亏损）。\n"]

    # ---------- T1
    rows = []
    for s in syms:
        r = {"sym": s}
        for sl in SLOTS:
            d = G.filter((pl.col("sym") == s) & (pl.col("wd") == sl[0]) & (pl.col("H") == sl[1])
                         & (pl.col("delta") == 0.20) & (pl.col("width") == 0.04))
            x = summ(d)
            r[SLOT_NAME[sl]] = f"{pct(x.get('mean'))} ({x['t']:.1f})" if x["n"] >= MIN_N else "–"
        rows.append(r)
    t1 = pl.DataFrame(rows)
    rep += ["## T1 日历机制：0.20Δ / 宽 4%，平均 ror %（t）\n", md(t1), ""]

    # ---------- T2
    rows = []
    for name, (wd, H, dl, w, tp) in C.AB_STREAMS.items():
        col = stream_col(tp)
        for s in syms:
            slot = G.filter((pl.col("sym") == s) & (pl.col("wd") == wd) & (pl.col("H") == H))
            cells = (slot.group_by("delta", "width").agg(pl.len().alias("n"), pl.col(col).mean().alias("m"),
                                                       (pl.col(col).mean() / pl.col(col).std()).alias("sh"))
                     .filter(pl.col("n") >= MIN_N))
            me = slot.filter((pl.col("delta") == dl) & (pl.col("width") == w))
            x = summ(me, col)
            if x["n"] < MIN_N:
                continue
            sh = cells["sh"].to_numpy()
            rank = (sh <= x["sh"]).mean()
            di, wi = C.DELTAS.index(dl), C.WIDTHS.index(w)
            nb = cells.filter(pl.col("delta").is_in([C.DELTAS[j] for j in (di - 1, di, di + 1) if 0 <= j < len(C.DELTAS)])
                              & pl.col("width").is_in([C.WIDTHS[j] for j in (wi - 1, wi, wi + 1) if 0 <= j < len(C.WIDTHS)])
                              & ~((pl.col("delta") == dl) & (pl.col("width") == w)))
            best = cells.sort("sh", descending=True).row(0, named=True)
            rows.append(dict(stream=name, sym=s, n=x["n"], mean=x["mean"] * 100, t=x["t"], sh=x["sh"], win=x["win"],
                             worst=x["worst"] * 100, P0=(x["P0"] or np.nan) * 100, DEV=(x["DEV"] or np.nan) * 100,
                             REP=(x["REP"] or np.nan) * 100, rank=rank, cells=len(cells),
                             nb_pos=(nb["m"] > 0).mean() if len(nb) else np.nan,
                             best=f"{best['delta']:.2f}/{best['width']:.2f}"))
    t2 = pl.DataFrame(rows)
    t2.write_csv(C.OUT / "t2_streams.csv")
    rep += ["## T2 A/B 每条流原样搬到各标的\n",
            "rank = 这一格逐笔 Sharpe 在同一 (星期, h) 的 Δ × 宽度 网格里的分位（1 = 最好）；nb_pos = 相邻格子（Δ ±1 档、宽度 ±1 档）平均 ror 为正的比例。\n",
            md(t2.with_columns(pl.col(c).round(3) for c in ("mean", "t", "sh", "win", "worst", "P0", "DEV", "REP", "rank", "nb_pos"))), ""]

    # ---------- T3
    rows = []
    for (wd, H, w) in ((4, 1, 0.04), (4, 1, 0.08), (0, 1, 0.04), (0, 1, 0.08), (0, 2, 0.02), (4, 2, 0.04)):
        for s in syms:
            r = {"slot": f"{SLOT_NAME[(wd, H)]} 宽{int(w * 100)}%", "sym": s}
            best, bv = None, -np.inf
            for dl in C.DELTAS:
                d = G.filter((pl.col("sym") == s) & (pl.col("wd") == wd) & (pl.col("H") == H) & (pl.col("delta") == dl)
                             & (pl.col("width") == w))
                x = summ(d)
                v = x["sh"] if x["n"] >= MIN_N else np.nan
                r[f"Δ{dl:.2f}"] = v
                if np.isfinite(v) and v > bv:
                    best, bv = dl, v
            r["best"] = best
            if best is not None:
                rows.append(r)
    t3 = pl.DataFrame(rows)
    t3.write_csv(C.OUT / "t3_delta.csv")
    rep += ["## T3 Δ 剖面：逐笔 Sharpe（均值 / 标准差）\n",
            md(t3.with_columns(pl.col(c).round(3) for c in t3.columns if c.startswith("Δ"))), ""]

    # ---------- T4
    rows = []
    gate_defs = {"VIX ≤ 30": ("vix_ok", ["ts_ok", "fomc_ok", "earn_ok"]),
                 "周五 VIX/VIX3M < 1": ("ts_ok", ["vix_ok", "fomc_ok", "earn_ok"]),
                 "h ≥ 2 持有期无 FOMC": ("fomc_ok", ["vix_ok", "ts_ok", "earn_ok"])}
    for gname, (g, others) in gate_defs.items():
        base = T.filter(pl.all_horizontal(others))
        for name, (wd, H, dl, w, tp) in C.AB_STREAMS.items():
            col = stream_col(tp)
            st = base.filter((pl.col("wd") == wd) & (pl.col("H") == H) & (pl.col("delta") == dl) & (pl.col("width") == w))
            blocked = st.filter(~pl.col(g))
            if blocked.is_empty():
                continue
            for s in syms + ["按日期聚合（除 IWM/SPY）"]:
                if s.startswith("按日期"):
                    d = st.filter(~pl.col("sym").is_in(["IWM", "SPY"]))
                    mb, tb, nb_ = by_date_t(d.filter(~pl.col(g)), col)
                    ma, ta, na = by_date_t(d.filter(pl.col(g)), col)
                    wb = d.filter(~pl.col(g))[col].min() if d.filter(~pl.col(g)).height else None
                else:
                    d = st.filter(pl.col("sym") == s)
                    xb, xa = summ(d.filter(~pl.col(g)), col), summ(d.filter(pl.col(g)), col)
                    if xb["n"] == 0 or xa["n"] < MIN_N:
                        continue
                    mb, nb_, ma, na, wb = xb["mean"], xb["n"], xa["mean"], xa["n"], xb["worst"]
                rows.append(dict(gate=gname, stream=name, sym=s, n_blocked=nb_, mean_blocked=mb * 100,
                                 worst_blocked=None if wb is None else wb * 100, n_kept=na, mean_kept=ma * 100))
    t4 = pl.DataFrame(rows)
    t4.write_csv(C.OUT / "t4_gates.csv")
    rep += ["## T4 门槛：被挡掉的单 vs 放行的单（平均 ror %）\n",
            md(t4.with_columns(pl.col(c).round(2) for c in ("mean_blocked", "worst_blocked", "mean_kept"))), ""]

    # ---------- T5
    rows = []
    for name, (wd, H, dl, w, tp) in C.AB_STREAMS.items():
        if H < 2:
            continue
        for s in syms:
            d = G.filter((pl.col("sym") == s) & (pl.col("wd") == wd) & (pl.col("H") == H) & (pl.col("delta") == dl)
                         & (pl.col("width") == w))
            if d.height < MIN_N:
                continue
            r = dict(stream=name, rule="止盈 30%" if tp else "持有到期", sym=s, n=d.height)
            for col, lab in (("ror", "hold"), ("ror_tp30", "tp30"), ("ror_tp50", "tp50")):
                x = summ(d, col)
                r[f"{lab}_mean"], r[f"{lab}_sh"], r[f"{lab}_worst"] = x["mean"] * 100, x["sh"], x["worst"] * 100
            rows.append(r)
    t5 = pl.DataFrame(rows)
    t5.write_csv(C.OUT / "t5_exit.csv")
    rep += ["## T5 出场：持有到期 vs 止盈（平均 ror %、逐笔 Sharpe、最差 %）\n",
            md(t5.with_columns(pl.col(c).round(3) for c in t5.columns if c.endswith(("_mean", "_sh", "_worst")))), ""]

    # ---------- T6
    rows = []
    one = T.filter("vix_ok", "earn_ok", pl.col("delta") == 0.20, pl.col("width") == 0.04).unique(["sym", "t0", "H"])
    for s in syms:
        r = {"sym": s}
        for sl in SLOTS:
            d = one.filter((pl.col("sym") == s) & (pl.col("wd") == sl[0]) & (pl.col("H") == sl[1])).drop_nulls(["iv", "ret"])
            if d.height < MIN_N:
                r[SLOT_NAME[sl]] = None
                continue
            Tm = ((d["E"] - d["t0"]).dt.total_days().cast(pl.Float64).clip(0.5, None) / 365).to_numpy()
            r[SLOT_NAME[sl]] = float((d["iv"].to_numpy() ** 2 * Tm).mean() / (d["ret"].to_numpy() ** 2).mean())
        rows.append(r)
    t6 = pl.DataFrame(rows)
    t6.write_csv(C.OUT / "t6_varratio.csv")
    rep += ["## T6 机制：隐含方差 / 实际方差（0.20Δ 短腿 IV，按持有区间）\n",
            md(t6.with_columns(pl.col(c).round(2) for c in t6.columns if c != "sym")), ""]

    # ---------- T7
    rows = []
    groups = {"IWM": ["IWM"], "其他权益指数（SPY QQQ SPXW RUTW）": ["SPY", "QQQ", "SPXW", "RUTW"],
              "GLD TLT SLV（2024-07 →）": ["GLD", "TLT", "SLV"], "7 只大型股（2026-02 →，剔除财报）": list(C.STOCKS)}
    for name, (wd, H, dl, w, tp) in C.AB_STREAMS.items():
        col = stream_col(tp)
        r = {"stream": name}
        for g, ss in groups.items():
            d = G.filter(pl.col("sym").is_in(ss) & (pl.col("wd") == wd) & (pl.col("H") == H) & (pl.col("delta") == dl)
                         & (pl.col("width") == w))
            m, t, n = by_date_t(d, col)
            r[g] = f"{pct(m)} (t {t:.1f}, {n} 天)" if n >= MIN_N else "–"
        rows.append(r)
    t7 = pl.DataFrame(rows)
    rep += ["## T7 按组聚合（同一开仓日各标的先取平均，再对日期算 t）\n", md(t7), ""]

    (C.OUT / "report.md").write_text("\n".join(rep), encoding="utf-8")
    print("\n".join(rep))


if __name__ == "__main__":
    pl.Config.set_tbl_rows(200)
    main()
