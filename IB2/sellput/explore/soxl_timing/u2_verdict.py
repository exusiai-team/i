"""u2_select.csv 的选参判定：每个旋钮在旧口径与 U 下，当前取值的名次、各指标的最优格。
问题：笔记的"门槛 / Δ / 止盈 / 仓位"取值，在 U 下按同一套指标还是不是被选中的那一格（不是则给出 U 选的值与数字）。
指标：Sharpe（sh）、较差段 Sharpe（shmin）、年化（cagr）、年化 / |回撤|（calmar）；P0 / DEV / REP 年化跟在后面。
做法：每个旋钮一个 family = (sec, 名称正则, 整数 / 小数张, 当前值名称)；对 old / U 各排名，打印当前行、各指标最优行、当前在各指标的名次（1 = 最高）。
输出 u2_verdict.txt。
用法（在 soxl_timing 下）：PYTHONUTF8=1 ../../../.venv/Scripts/python.exe -B u2_verdict.py
"""
from pathlib import Path
import re
import polars as pl

HERE = Path(__file__).resolve().parent
df = pl.read_csv(HERE / "u2_select.csv", infer_schema_length=None).with_columns(
    (pl.col("cagr_FULL") / pl.col("dd_FULL").abs()).alias("calmar"))

FAM = [
    ("核心 VRP · C+W1 r15 cap70（整数）", "a_core_vrp", r"^C vrp\S+ r8 \+ W1 r15 cap70$", False, "C vrp0.1 r8 + W1 r15 cap70"),
    ("核心 VRP · C+W1 r20 cap70（小数）", "a_core_vrp", r"^C vrp\S+ r8 \+ W1 r20 cap70$", True, "C vrp0.1 r8 + W1 r20 cap70"),
    ("核心 VRP · C 单独 r8（整数）", "a_core_vrp", r"^C vrp\S+ 单独 r8$", False, "C vrp0.1 单独 r8"),
    ("核心 VRP · C 单独 r8（小数）", "a_core_vrp", r"^C vrp\S+ 单独 r8$", True, "C vrp0.1 单独 r8"),
    ("W1 VRP · W1 单独 r20（小数）", "b_w1_vrp", r"^W1 vrp\S+ 单独 r20$", True, "W1 vrp0.1 单独 r20"),
    ("W1 VRP · C0.10+W1 r15 cap70（整数）", "b_w1_vrp", r"^C0\.10 r8 \+ W1 vrp\S+ r15 cap70$", False, "C0.10 r8 + W1 vrp0.1 r15 cap70"),
    ("W1 VRP · C0.10+W1 r20 cap70（小数）", "b_w1_vrp", r"^C0\.10 r8 \+ W1 vrp\S+ r20 cap70$", True, "C0.10 r8 + W1 vrp0.1 r20 cap70"),
    ("W1 Δ（短 / 长）· C+W1 r15 cap70（整数）", "c_w1_delta", r"^C0\.10 r8 \+ W1 sd\S+ r15 cap70$", False, "C0.10 r8 + W1 sd0.3/ld0.1 r15 cap70"),
    ("W1 Δ（短 / 长）· C+W1 r20 cap70（小数）", "c_w1_delta", r"^C0\.10 r8 \+ W1 sd\S+ r20 cap70$", True, "C0.10 r8 + W1 sd0.3/ld0.1 r20 cap70"),
    ("W1 Δ（短 / 长）· W1 单独 r20（小数）", "c_w1_delta", r"^W1 sd\S+ 单独 r20$", True, "W1 sd0.3/ld0.1 单独 r20"),
    ("W1 Δ 容差 · C+W1 r15 cap70（整数）", "c_w1_tol", r"^C0\.10 r8 \+ W1 tol\S+ r15 cap70$", False, "C0.10 r8 + W1 tol0.08 r15 cap70"),
    ("W1 Δ 容差 · W1 单独 r20（小数）", "c_w1_tol", r"^W1 0\.30/0\.10 tol\S+ 单独 r20$", True, "W1 0.30/0.10 tol0.08 单独 r20"),
    ("W1 止盈 · C+W1 r15 cap70（整数）", "d_w1_tp", r"^C0\.10 r8 \+ W1 tp\S+ r15 cap70$", False, "C0.10 r8 + W1 tp0.5 r15 cap70"),
    ("W1 止盈 · C+W1 r20 cap70（小数）", "d_w1_tp", r"^C0\.10 r8 \+ W1 tp\S+ r20 cap70$", True, "C0.10 r8 + W1 tp0.5 r20 cap70"),
    ("W1 止盈 · W1 单独 r20（小数，含每持有日 ror）", "d_w1_tp", r"^W1 tp\S+ 单独 r20$", True, "W1 tp0.5 单独 r20"),
    ("核心止盈 · C+W1 r15 cap70（整数）", "d_core_tp", r"^C0\.10 tp\S+ r8 \+ W1 r15 cap70$", False, "C0.10 tp0.7 r8 + W1 r15 cap70"),
    ("核心止盈 · C+W1 r20 cap70（小数）", "d_core_tp", r"^C0\.10 tp\S+ r8 \+ W1 r20 cap70$", True, "C0.10 tp0.7 r8 + W1 r20 cap70"),
    ("核心止盈 · C 单独 r8（小数，含每持有日 ror）", "d_core_tp", r"^C0\.10 tp\S+ 单独 r8$", True, "C0.10 tp0.7 单独 r8"),
    ("仓位前沿（整数 $25k）", "e_frontier", r"^C r\S+ \+ W1 r\S+ cap\S+$", False, "C r0.08 + W1 r0.15 cap0.7"),
    ("仓位前沿（小数张）", "e_frontier", r"^C r\S+ \+ W1 r\S+ cap\S+$", True, "C r0.08 + W1 r0.2 cap0.7"),
]
METS = [("sh_FULL", "Sharpe"), ("sh_min", "较差段Sh"), ("cagr_FULL", "年化"), ("calmar", "年化/回撤")]
pc = lambda v: f"{v * 100:6.1f}%"


