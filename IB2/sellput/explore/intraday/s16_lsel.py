"""S16：按唯一口径 L 的完整执行选档，并把各折的选择取平均（集成），看能否在 L 上同时更高收益、更小回撤。

问题：R 系是在 EOD 成交上选的、I 系是在"IWM 13:30 + SPY EOD"上选的，L 却要 SPY 周四流按 15:50 盘中成交（S14 后 R1 Calmar 4.14 → 2.47）。
另外各折选出来的结构与比例很不稳定（u_long_select_r3_wide+eff+stop2+grade*.json：F1 / F2 / F3 / FINAL 的稳健几乎每折换一套流），
终选只用了最后一次的结果，回撤集中在少数几条流上。

方法（跑之前定，看结果之后不改）：
  执行   U_EXEC=L（l_spy1550.patch）：IWM 流 13:30、SPY 三个开仓位全部 15:50 盘中成交（2020-01 起，L 全段都有），其余同 L。
  选法   M_EOD = 现行 R 系的选法（读已有 json，""）、M_1330 = I 系（"_i1330"）、M_L = 同一选法在 L 执行下重跑（"_L"，
         U_VARIANT=wide+eff+stop2+grade U_EXEC=L python -B ../ab_xasset/u_long_select.py r3）。
  集成   E_L = M_L 的稳健在各折选择的平均：评估 Fk 时用 F1 … Fk 的平均（只用该折之前已经能拿到的选择），终选 = F1、F2、F3、FINAL 四个的平均；
         E_ALL = 三种选法同样做法的平均（每折 3 × k 个选择）。不在集成里另调比例。
  杠杆   每个选法 / 集成的稳健 × 1 / 1.5 / 2，尾部上限换成角色的分级上限（surv_0.35 / 0.5 / 0.65，同 R15 / R2 的做法），单笔 ≤ 1。
  评估   全部按 L 执行（$25k、slip 0.5）：
         ① 向前滚动：3 折测试段各从 $25k 起步，连乘与最差一折回撤（各选法用各折自己的选择）；
         ② L 全段（2020-12-01 → 2026-09-23）年化、回撤、Calmar、Sharpe、最差一天 / 月、笔数；
         ③ 同跌 3% / 12% 在场亏损最坏值（tail_job）；④ 去掉 L 上贡献最大的一笔、去掉收益最好的一周（该周开的单全部不开）后的 Calmar。
  准入   README：L Calmar 高于第五名（I15 2.46）才上榜；③ 同跌 12% 超过 100% 或 ④ 掉到第五名以下否决。
         另按用户目标看"年化更高且回撤更浅"（对同杠杆的 R 档）。
输出 out/s16_{wf,full,tail}.csv。用法（intraday 目录，先 l_spy1550.py build 与 M_L 选档）：THETADATA_TIER=value python -B s16_lsel.py
  cond   看过主表之后补的核对（不参与挑选）：M_L 三档与 R 系在 slip 0.5 / 1.0 × $25k / $100k / $1M 下的 L 全段、逐年收益、最大回撤的起止日
         → out/s16_{cond,year}.csv
"""
import json
import os
import runpy
import sys
from datetime import timedelta
from pathlib import Path

os.environ["U_VARIANT"] = "wide+eff+stop2+grade"
os.environ["U_EXEC"] = "L"
AB = Path(__file__).resolve().parent.parent / "ab_xasset"
CMD = sys.argv[1:]
sys.argv = [str(AB / "u_long_select.py"), "r3"]
sys.path.insert(0, str(AB))
import isim  # noqa: E402,F401
LS = runpy.run_path(str(AB / "u_long_select.py"), run_name="__mp_main__")

import numpy as np  # noqa: E402
import polars as pl  # noqa: E402

import iq  # noqa: E402

