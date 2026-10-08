"""口径 U 重选 spread.FINAL 的每个旋钮（一次改一处，其余取 FINAL）：VRP 门槛、到期、短腿 Δ、长腿 Δ、止盈、止损、价外下限、流动性门槛、
成交 slip、仓位、满额 CSP 对照。

问题：旧口径（到期不计成本）下选的参数，在 U（到期按 IBKR 规则买回短腿）下还在不在平台上、还会不会被原规则选中？
方法：和 e31 / e34 同一套官方引擎（SP.make_trades + SP.simulate，$25k 整数张数，local 数据，P0 / DEV / REP / 全段），
  每个取值各跑一次 old（u=False）和 U（u=True）；选参规则同 README：按 P0 / DEV / REP 的较差段 Sharpe（sh_min）打分，取平台中间。
  平台 = 以最优值为中心、连续且 sh_min >= 最优 sh_min - PLATEAU_TOL 的取值段；"平台中间"= 该段的中位下标。
输出：u2_final_grid.csv（逐取值，old 与 U 各一行）、u2_final_grid_summary.csv（每个旋钮：FINAL 值 / 最优值 / 平台 / 是否仍选中）。
用法（在 IB2/sellput/explore/spread 下）：
  PYTHONUTF8=1 ../../../../.venv/Scripts/python.exe -B u2_final_grid.py > u2_final_grid.log 2>&1
"""
from u2_common import *

PLATEAU_TOL = 0.10
V0 = SP.FINAL_VRP
DTE = {7: (5, 7, 9), 10: (8, 10, 14), 14: (11, 14, 18), 21: (18, 21, 25), 25: (22, 25, 28), 30: (25, 30, 35)}

# 旋钮 -> [(取值标签, {Spec 字段 / "vrp"}, 是否 FINAL 值)]
KNOBS = {
    "vrp": [(str(v), {"vrp": v}, v == V0) for v in (None, 0.05, 0.10, 0.125, 0.15, 0.175, 0.20, 0.25)],
    "dte": [(f"{k}d", {"dte": v}, k == 21) for k, v in DTE.items()],
    "short_delta": [(f"{d:g}", {"delta": d}, d == 0.30) for d in (0.20, 0.25, 0.275, 0.30, 0.325, 0.35, 0.40)],
    "long_delta": [(f"{d:g}", {"long_delta": d}, d == 0.10) for d in (0.02, 0.05, 0.075, 0.10, 0.125, 0.15, 0.20)],
    "tp": [(str(t), {"tp": t}, t == 0.7) for t in (0.3, 0.5, 0.6, 0.7, 0.8, 0.9, None)],
    "stop": [("none", {}, True), ("sl 1x", {"sl": 1.0}, False), ("sl 2x", {"sl": 2.0}, False), ("sl 3x", {"sl": 3.0}, False),
             ("close<=short", {"stop_buf": 0.0}, False), ("close<=short*1.03", {"stop_buf": 0.03}, False)],
    "min_otm": [(f"{x:.0%}", {"min_otm": x}, x == 0.0) for x in (0.0, 0.06, 0.08, 0.10, 0.12)],
    "min_vol": [(str(v), {"min_vol": v}, v == 200) for v in (0, 50, 100, 150, 200, 300, 500)],
    "max_rel_spread": [(f"{v:g}", {"max_rel_spread": v}, v == 0.20) for v in (0.15, 0.20, 0.25, 0.30, 0.40)],
    "min_vol_long": [(str(v), {"min_vol_long": v}, v == 50) for v in (0, 25, 50, 100, 200)],
    "slip": [(f"{s:g}", {"slip": s}, s == 0.5) for s in (0.0, 0.25, 0.5, 0.75, 1.0)],
    "risk(max=5x)": [(f"{r:.0%}/{5 * r:.0%}", {"risk": r, "max_risk": 5 * r}, r == 0.08) for r in (0.02, 0.04, 0.06, 0.08, 0.10, 0.12, 0.16)],
    "max_risk(risk=8%)": [(f"{m:.0%}", {"max_risk": m}, m == 0.40) for m in (0.16, 0.24, 0.32, 0.40, 0.48, 0.60)],
}


def spec_vrp(kw):
    kw = dict(kw)
    return replace(F, **{k: v for k, v in kw.items() if k != "vrp"}), kw.get("vrp", V0)


def summarize(df):
    """每个旋钮 x 口径：最优值（sh_min 最大）/ 平台 / 平台中间值 / FINAL 值是否在平台上、是否仍是平台中间。"""
    out = []
    for knob in df["knob"].unique(maintain_order=True):
        for basis in ("old", "U"):
            g = df.filter((pl.col("knob") == knob) & (pl.col("basis") == basis))
            sh = g["sh_min"].fill_nan(None).fill_null(-9).to_list()
            labels, fin = g["value"].to_list(), g["is_final"].to_list()
            ib = int(np.argmax(sh))
            lo = hi = ib
            while lo > 0 and sh[lo - 1] >= sh[ib] - PLATEAU_TOL:
                lo -= 1
            while hi < len(sh) - 1 and sh[hi + 1] >= sh[ib] - PLATEAU_TOL:
                hi += 1
            mid = (lo + hi) // 2
            i_fin = fin.index(True)
            f = g.row(i_fin, named=True)
            b = g.row(ib, named=True)
            out.append(dict(knob=knob, basis=basis, final_value=labels[i_fin], best_value=labels[ib], plateau=" ".join(labels[lo:hi + 1]),
                            plateau_mid=labels[mid], final_in_plateau=lo <= i_fin <= hi, final_is_best=ib == i_fin,
                            final_sh_min=f["sh_min"], best_sh_min=b["sh_min"], final_cagr=f["cagr_FULL"], final_dd=f["dd_FULL"], final_sh_full=f["sh_FULL"],
                            best_cagr=b["cagr_FULL"], best_dd=b["dd_FULL"], best_sh_full=b["sh_FULL"]))
    return pl.DataFrame(out)


if __name__ == "__main__":
    pl.Config.set_tbl_rows(300); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(300); pl.Config.set_float_precision(3)
    rows = []
    for knob, vals in KNOBS.items():
        for label, kw, is_final in vals:
            sp, vrp = spec_vrp(kw)
            for u, basis in ((False, "old"), (True, "U")):
                rows.append(seg_row(f"{knob}={label}", sp, vrp, False, u, "local", extra=dict(knob=knob, value=label, is_final=is_final, basis=basis)))
    # 同信号满额 / 半额 CSP 对照（CSP 的 U 只省被行权佣金）
    for x in (0.5, 1.0):
        for u, basis in ((False, "old"), (True, "U")):
            r = seg_row(f"CSP{x:.0%}", F, V0, True, u, "local", extra=dict(knob="csp", value=f"{x:.0%}", is_final=False, basis=basis), notional=x)
            rows.append(r)
    df = pl.DataFrame(rows, infer_schema_length=None)
    df.write_csv(HERE / "u2_final_grid.csv")
    cols = ["knob", "value", "is_final", "basis", "sh_P0", "sh_DEV", "sh_REP", "sh_min", "cagr_FULL", "dd_FULL", "sh_FULL", "n_FULL", "cagr_P0", "cagr_DEV", "cagr_REP"]
    for knob in df["knob"].unique(maintain_order=True):
        print(f"== {knob}")
        print(df.filter(pl.col("knob") == knob).select(cols))
    sm = summarize(df.filter(pl.col("knob") != "csp"))
    sm.write_csv(HERE / "u2_final_grid_summary.csv")
    print(sm)