def row(r):
    s = (f"{r['name']:<38} {pc(r['cagr_FULL'])} {pc(r['dd_FULL'])} Sh{r['sh_FULL']:5.2f} 较差段{r['sh_min']:5.2f}  "
         f"P0/DEV/REP {pc(r['cagr_P0'])}/{pc(r['cagr_DEV'])}/{pc(r['cagr_REP'])} n{r['n_FULL']}")
    if r.get("t_perday") is not None and r["t_perday"] == r["t_perday"]:
        s += f"  每持有日ror {r['t_perday']:.4f}"
    return s


with open(HERE / "u2_verdict.txt", "w", encoding="utf-8") as fh:
    for title, sec, rx, fr, cur in FAM:
        fh.write(f"\n##### {title}   当前 = {cur}\n")
        for b in ("old", "U"):
            x = df.filter((pl.col("sec") == sec) & (pl.col("basis") == b) & (pl.col("frac") == fr)
                          & pl.col("name").map_elements(lambda s: re.search(rx, s) is not None, return_dtype=pl.Boolean))
            c = x.filter(pl.col("name") == cur)
            if c.is_empty():
                fh.write(f"  [{b}] 当前行缺失\n")
                continue
            ranks = {}
            for m, lab in METS:
                ranks[lab] = int(x.select((pl.col(m) > c[m][0] + 1e-12).sum()).item()) + 1
            fh.write(f"  [{b}] 共 {x.height} 格；当前名次 " + "、".join(f"{k}#{v}" for k, v in ranks.items()) + "\n")
            fh.write("     当前  " + row(c.row(0, named=True)) + "\n")
            for m, lab in METS:
                a = x.sort(m, descending=True).row(0, named=True)
                tag = "=当前" if a["name"] == cur else ""
                fh.write(f"     最高{lab:<7}{tag:<4} " + row(a) + "\n")
            if "t_perday" in x.columns and x["t_perday"].drop_nulls().len() > 0:
                a = x.sort("t_perday", descending=True).row(0, named=True)
                tag = "=当前" if a["name"] == cur else ""
                fh.write(f"     最高每持有日ror{tag:<4} " + row(a) + "\n")
print("ok")