U, TR = LS["U"], LS["TR"]
FOLDS = LS["FOLDS"]
FULL = (LS["S0"], LS["HOLD"][1])
METHODS = {"M_EOD": "", "M_1330": "_i1330", "M_L": "_L"}
LEV = ((1.0, "surv_0.35"), (1.5, "surv_0.5"), (2.0, "surv_0.65"))
ORDER = ("F1", "F2", "F3", "FINAL")


def picks(tag):
    return json.loads((AB / "long" / f"u_long_select_r3_wide+eff+stop2+grade{tag}.json").read_text(encoding="utf-8"))["pick"]


def mean_w(ws):
    keys = sorted({n for w in ws for n in w})
    return {n: round(sum(w.get(n, 0.0) for w in ws) / len(ws), 4) for n in keys}


def specs():
    """{选法: {折: 稳健比例}}；集成按"该折之前已能拿到的选择"取平均。"""
    P = {m: picks(t) for m, t in METHODS.items()}
    out = {m: {f: P[m][f"{f}|稳健"]["w"] for f in ORDER} for m in METHODS}
    for lab, ms in (("E_L", ("M_L",)), ("E_ALL", tuple(METHODS))):
        out[lab] = {f: mean_w([out[m][g] for m in ms for g in ORDER[:i + 1]]) for i, f in enumerate(ORDER)}
    return out


def scaled(w, k):
    return {n: min(1.0, round(v * k, 4)) for n, v in w.items() if v > 0}


def full_row(label, w, mode, flt=None):
    cal = LS["cal_of"](*FULL)
    eq, done, _ = U.run(w, *LS["tail_of"](mode), 0.5, 25_000, cal=cal, trade_filter=flt)
    s = LS["stats_of"](eq)
    v = eq["equity"].to_numpy()
    r = v[1:] / v[:-1] - 1
    return dict(label=label, n=len(done), cagr=s["cagr"], dd=s["dd"], calmar=s["cagr"] / -s["dd"], sharpe=s["sharpe"],
                worst_day=float(r.min()), worst_day_date=str(eq["date"][int(r.argmin()) + 1]), worst_m=s["worst_m"]), eq, done


def robust(label, w, mode, eq, done):
    """去掉贡献最大的一笔（按 张数 × 总损益）、去掉收益最好的一周（该周开的单都不开）后的 Calmar。"""
    best = max(done, key=lambda x: x[1] * x[0].total)[0]
    key = (best.t0, best.info["stream"])
    a = full_row(label, w, mode, lambda x: (x.t0, x.info["stream"]) != key)[0]
    e = eq.with_columns(wk=pl.col("date").dt.truncate("1w")).group_by("wk", maintain_order=True).agg(pl.col("equity").last())
    v = np.concatenate([[1.0], e["equity"].to_numpy()])
    i = int(np.argmax(v[1:] / v[:-1]))
    w0 = e["wk"][i]
    b = full_row(label, w, mode, lambda x: not (w0 <= x.t0 < w0 + timedelta(days=7)))[0]
    return dict(drop_trade=a["calmar"], drop_trade_t0=str(best.t0), drop_week=b["calmar"], drop_week_of=str(w0))


