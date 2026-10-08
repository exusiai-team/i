"""口径 U 到期处理（见 u_expiry.py）下重算 README 二.4：SOXL 核心仓 C 8% + 周五快轮 W1 10% / 15% / 20%（整数张数，$25k）。

做法：把 soxl_timing/s05_account.make_trades2 换成"原函数 + apply_u"，run_multi 内部照常用它；old 行不打补丁，用来复现 README。
用法（在 IB2/sellput/explore/spread 下）：
  PYTHONUTF8=1 ../../../../.venv/Scripts/python.exe -B u_combo.py > u_combo.log 2>&1
输出：u_combo_summary.csv（各档指标）、u_combo_zones.csv（到期区间计数与成本）、u_combo_w1.csv（W1 细节）。
"""
import sys; from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "soxl_timing"))
from s10_frontier import *          # leg_core, leg_fri_g, run_multi, FULL, PERIODS3 ...（s05_account 的模块全局：daily, ch ...）
import s05_account as S5
from u_expiry import apply_u, BAND

HERE = Path(__file__).resolve().parent
_orig = S5.make_trades2
SEEN = []


def make_trades2_u(sp, start, end, allow=None, pick=None, exit_fn=None):
    tr, paths = _orig(sp, start, end, allow=allow, pick=pick, exit_fn=exit_fn)
    if tr.is_empty():
        return tr, paths
    tr = apply_u(tr, S5.daily, S5.ch, sp.slip, sp.fee, csp=False)
    SEEN.append((start, end, sp.tp, tr))
    return tr, paths


def use(u):
    S5.make_trades2 = make_trades2_u if u else _orig
    SEEN.clear()


CFG = {
    "FINAL（C 0.15 单笔 8%，合计 40%）": ([lambda: leg_core(0.15)], 0.4),
    "C 8% + W1 10%，合计 50%": ([lambda: leg_core(0.10, 0.08), lambda: leg_fri_g(0.10, 0.10)], 0.5),
    "C 8% + W1 15%，合计 70%": ([lambda: leg_core(0.10, 0.08), lambda: leg_fri_g(0.10, 0.15)], 0.7),
    "C 8% + W1 20%，合计 70%": ([lambda: leg_core(0.10, 0.08), lambda: leg_fri_g(0.10, 0.20)], 0.7),
}


def w1_stats(acct):
    w = acct.filter((pl.col("leg") == "W1") & pl.col("pnl_acct").is_not_null())
    if w.is_empty():
        return {}
    tp = w.filter(pl.col("exit") == "tp")
    return dict(w1_n=w.height, w1_hold=float(w["hold"].mean()), w1_tp_share=tp.height / w.height,
                w1_tp_le3=float((tp["hold"] <= 3).sum()) / w.height, w1_full_loss=int((w["ror"] <= -0.99).sum()),
                w1_worst_ror=float(w["ror"].min()), w1_otm_long_med=float((1 - w["K_long"] / w["S"]).median()),
                w1_otm_short_med=float((1 - w["K_short"] / w["S"]).median()),
                w1_expiry=int(w["exit"].str.starts_with("expiry").sum()))


def zones_for(acct):
    """FULL 的到期区间计数（built = SEEN 里 FULL 期全部候选；traded = 账户实际开出的）。"""
    out = []
    for s, e, tp, tr in SEEN:
        if (s, e) != FULL:
            continue
        leg = "W1" if tp == 0.5 else "C"
        f = SP.filled(tr).filter(pl.col("exit").is_in(["expiry_itm", "expiry_otm"]))
        if f.is_empty():
            continue
        g = f.group_by("zone", "u_note").agg(pl.len().alias("n"), pl.col("pnl_old").sum().alias("pnl_old_sum"), pl.col("pnl").sum().alias("pnl_u_sum"),
                                             (pl.col("pnl") - pl.col("pnl_old")).sum().alias("delta_sum"))
        out.append(g.with_columns(pl.lit(leg).alias("leg"), pl.lit("built").alias("scope")))
    a = acct.filter(pl.col("zone").is_not_null() & pl.col("pnl_acct").is_not_null())
    if a.height:
        out.append(a.group_by("leg", "zone", "u_note").agg(pl.len().alias("n"), pl.col("pnl_acct").sum().alias("pnl_u_sum"),
                                                          ((pl.col("pnl") - pl.col("pnl_old")) * pl.col("n")).sum().alias("delta_sum"))
                   .with_columns(pl.lit("traded").alias("scope"), pl.lit(None, dtype=pl.Float64).alias("pnl_old_sum")))
    return pl.concat(out, how="diagonal_relaxed") if out else pl.DataFrame()


if __name__ == "__main__":
    rows, zr, w1r = [], [], []
    for u in (False, True):
        use(u)
        tag = "U" if u else "old"
        for name, (legs, cap) in CFG.items():
            res, kept = run_multi([f() for f in legs], cap, frac=False, keep=True)
            rows.append(dict(name=name, basis=tag, **res))
            if u:
                zr.append(zones_for(kept["acct"]).with_columns(pl.lit(name).alias("name")))
                SEEN.clear()
            w1r.append(dict(name=name, basis=tag, **w1_stats(kept["acct"])))
        # s11 第 3 节的等价配置（小数张数，C 单笔 8% + W1 单笔 20%，合计 70%，只看全段）
        res, kept = run_multi([leg_core(0.10), leg_fri_g(0.10)], 0.7, periods={"FULL": FULL}, keep=True)
        w1r.append(dict(name="s11 sec3：小数张数 C8%+W1 20% 70%", basis=tag, peak_risk=res["peak_risk"], **w1_stats(kept["acct"])))
    use(False)
    df = pl.DataFrame(rows, infer_schema_length=None)
    df.write_csv(HERE / "u_combo_summary.csv")
    pl.concat(zr, how="diagonal_relaxed").write_csv(HERE / "u_combo_zones.csv")
    w1 = pl.DataFrame(w1r, infer_schema_length=None)
    w1.write_csv(HERE / "u_combo_w1.csv")
    pl.Config.set_tbl_rows(100); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(300)
    print(df.select("name", "basis", "cagr_FULL", "dd_FULL", "sh_FULL", "n_FULL", "sh_min", "cagr_P0", "cagr_DEV", "cagr_REP", "worst_m", "peak_risk", "hold",
                    "dd_DEV", "dd_REP", "sh_P0", "sh_DEV", "sh_REP"))
    print(w1)
    print(pl.concat(zr, how="diagonal_relaxed").sort("name", "scope", "leg", "zone"))
