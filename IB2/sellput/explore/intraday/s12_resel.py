"""S12 在 13:30 盘中执行下重跑长 EOD 的选档（PR #15 第 3 轮 + wide+eff+stop2+grade，即现行 R 系的来源）。

做法：IWM 网格里每条流（u_long_select 的 wide 网格，4 个 IWM 开仓位 × 36 个 Δ / 宽格子）在开仓日 13:30 按当时的链选腿开一笔，
持有 ≥ 2 天的加收盘 2 倍停损（rules.cs_2.0），slip 0.5 / 1.0 → out/i1330_IWM.pkl（不入库，可重建）。
选档时设 U_EXEC=i1330：u_long_select 把 R3.build 包一层 swap()，IWM 流有盘中成交的开仓日换成 13:30 成交，
门槛 union（开仓日或前一交易日收盘任一通过）多出来的日子直接用盘中成交开；IWM 分钟数据之前（2021-10-15 前）和 RUTW 补位单仍是 EOD；
尾部预算的 IWM 基准价在有盘中成交的日子换成 13:30 的平价远期。其余（切分、结构打分、爬山、角色、评估）不变。
用法：
  THETADATA_TIER=value python -B s12_resel.py build                     # 成交表（intraday 目录）
  U_VARIANT=wide+eff+stop2+grade U_EXEC=i1330 THETADATA_TIER=value python -B u_long_select.py r3   # ab_xasset 目录
  U_VARIANT=wide+eff+stop2+grade U_EXEC=i1330 THETADATA_TIER=value python -B s12_resel.py compare     # 两种选法各折自己的选择、都按 13:30 执行
"""
from __future__ import annotations

import multiprocessing as mp
import pickle
import sys

CMD = sys.argv[1:2]
if CMD == ["compare"]:
    sys.argv = sys.argv[:1] + ["r3"]          # isim 导入 u_long_select 时按第 3 轮设置（U_VARIANT 只配 r3）
import time
from dataclasses import replace
from datetime import date
from functools import lru_cache

import numpy as np

import ipaths as P
import iq
import isim as I
import rules as R

OUTP = I.OUT / "i1330_IWM.pkl"
MI = iq.mi_of("13:30")
SLOTS = ((4, 1), (0, 1), (0, 2), (4, 2))          # f1、m1、m2、f2
DS = (0.05, 0.07, 0.10, 0.15, 0.20, 0.25)
WS = (0.02, 0.04, 0.08, 0.12, 0.16, 0.20)
CS2 = R.make("cs_2.0")
SLIPS = (0.5, 1.0)     # 成交表只建这两档；swap 收到其他 slip 直接报错


def _job(idx):
    cal = P.calendar()
    days = P.Days()
    out = {}
    for i in idx:
        wd = cal[i].weekday()
        for H in [h for (w, h) in SLOTS if w == wd]:
            ps, f = P.one(days, cal, i, wd, H, MI, [(d, w) for d in DS for w in WS])
            for p in ps:
                key = (wd, H, round(p["delta"], 2), round(p["width"], 2))
                for slip in SLIPS:
                    y = I.to_trade(p, f["F"], slip, CS2 if H >= 2 else None)
                    if y is not None:
                        out.setdefault((key, slip), {})[p["t0"]] = (y, p["F0"])
    return out


def build():
    cal = P.calendar()
    have = {p.stem.split("_")[1] for p in iq.CACHE.glob("IWM_*.parquet")}
    idx = [i for i, t in enumerate(cal) if t.weekday() in (0, 4) and f"{t:%Y%m}" in have and t >= date(2021, 10, 15)]
    t0, out = time.time(), {}
    with mp.get_context("spawn").Pool(int(sys.argv[2]) if len(sys.argv) > 2 else 3) as pool:
        for k, r in enumerate(pool.imap_unordered(_job, [idx[k:k + 8] for k in range(0, len(idx), 8)])):
            for a, b in r.items():
                out.setdefault(a, {}).update(b)
            if k % 10 == 0:
                print(f"{k + 1} 组，{sum(len(v) for v in out.values())} 笔，{time.time() - t0:.0f}s", flush=True)
    OUTP.write_bytes(pickle.dumps(out, protocol=5))
    print(f"写出 {OUTP.name}：{len(out)} 个 (流, slip)，{sum(len(v) for v in out.values())} 笔，{time.time() - t0:.0f}s")