def main():
    sp = specs()
    wf, full, tails = [], [], []
    for lab, per in sp.items():
        for k, mode in LEV:
            name = f"{lab}×{k:g}"
            g, worst = 1.0, 0.0
            for f in ("F1", "F2", "F3"):
                r = LS["eval_job"]((name, f, (scaled(per[f], k), mode), FOLDS[f][1], 0.5, 25_000))
                wf.append(dict(label=name, fold=f, cagr=r["cagr"], dd=r["dd"], ret=r["ret"], n=r["n"]))
                g, worst = g * (1 + r["ret"]), min(worst, r["dd"])
            w = scaled(per["FINAL"], k)
            row, eq, done = full_row(name, w, mode)
            row.update(wf_growth=g, wf_worst_dd=worst, **robust(name, w, mode, eq, done), w=json.dumps(w))
            full.append(row)
            tails += [x for x in LS["tail_job"]((name, (w, mode), 0.5, 25_000))]
            print(f"{name:12s} L {row['cagr'] * 100:6.1f}% / {row['dd'] * 100:6.1f}%  Calmar {row['calmar']:.2f}  Sharpe {row['sharpe']:.2f}"
                  f"  去最好一笔 {row['drop_trade']:.2f} 一周 {row['drop_week']:.2f}  滚动 ×{g:.2f} / {worst * 100:.1f}%  {row['n']} 笔", flush=True)
    for t in ("R1", "R15", "R2", "I1", "I15", "I2"):
        S = TR._lib().S
        w = dict(S.TIERS[t])
        mode = {"R1": "surv_0.35", "I1": "surv_0.35", "R15": "surv_0.5", "I15": "surv_0.5"}.get(t, "surv_0.65")
        row, eq, done = full_row(t, w, mode)
        row.update(**robust(t, w, mode, eq, done), w=json.dumps(w))
        full.append(row)
        tails += [x for x in LS["tail_job"]((t, t, 0.5, 25_000))]
        print(f"{t:12s} L {row['cagr'] * 100:6.1f}% / {row['dd'] * 100:6.1f}%  Calmar {row['calmar']:.2f}  Sharpe {row['sharpe']:.2f}"
              f"  去最好一笔 {row['drop_trade']:.2f} 一周 {row['drop_week']:.2f}  {row['n']} 笔", flush=True)
    out = iq.HERE / "out"
    pl.DataFrame(wf).write_csv(out / "s16_wf.csv")
    pl.DataFrame(full).write_csv(out / "s16_full.csv")
    tl = pl.DataFrame(tails)
    tl.write_csv(out / "s16_tail.csv")
    pl.Config.set_tbl_rows(80); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    print(tl.filter(pl.col("drop").is_in([0.03, 0.12])).group_by("label", "drop").agg(pl.col("v").min().round(3))
          .pivot(on="drop", index="label", values="v").sort("label"))


def cond():
    sp = specs()["M_L"]["FINAL"]
    S = TR._lib().S
    items = [(f"M_L×{k:g}", scaled(sp, k), mode) for k, mode in LEV]
    items += [(t, dict(S.TIERS[t]), m) for t, m in (("R1", "surv_0.35"), ("R15", "surv_0.5"), ("R2", "surv_0.65"))]
    cal = LS["cal_of"](*FULL)
    rows, yrs = [], []
    for lab, w, mode in items:
        for slip, cap in U.CONDS:
            eq, done, _ = U.run(w, *LS["tail_of"](mode), slip, cap, cal=cal)
            s = LS["stats_of"](eq)
            v = eq["equity"].to_numpy()
            pk = np.maximum.accumulate(v)
            i = int(np.argmin(v / pk - 1))
            j = int(np.argmax(v[:i + 1]))
            rows.append(dict(label=lab, slip=slip, capital=cap, n=len(done), cagr=s["cagr"], dd=s["dd"], calmar=s["cagr"] / -s["dd"],
                             sharpe=s["sharpe"], dd_peak=str(eq["date"][j]), dd_trough=str(eq["date"][i])))
            if (slip, cap) == (0.5, 25_000):
                y = eq.with_columns(y=pl.col("date").dt.year()).group_by("y", maintain_order=True).agg(pl.col("equity").last())
                yv = np.concatenate([[1.0], y["equity"].to_numpy()])
                yrs += [dict(label=lab, year=int(a), ret=float(b)) for a, b in zip(y["y"], yv[1:] / yv[:-1] - 1)]
            print(rows[-1], flush=True)
    out = iq.HERE / "out"
    pl.DataFrame(rows).write_csv(out / "s16_cond.csv")
    yd = pl.DataFrame(yrs)
    yd.write_csv(out / "s16_year.csv")
    print(yd.with_columns(pl.col("ret").round(3)).pivot(on="year", index="label", values="ret"))


if __name__ == "__main__":
    cond() if CMD == ["cond"] else main()
