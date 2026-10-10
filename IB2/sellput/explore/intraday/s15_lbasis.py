"""S15：唯一口径 L 的 IWM / SPY 榜单数（S0 → DATA_END，见 explore/windows.py；$25k、slip 0.5）。
执行 = 实盘：IWM 流开仓日 13:30 分钟报价成交（s12_resel 的成交表与 swap，门槛 union，挂牌前 RUTW 补位仍 EOD）；
SPY 周四流 spy_thu6_d20_w16 在有分钟报价的日子（2022-01 起）按 15:50 盘中成交、收盘止盈 30% + 收盘 2 倍停损（s9_spy 的 "15:50|close"），
尾部预算的 SPY 基准价同日换成 15:50 远期；其余 SPY 流（旧档的 spy_fri1_w / spy_fri5 / spy_thu6 0.30Δ、I 系的 SPY 周五→下周五）没有分钟路径，仍 EOD。
spy = eod 一列是核对：窗口终点为 2026-09-23 时逐位等于 ab_xasset/long/u_long_select_r3_wide+eff+stop2+grade_i1330_eval.csv 的 FULL 行
（DATA_END 延长后终点不同，不再相等；要核对就临时把 full 换成 (S0, HOLD[1])）。
单进程顺序跑（补丁挂在模块上，不进 spawn 子进程）。
用法（先 s12_resel.py build、s9_spy.py paths）：THETADATA_TIER=value python -B s15_lbasis.py → out/s15_lbasis.csv、out/s15_tail.csv
完整 L（2026-10-09，S16）：U_EXEC=L 时 SPY 三个开仓位的全部流都按 15:50 盘中成交（l_spy1550.patch，SPY 分钟数据 2020-01 起），
不再另包 s9 的周四流换单；只跑一种执行，输出 out/s15_lbasis_L.csv、out/s15_tail_L.csv（先 l_spy1550.py build）。榜单按这一版。
按档出场（strategy.STOP_BY_TIER）经 exits.hook 接入，要先 `e9_stops.py paths`。
"""
import os
import runpy
import sys
from pathlib import Path

os.environ.setdefault("U_VARIANT", "wide+eff+stop2+grade")
os.environ.setdefault("U_EXEC", "i1330")
AB = Path(__file__).resolve().parent.parent / "ab_xasset"
sys.argv = [str(AB / "u_long_select.py"), "r3"]
sys.path.insert(0, str(AB))
import isim  # noqa: E402,F401  （设置 opt / ab_xasset 的导入路径，与 s12_resel.compare 相同）
LS = runpy.run_path(str(AB / "u_long_select.py"), run_name="__mp_main__")   # 按主脚本导入，才会挂上 U_EXEC=i1330 的 IWM 13:30 包装

import polars as pl  # noqa: E402

import iq  # noqa: E402
import s9_spy as S9  # noqa: E402

FULL_L = os.environ["U_EXEC"] == "L"
TIERS = ("R1", "R15", "R2", "I1", "I15", "I2", "C80G", "B4G", "B4XG", "PlanC") + (("L1", "L15", "L2", "E1", "V1", "V15", "V2", "VS1", "VS15", "VSC15", "VC2") if FULL_L else ())
MI = iq.mi_of("15:50")
R3, U = LS["R3"], LS["U"]
if FULL_L:     # 按档出场（strategy.STOP_BY_TIER，2026-10-10 起 VS15）：cur_spec(tier) 时换成该档出场的成交（exits.py）
    import exits  # noqa: E402
    exits.hook(LS)
_orig = R3.build
_spy_f0 = {t0: v[1] for t0, v in S9.itrades(MI, "close", 0.5).items()}


def spy_on(on: bool):
    """on = True：R3.build 再包一层 SPY 周四流 15:50 换单，尾部 SPY 基准价换成 15:50 远期；False：恢复（只有 IWM 13:30）。"""
    sp = U.spot()
    if on:
        def build(weights, slip, gates, *a, **k):
            tr, sym = _orig(weights, slip, gates, *a, **k)
            if any(x.info["stream"] == S9.STREAM for x in tr):
                tr, _ = S9.swap_spy(tr, sym, slip, MI, "close")
            return tr, sym
        R3.build = build
        sp["SPY"] = {**_SPY0, **_spy_f0}
    else:
        R3.build = _orig
        sp["SPY"] = dict(_SPY0)


_SPY0 = dict(U.spot()["SPY"])

if __name__ == "__main__":
    full = (LS["S0"], LS["C"].W.DATA_END)
    rows, tails = [], []
    for spy in (("L",) if FULL_L else ("eod", "15:50|close")):
        if not FULL_L:
            spy_on(spy != "eod")
        for t in TIERS:
            r = LS["eval_job"]((t, "FULL", t, full, 0.5, 25_000))
            rows.append(dict(spy=spy, **r, calmar=r["cagr"] / -r["dd"]))
            if spy != "eod":
                tails += [dict(spy=spy, **x) for x in LS["tail_job"]((t, t, 0.5, 25_000, full[1]))]
            print(spy, t, f"{r['cagr'] * 100:.1f}% / {r['dd'] * 100:.1f}%  Calmar {r['cagr'] / -r['dd']:.2f}  {r['n']} 笔", flush=True)
    df = pl.DataFrame(rows)
    sfx = "_L" if FULL_L else ""
    df.write_csv(iq.HERE / "out" / f"s15_lbasis{sfx}.csv")
    pl.DataFrame(tails).write_csv(iq.HERE / "out" / f"s15_tail{sfx}.csv")
    pl.Config.set_tbl_rows(50); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    print(df.select("spy", "label", "n", "cagr", "dd", "calmar", "sharpe", "worst_day", "worst_m").sort("spy", "calmar", descending=[False, True]))