@lru_cache(maxsize=None)
def table():
    return pickle.loads(OUTP.read_bytes())


@lru_cache(maxsize=None)
def f0_map() -> dict:
    """开仓日 → 13:30 的 IWM 平价远期（同一天各流相同到期的远期几乎一样，取第一笔）。"""
    out = {}
    for (key, slip), d in table().items():
        if slip == 0.5:
            for t0, (_, f0) in d.items():
                out.setdefault(t0, f0)
    return out


@lru_cache(maxsize=None)
def _union(key, slip) -> tuple:
    """该流在 union 门槛下可开、且有 13:30 成交的 (t0, 成交)。"""
    import s7_tiers as T
    return tuple((t0, y) for t0, (y, _) in sorted(table().get((key, slip), {}).items()) if T.gate_ok(key, t0, y.legs[0].exp, "union"))


def swap(trades, sym, slip):
    if slip not in SLIPS:
        raise ValueError(f"13:30 成交表只建了 slip {SLIPS}，slip={slip} 会静默退回 EOD 成交")
    tb = table()
    first = {}
    for x in trades:
        first.setdefault(x.info["stream"], x.info)
    have = {}
    for x in trades:
        have.setdefault(x.info["stream"], set()).add(x.t0)
    out = []
    for x in trades:
        n = x.info["stream"]
        if sym[n] != "IWM":
            out.append(x)
            continue
        key = I.stream_key(n)[1]
        y = tb.get((key, slip), {}).get(x.t0)
        out.append(x if y is None else replace(y[0], info=dict(x.info)))
    for n, info in first.items():
        if sym[n] != "IWM":
            continue
        key = I.stream_key(n)[1]
        for t0, y in _union(key, slip):
            if t0 not in have[n]:
                out.append(replace(y, info=dict(info)))
    order = {}
    for x in trades:
        order.setdefault(x.info["stream"], len(order))
    return sorted(out, key=lambda x: order[x.info["stream"]])


def patch(R3, U):
    """把 R3.build 包一层 swap，并把尾部基准价的 IWM 换成 13:30 远期（重复调用不重复包）。"""
    if getattr(R3.build, "_i1330", False):
        return
    orig = R3.build

    def build(weights, slip, gates, *a, **k):
        tr, sym = orig(weights, slip, gates, *a, **k)
        return swap(tr, sym, slip), sym
    build._i1330 = True
    R3.build = build
    sp = U.spot()
    sp["IWM"] = {**sp["IWM"], **f0_map()}


def compare():
    """EOD 选（现行 R 系的来源）与 13:30 选：各折自己选出的稳健 × 1 / 1.5 / 2，都按 13:30 执行评估各折测试段与保留段（$25k、slip 0.5）。"""
    import json
    import runpy
    ab = iq.HERE.parent / "ab_xasset"
    sys.argv = [str(ab / "u_long_select.py"), "r3"]
    LS = runpy.run_path(str(ab / "u_long_select.py"), run_name="__mp_main__")       # 按主脚本导入，带上 U_EXEC 的包装
    picks = {lab: json.loads((ab / "long" / f"u_long_select_r3_wide+eff+stop2+grade{t}.json").read_text(encoding="utf-8"))["pick"]
             for lab, t in (("EOD 选", ""), ("13:30 选", "_i1330"))}
    for lab, P in picks.items():
        for k, mode in ((1.0, None), (1.5, "surv_0.5"), (2.0, "surv_0.65")):
            g, worst, out = 1.0, 0.0, []
            for f in ("F1", "F2", "F3", "FINAL"):
                p = P[f"{f}|稳健"]
                w = {n: min(1.0, round(v * k, 4)) for n, v in p["w"].items()}
                r = LS["eval_job"](("x", f, (w, mode or p["mode"]), LS["FOLDS"][f][1], 0.5, 25_000))
                out.append(f"{f} {r['cagr'] * 100:.1f}/{r['dd'] * 100:.1f}（{r['n']} 笔）")
                if f != "FINAL":
                    g, worst = g * (1 + r["ret"]), min(worst, r["dd"])
            print(lab, f"× {k}", " | ".join(out), f"3 折连乘 ×{g:.2f} 最差 {worst * 100:.1f}", flush=True)


if __name__ == "__main__":
    {"build": build, "compare": compare}[CMD[0]]()
