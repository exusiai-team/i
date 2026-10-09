"""在 2020-12 起的长 EOD 上按唯一口径 U 重选 IWM / SPY 按星期几价差组合（README 二.5"在长 EOD 上重选"）。

问题：现行三档（C80G / B4G / B4XG）在 2020-12 → 2023-05 严格样本外亏 17%–31%、回撤 −54% 到 −72%（u_long.py）。
它们的结构（Δ、宽度）、比例、倍数、尾部上限都只在 2023-06 → 2026-09 上选过。这里用长样本重选，目标是收益更高、回撤更小。

切分（跑之前定，之后不改）
  保留段  HOLD = 2025-09-25 → 2026-09-23（最后 12 个月）。选参、向前滚动都不看它；最终三档定下后只跑一次。
  选参段  2020-12-01 → 2025-09-24。
  向前滚动 3 折（训练段都从 2020-12-01 起、逐年加长；测试段是紧接着的 12 个月，从 $25k 重新起步）：
    F1 训练 → 2022-09-30，测试 2022-10-01 → 2023-09-30
    F2 训练 → 2023-09-30，测试 2023-10-01 → 2024-09-30
    F3 训练 → 2024-09-30，测试 2024-10-01 → 2025-09-24
  终选：训练 = 整个选参段，测试 = 保留段。
  每一折、终选都把下面两步从头跑一遍，只用该折的训练段。

选法（每个训练段）
  第 1 步 结构：7 个开仓位（流的标的 × 开仓星期几 × 到期 × 出场，与现行各档相同）：
    IWM 周五→周一、周一→周二、周一→周三、周五→周二（持有到期，挂牌前 RUTW 补位，同 U）；
    SPY 周五→周一（持有到期）、周五→下周五、周四→第 6 个交易日（止盈 30%）。
    每个开仓位在 Δ × 宽度网格（IWM Δ 0.10 / 0.15 / 0.20 / 0.25 × 宽 2% / 4% / 8% / 12%；SPY Δ 0.10 / 0.15 / 0.20 / 0.30 / 0.40 × 宽 2% / 4% / 8%）上
    算每笔按 1 美元风险的逐日损益（strat.daily_pnl，到期按 U 扣买回短腿成本），打分 = 年化 / |最大回撤|（与杠杆无关），
    取 3×3 邻域平均分最高的格子（参数平台），要求训练段 ≥ 25 笔且年化 > 0；没有合格格子的开仓位不用。
  第 2 步 比例：选出的流成对爬山（u_select 同一方法：随机取两条流 a += 步长、b −= 步长（概率 0.7），步长 {0.02, 0.04, 0.08, 0.15}，
    单笔比例夹在 [0, 1]，连续 300 次没有改进就停）。目标 = 训练段年化（$25k、slip 0.5）；约束 训练段回撤 ≥ −D。
    角色：稳健 D = 0.15、进取 D = 0.25、放大 D = 0.35。尾部模式 none（不设预算）或 surv_0.8（B4X 的 16 个情景，周一 / 周四 / 周五开仓后
    在场亏损 ≤ 80% 权益）。起点：全部 0.05、全部 0.10、只开周五→周一 0.30；种子 0 / 1。每个 (D, 模式) 取训练段年化最高的一组，
    两种模式里再取训练段年化高的那个作为该角色。额度顺序：IWM 周五→周一、SPY 周五→周一、SPY 周五→下周五、IWM 周一→周二、
    IWM 周一→周三、SPY 周四、IWM 周五→周二（同现行档）。
  报告：每折测试段与保留段的年化 / 回撤，对照现行三档与计划 C 同一段；终选另报 6 个条件、全段、账本尾部。
  现行三档的选参用过 2023-06 → 2026-09，包括保留段，所以它们在保留段上的数字对它们有利。

输出 long/u_long_select[_r2|_r3]_{grid,climb,eval,tail}.csv、long/u_long_select[_r2|_r3].json。
用法（ab_xasset 下）：THETADATA_TIER=value python -B u_long_select.py [r2 | r3 | tail]
"""
from __future__ import annotations

import json
import multiprocessing as mp
import os
import random
import sys
import zlib
from datetime import date, timedelta
from functools import lru_cache

import numpy as np
import polars as pl

import common as C
import expiry_rule as ER
import r3_gapaware as R3
import transfer as TR
import u_long as L
import unified as U

sys.path.insert(0, str(C.OPT / "r1_robust"))

S0, SEL_END = C.W.S0, C.W.IS_END
HOLD = C.W.OOS                      # 保留段 = 规范里的 OOS；L 全段终点是 C.W.DATA_END
FOLDS = {"F1": ((S0, date(2022, 9, 30)), (date(2022, 10, 1), date(2023, 9, 30))),
         "F2": ((S0, date(2023, 9, 30)), (date(2023, 10, 1), date(2024, 9, 30))),
         "F3": ((S0, date(2024, 9, 30)), (date(2024, 10, 1), SEL_END)),
         "FINAL": ((S0, SEL_END), HOLD)}
# 开仓位：(名字前缀, 标的, 星期几, h, 止盈)；顺序 = 额度顺序
SLOTS = (("f1", "IWM", 4, 1, None), ("sf1", "SPY", 4, 1, None), ("sf5", "SPY", 4, 5, 0.3), ("m1", "IWM", 0, 1, None),
         ("m2", "IWM", 0, 2, None), ("st6", "SPY", 3, 6, 0.3), ("f2", "IWM", 4, 2, None))
GRID = {"IWM": ((0.10, 0.15, 0.20, 0.25), (0.02, 0.04, 0.08, 0.12)),
        "SPY": ((0.10, 0.15, 0.20, 0.30, 0.40), (0.02, 0.04, 0.08))}
MIN_N = 25
ROLES = {"稳健": 0.15, "进取": 0.25, "放大": 0.35}
MODES = ("none", "surv_0.8")
STEP = (0.02, 0.04, 0.08, 0.15)
SEEDS = (0, 1)
BUDGET = 300
# 第 2 轮（r2，看过第 1 轮结果后事先定）：第 1 轮两种模式都选了 none，换来的是深跌敞口——同跌 8% / 12% 时在场亏损 −71% 到 −105%，
# 比现行档还深（u_long_select_tail.csv）；2020-02-21 那周（VIX 17.1、门槛全过，^GSPC 周五→周五 −11.5%）就在数据起点之前。
# 所以第 2 轮把尾部预算定成角色的一部分，不再让训练段年化在有 / 无预算之间挑：B4X 的 16 个情景（同跌 2%–12% 与 1990 年以来的
# 5 组真实最坏联合跌幅），周一 / 周四 / 周五开仓后在场亏损 ≤ c × 权益，稳健 c = 0.35、进取 0.50、放大 0.65
# （现行 C80G / B4G / B4XG 同跌 12% 时 −59% / −86% / −95%）。其余（切分、结构、爬山、D）与第 1 轮相同。
# 第 3 轮（r3，看过第 2 轮结果后事先定）：第 2 轮在 $25k 上爬山，整数张取整让小比例的流在 $25k 时开不出（终选稳健 $25k 878 笔、
# $1M 1117 笔），选出来的回撤靠这个取整：同一组比例 $25k 回撤 −14.5%、$1M −31.2%（现行 C80G −53.9% / −56.9%）。
# 所以第 3 轮爬山改在 $1M（取整误差可忽略，选出的比例与本金无关），其余与第 2 轮相同；评估照旧报 6 个条件，各折测试段另报 $1M。
ROLE_MODES = {D: MODES for D in ROLES.values()}
TAG = ""
SEL_CAP = 25_000          # 爬山与各折测试段用的本金
if sys.argv[1:2] in (["r2"], ["r3"]):
    ROLE_MODES = {0.15: ("surv_0.35",), 0.25: ("surv_0.5",), 0.35: ("surv_0.65",)}
    TAG = "_" + sys.argv[1]
if sys.argv[1:2] == ["r3"]:
    SEL_CAP = 1_000_000
# 在第 3 轮上逐项改一处（u_long_refine.py，2026-10-09；环境变量 U_VARIANT，子进程继承），其余与第 3 轮相同：
#   base 不改（核对）；wide 扩网格（IWM Δ 加 0.05 / 0.07、宽加 16% / 20%，SPY Δ 加 0.05 / 0.07、宽加 12% / 16%，面板 panel_<SYM>_x.pkl）；
#   top2 每个开仓位取邻域分数前 2 的结构一起进爬山；stop1 / stop2 持有 ≥ 2 天的仓位在到期前某个收盘亏损 ≥ 1 / 2 倍权利金就平仓；
#   trend 开仓日 ^RUT（IWM、RUTW）/ ^GSPC（SPY）收盘低于 200 日均线时这条流不开；
#   ddbrake 权益比历史高点低 10% 以上时新单按一半定仓；vix 新单按 clip(当天 VIX / 20, 0.5, 1.5) 定仓。
#   sf2（2026-10-09，intraday/s22_sf2.py）：开仓位加 SPY 周五→周二（持有到期，2022-11 SPY 周二到期挂牌后才有单），额度顺序排最后。
#   trim（2026-10-09，intraday/s24_trim.py）：爬山目标从训练段年化改成"去掉收益最好的一个自然年后的累计收益"，
#   约束（训练段回撤 ≥ −D）与结构不变；针对 VS15 的领先集中在 2023 一年。
#   ivol（2026-10-09，intraday/s19_vsel.py）：V 系的定仓（strategy.vol_mult 同式）放进爬山，新单 × clip(τ / rv, 0.5, 1.5)，
#   rv = unified.rv_prev（前一交易日 IWM、SPY 20 日已实现波动），τ = 窗口之前已知的 rv 中位数（见 _ivol）。
#   eff（2026-10-09 第二批，修 wide 暴露的缺陷）：结构打分改成资金效率——单笔比例 1 时这条流一年的收益 A1 = ann × cap、
#   回撤 M1 = mdd × cap（cap = 平均在场风险），在角色回撤预算 D 内能放的杠杆 k = min(1, D / |M1|)，分数 = A1 × k = min(A1, D × ratio)；
#   每个角色按自己的 D 各选一套结构（原打分 ratio 与杠杆无关，比例上限 1 时极远价外的格子拿不到需要的杠杆）。
#   grade（第三批，eff 把尾部预算在同跌 3% 时就用满）：尾部上限按情景跌幅分级，c × sqrt(max(IWM 跌幅, SPY 跌幅) / 12%)，
#   同跌 3% / 4.7% / 8% / 12% 分别 ≤ 0.50 / 0.63 / 0.82 / 1.00 × c（第 3 轮自己的账本大致就是这个形状）。
VARIANT = os.environ.get("U_VARIANT", "")
TOPK, STOP, TREND, SIZE, EFF, GRADE = 1, None, False, None, False, False
TRIM = False
if VARIANT:
    assert SEL_CAP == 1_000_000, "U_VARIANT 只配 r3"
    TAG = f"_r3_{VARIANT}"
    for part in VARIANT.split("+"):           # 可组合，例 top2+stop2；stopX 的 X 任意（stop1.5、stop3 是 stop2 的邻域核对）
        if part == "wide":
            GRID = {"IWM": ((0.05, 0.07, 0.10, 0.15, 0.20, 0.25), (0.02, 0.04, 0.08, 0.12, 0.16, 0.20)),
                    "SPY": ((0.05, 0.07, 0.10, 0.15, 0.20, 0.30, 0.40), (0.02, 0.04, 0.08, 0.12, 0.16))}
        elif part == "top2":
            TOPK = 2
        elif part.startswith("stop"):
            STOP = float(part[4:])
        elif part == "trend":
            TREND = True
        elif part in ("ddbrake", "vix", "ivol"):
            SIZE = part
        elif part == "eff":
            EFF = True
        elif part == "grade":
            GRADE = True
        elif part == "sf2":                   # S22：加 SPY 周五→周二（持有到期），排在额度顺序最后
            SLOTS = SLOTS + (("sf2", "SPY", 4, 2, None),)
        elif part == "trim":                  # S24：爬山目标改成去掉最好一个自然年后的训练段累计收益（见 _obj）
            TRIM = True
        elif part != "base":
            raise SystemExit(f"未知 U_VARIANT {VARIANT}")


# 执行（S12，2026-10-09）：U_EXEC=i1330 时 IWM 流换成开仓日 13:30 的盘中成交（intraday/s12_resel.py，门槛 union），输出另加 _i1330 后缀；
# 评估另报现行 R1 / R15 / R2（同一执行）。
# U_EXEC=L（2026-10-09）：唯一口径 L 的完整执行——IWM 流 13:30 之外，SPY 三个开仓位的全部格子也换成 15:50 盘中成交
# （intraday/l_spy1550.py，2020-01 起；止盈流收盘止盈 30% + 收盘 2 倍停损），输出加 _L 后缀；评估另报现行 R / I 系（同一执行）。
EXEC = os.environ.get("U_EXEC", "")
if EXEC:
    assert EXEC in ("i1330", "L") and VARIANT, "U_EXEC 只配 U_VARIANT"
    TAG += f"_{EXEC}"


def sname(p, d, w):
    return f"L_{p}_d{int(round(d * 100))}_w{int(round(w * 100))}"


def _register():
    """把网格里的每条流登记进 strategy.STREAMS（lib.stream_def 从这里读）；spawn 的子进程导入本模块时也会执行。"""
    S = TR._lib().S
    for p, sym, wd, h, tp in SLOTS:
        ds, ws = GRID[sym]
        for d in ds:
            for w in ws:
                n = sname(p, d, w)
                if n not in S.STREAMS:
                    S.STREAMS[n] = S.Stream(n, sym, wd, h, d, w, tp)


_register()


def _patch_stop():
    """STOP：lib._trades 换成同一实现、平仓规则加上"亏损 ≥ STOP × 权利金"（止盈照旧）。"""
    lib = TR._lib()
    if STOP is None or getattr(lib, "_stop", None) == STOP:
        return
    import g_lib

    @lru_cache(maxsize=None)
    def _trades(sym, wd, H, delta, width, tp, slip, gates):
        sig = lib._sig()
        fomc = lib.FOMC_PATCHED if gates.basis == "patched" else lib.FOMC_README
        rule = lambda st: (tp is not None and st["gain"] >= tp) or st["gain"] <= -STOP  # noqa: E731
        out = []
        for t0, p in sorted(g_lib.panel(sym).get((wd, H, delta, width), {}).items()):
            s = sig.get(t0)
            if s is None or (s["vix"] or 99) > gates.vix_max:
                continue
            if wd == 4 and gates.ts_max is not None and not (s["ts"] is not None and s["ts"] < gates.ts_max):
                continue
            if gates.fomc and H >= 2 and any(t0 < d <= p["E"] for d in fomc):
                continue
            x = g_lib.to_trade(p, rule, slip)
            if x is not None:
                out.append(x)
        return tuple(out)

    lib._trades, lib._stop = _trades, STOP


_patch_stop()
if EXEC and __name__ in ("__main__", "__mp_main__"):     # 只在主脚本（含 spawn 子进程）里包；intraday/isim 导入本模块时不包，免得循环导入
    sys.path.insert(0, str(C.OPT.parent / "intraday"))
    if EXEC == "L":
        import l_spy1550  # noqa: E402
        l_spy1550.patch(R3, U)
    else:
        import s12_resel  # noqa: E402
        s12_resel.patch(R3, U)
_ABOVE: dict = {}


def _sym_of(name):
    return "RUTW" if name.endswith("~rutw") else TR._lib().S.STREAMS[name].sym


def _keep(x) -> bool:
    """TREND：开仓日指数收盘 ≥ 200 日均线才开。"""
    if not _ABOVE:
        for k, ix in (("RUT", "^RUT"), ("SPX", "^GSPC")):
            d = C.yf_daily(ix).sort("date").with_columns(ma=pl.col("close").rolling_mean(200))
            _ABOVE[k] = {r["date"]: r["ma"] is None or r["close"] >= r["ma"] for r in d.iter_rows(named=True)}
    s = _sym_of(x.info["stream"]) if x.info else None
    return _ABOVE["SPX" if s == "SPY" else "RUT"].get(x.t0, True)


def _size(t, eq, peak):
    if SIZE == "ddbrake":
        return 0.5 if eq < 0.9 * peak else 1.0
    v = TR._lib()._sig().get(t, {}).get("vix")
    return 1.0 if v is None else min(max(v / 20.0, 0.5), 1.5)


@lru_cache(maxsize=None)
def _ivol(a, z):
    """窗口 [a, z] 的 ivol 定仓钩子。τ 只用窗口开始前已知的 rv：训练段（从 S0 起）用训练段自己，测试段 / 保留段用 S0 到前一天
    （正好是该折的训练段），全段用选参段（同 strategy.VOL_SIZE 的 τ）。"""
    rv = U.rv_prev()
    hi = min(z, SEL_END) if a <= S0 else a - timedelta(days=1)
    tau = float(np.median([v for t, v in rv.items() if S0 <= t <= hi]))
    return lambda t, eq, peak: min(max(tau / rv[t], 0.5), 1.5) if t in rv else 1.0


def cal_of(a, z):
    return [d for d in L.cal_long(z) if a <= d <= z]


def tail_of(mode):
    S = TR._lib().S
    if mode == "none":
        return (), None
    c = float(mode.split("_")[1])
    sc = S.TAIL_SCEN_BY_TIER["B4X"]
    if GRADE:
        return sc, {wd: tuple(c * min(1.0, (max(a, b) / 0.12) ** 0.5) for a, b in sc) for wd in (0, 3, 4)}
    return sc, {wd: (c,) * len(sc) for wd in (0, 3, 4)}


# ---------------------------------------------------------------- 第 1 步：结构
_UNIT: dict = {}


def unit_trades(n):
    """一条流按 U 的成交（含 RUTW 补位、到期买回成本），slip 0.5。"""
    if n not in _UNIT:
        lib = TR._lib()
        tr, sym = R3.build({n: 0.1}, 0.5, lib.Gates(basis="patched"), True)
        if TREND:
            tr = [x for x in tr if _keep(x)]
        _UNIT[n] = ER.adjust(tr, sym, 0.5, U.EXPIRY)
    return _UNIT[n]


def grid_job(a):
    from strat import daily_pnl, metrics
    n, (ta, tz) = a
    cal = cal_of(S0, HOLD[1])
    tr = [x for x in unit_trades(n) if ta <= x.t0 <= tz]
    pnl, risk = daily_pnl(tr, cal)
    m = metrics(pnl, risk, cal, ta, tz)
    return dict(stream=n, train_end=str(tz), n=len(tr), ann=m.get("ann", np.nan), mdd=m.get("mdd", np.nan), cap=m.get("cap", np.nan),
                ratio=m.get("ratio", np.nan), win=float(np.mean([x.total > 0 for x in tr])) if tr else np.nan,
                worst=float(min((x.total / x.risk for x in tr), default=np.nan)))


def _score(r, D):
    if D is None:
        return r["ratio"]
    return min(r["ann"] * r["cap"], D * r["ratio"])       # 资金效率（EFF）：比例上限 1 内、回撤预算 D 下的年收益


def pick_struct(g: pl.DataFrame, D=None) -> dict:
    """每个开仓位取 3×3 邻域平均分最高的合格格子（TOPK = 2 时取前 2；D 给了就按资金效率打分）。返回 {开仓位: 流名或流名列表}。"""
    out = {}
    by = {r["stream"]: r for r in g.iter_rows(named=True)}
    for p, sym, *_ in SLOTS:
        ds, ws = GRID[sym]
        best, bs, cand = None, -np.inf, []
        for i, d in enumerate(ds):
            for j, w in enumerate(ws):
                r = by[sname(p, d, w)]
                if r["n"] < MIN_N or not (r["ann"] > 0):
                    continue
                nb = [_score(by[sname(p, ds[a], ws[b])], D) for a in range(max(0, i - 1), min(len(ds), i + 2))
                      for b in range(max(0, j - 1), min(len(ws), j + 2))]
                nb = [x if np.isfinite(x) else 0.0 for x in nb]
                s = float(np.mean(nb))
                cand.append((s, sname(p, d, w)))
                if s > bs:
                    best, bs = sname(p, d, w), s
        if best is not None:
            out[p] = best if TOPK == 1 else [n for _, n in sorted(cand, reverse=True)[:TOPK]]
    return out


def flat(st: dict, order: dict) -> list:
    return [n for p in sorted(st, key=order.get) for n in ([st[p]] if isinstance(st[p], str) else st[p])]


# ---------------------------------------------------------------- 第 2 步：比例
def stats_of(eq, a=None, z=None):
    from bt import stats
    s = stats(eq, a, z)
    return dict(cagr=s.get("cagr", np.nan), dd=s.get("maxdd", np.nan), sharpe=s.get("sharpe", np.nan), worst_m=s.get("worst_m", np.nan))


def ev(w, mode, cal, slip=0.5, cap=25_000):
    scen, caps = tail_of(mode)
    eq, done, sym = U.run({n: v for n, v in w.items() if v > 0}, scen, caps, slip, cap, cal=cal,
                          trade_filter=_keep if TREND else None,
                          size=(_ivol(cal[0], cal[-1]) if SIZE == "ivol" else _size) if SIZE else None)
    return eq, done, sym


def _obj(eq, r):
    """爬山目标：缺省训练段年化；TRIM 时 = 各自然年收益连乘、再除掉最好一年的 (1 + 收益)。"""
    if not TRIM:
        return r["cagr"]
    v = eq.with_columns(y=pl.col("date").dt.year()).group_by("y", maintain_order=True).agg(pl.col("equity").last())["equity"].to_list()
    g = [b / a for a, b in zip([float(eq["equity"][0])] + v[:-1], v)]
    return float(np.prod(g) / max(g)) - 1


def climb(a):
    fold, D, mode, start_lab, seed, names = a
    (ta, tz), _ = FOLDS[fold]
    cal = cal_of(ta, tz)
    rnd = random.Random(zlib.crc32(f"{fold}|{D}|{mode}|{start_lab}|{seed}".encode()))
    init = {"all05": 0.05, "all10": 0.10}
    w = {n: (init[start_lab] if start_lab in init else (0.30 if n.startswith("L_f1_") else 0.0)) for n in names}
    def f(t):
        eq = ev(t, mode, cal, cap=SEL_CAP)[0]
        r = stats_of(eq)
        r["obj"] = _obj(eq, r)
        return r
    best = f(w)
    feas = lambda r: r["dd"] >= -D and np.isfinite(r["cagr"])  # noqa: E731
    if not feas(best):            # 起点不可行：整体按比例缩到可行
        for k in (0.75, 0.5, 0.35, 0.25, 0.15, 0.1):
            t = {n: round(v * k, 3) for n, v in w.items()}
            r = f(t)
            if feas(r):
                w, best = t, r
                break
        else:
            return None
    tried, stall, n_ev = set(), 0, 0
    while stall < BUDGET:
        x, y = rnd.sample(names, 2) if len(names) > 1 else (names[0], names[0])
        t = dict(w)
        t[x] = round(min(max(t[x] + rnd.choice(STEP), 0.0), 1.0), 3)
        if rnd.random() < 0.7 and y != x:
            t[y] = round(min(max(t[y] - rnd.choice(STEP), 0.0), 1.0), 3)
        key = tuple(t.values())
        if key in tried:
            stall += 1
            continue
        tried.add(key)
        r = f(t)
        n_ev += 1
        if feas(r) and r["obj"] > best["obj"] + 1e-4:
            w, best, stall = t, r, 0
        else:
            stall += 1
    return dict(fold=fold, D=D, mode=mode, start=start_lab, seed=seed, n_ev=n_ev, w=json.dumps({n: v for n, v in w.items() if v > 0}),
                train_cagr=best["cagr"], train_dd=best["dd"], train_obj=best["obj"])


# ---------------------------------------------------------------- 评估
def cur_spec(t):
    S = TR._lib().S
    if t == "PlanC":
        return {"iwm_fri1": 0.7, "iwm_mon1": 0.7}, (), None, {"ts_max": None}
    return dict(S.TIERS[t]), S.tail_scen(t), S.TAIL_CAP.get(t), None


def eval_job(a):
    """label, fold, 权重 / 现行档, 模式, 窗口 → 指标。窗口 = (起, 止)，从 $25k 重新起步。"""
    label, fold, spec, win, slip, cap = a
    cal = cal_of(*win)
    if isinstance(spec, str):
        w, scen, caps, gates = cur_spec(spec)
        eq, done, _ = U.run(w, scen, caps, slip, cap, gates=gates, cal=cal, size=U.vol_size(spec),
                            cap_scale=U.cap_scale(spec))
    else:
        w, mode = spec
        eq, done, _ = ev(w, mode, cal, slip, cap)
    v = eq["equity"].to_numpy()
    r = v[1:] / v[:-1] - 1
    return dict(label=label, fold=fold, start=str(win[0]), end=str(win[1]), slip=slip, capital=cap, n=len(done),
                worst_day=float(r.min()) if len(r) else np.nan, ret=float(v[-1] - 1), **stats_of(eq))


def tail_job(a):
    import u_readme as UR
    label, spec, slip, cap, *end = a        # end 缺省 = 保留段终点（本脚本的 FULL 评估同一终点）；s15_lbasis 传 DATA_END
    cal = cal_of(S0, end[0] if end else HOLD[1])
    if isinstance(spec, str):
        w, scen, caps, gates = cur_spec(spec)
        eq, done, sym = U.run(w, scen, caps, slip, cap, gates=gates, cal=cal, size=U.vol_size(spec),
                              cap_scale=U.cap_scale(spec))
    else:
        eq, done, sym = ev(spec[0], spec[1], cal, slip, cap)
    v = eq["equity"].to_numpy() * cap
    prev = dict(zip(cal, np.concatenate([[cap], v[:-1]])))
    scen = [(x, x) for x in TAIL_DROPS]
    return [dict(label=label, slip=slip, capital=cap, wd=wd, drop=d, v=x)
            for wd in (0, 3, 4) for d, x in zip(TAIL_DROPS, UR.book_worst(done, cal, U.spot(), sym, scen, prev, wd))]


TAIL_DROPS = (0.03, 0.047, 0.08, 0.12)


def main():
    assert C.data.TIER != "free", "要 THETADATA_TIER=value"
    pl.Config.set_tbl_rows(300); pl.Config.set_tbl_width_chars(260); pl.Config.set_tbl_cols(-1)
    names = [sname(p, d, w) for p, sym, *_ in SLOTS for d in GRID[sym][0] for w in GRID[sym][1]]
    ctx = mp.get_context("spawn")
    with ctx.Pool(4) as pool:
        # 第 1 步
        grid = pl.DataFrame(pool.map(grid_job, [(n, tr) for n in names for tr, _ in FOLDS.values()], chunksize=8))
        grid.write_csv(C.LONG / f"u_long_select{TAG}_grid.csv")
        struct = {f: ({r: pick_struct(grid.filter(pl.col("train_end") == str(tr[1])), D) for r, D in ROLES.items()} if EFF
                      else pick_struct(grid.filter(pl.col("train_end") == str(tr[1])))) for f, (tr, _) in FOLDS.items()}
        print("结构", json.dumps(struct, indent=1))
        # 第 2 步
        order = {p: i for i, (p, *_) in enumerate(SLOTS)}
        jobs = []
        for f, st in struct.items():
            for role, D in ROLES.items():
                nm = flat(st[role] if EFF else st, order)
                for m in ROLE_MODES[D]:
                    for lab in ("all05", "all10", "f1only"):
                        for s in SEEDS:
                            jobs.append((f, D, m, lab, s, nm))
        cl = pl.DataFrame([r for r in pool.imap_unordered(climb, jobs, chunksize=1) if r is not None])
        cl.write_csv(C.LONG / f"u_long_select{TAG}_climb.csv")
        pick = {}
        for f in FOLDS:
            for role, D in ROLES.items():
                # 训练段年化相同（尾部上限卡住、成交一样）时按 模式 / 起点 / 种子 定序，免得 imap_unordered 的到达顺序决定挑哪组
                g = cl.filter((pl.col("fold") == f) & (pl.col("D") == D)).sort(
                    ["train_obj", "mode", "start", "seed"], descending=[True, False, False, False])
                b = g.row(0, named=True)
                st_names = flat(struct[f][role] if EFF else struct[f], order)
                w = json.loads(b["w"])
                pick[f"{f}|{role}"] = dict(fold=f, role=role, D=D, mode=b["mode"], w={n: w[n] for n in st_names if n in w},
                                           train_cagr=b["train_cagr"], train_dd=b["train_dd"])
        (C.LONG / f"u_long_select{TAG}.json").write_text(json.dumps(dict(struct=struct, pick=pick), indent=1, ensure_ascii=False),
                                                   encoding="utf-8")
        # 评估：每折测试段（新档 vs 现行档 / 计划 C），终选在保留段、全段与 6 个条件
        refs = ("C80G", "B4G", "B4XG", "PlanC") + (("R1", "R15", "R2") if EXEC else ()) + (("I1", "I15", "I2") if EXEC == "L" else ())
        ev_jobs = []
        for f, (_, te) in FOLDS.items():
            for role in ROLES:
                p = pick[f"{f}|{role}"]
                ev_jobs += [(f"new_{role}", f, (p["w"], p["mode"]), te, 0.5, c) for c in {25_000, SEL_CAP}]
            for t in refs:
                ev_jobs += [(t, f, t, te, 0.5, c) for c in {25_000, SEL_CAP}]
        full = (S0, HOLD[1])
        for role in ROLES:
            p = pick[f"FINAL|{role}"]
            for slip, cap in U.CONDS:
                ev_jobs.append((f"new_{role}", "FULL", (p["w"], p["mode"]), full, slip, cap))
                ev_jobs.append((f"new_{role}", "SEL", (p["w"], p["mode"]), (S0, SEL_END), slip, cap))
                ev_jobs.append((f"new_{role}", "HOLD6", (p["w"], p["mode"]), HOLD, slip, cap))
        for t in refs:
            for slip, cap in U.CONDS:
                ev_jobs.append((t, "FULL", t, full, slip, cap))
                ev_jobs.append((t, "SEL", t, (S0, SEL_END), slip, cap))
                ev_jobs.append((t, "HOLD6", t, HOLD, slip, cap))
        evd = pl.DataFrame(pool.map(eval_job, ev_jobs, chunksize=2))
        evd.write_csv(C.LONG / f"u_long_select{TAG}_eval.csv")
        tl = pl.DataFrame([r for x in pool.map(tail_job, [(f"new_{role}", (pick[f"FINAL|{role}"]["w"], pick[f"FINAL|{role}"]["mode"]), s, c)
                                                         for role in ROLES for s, c in U.CONDS]
                                                + [(t, t, s, c) for t in refs[:3] for s, c in U.CONDS]) for r in x])
        tl.write_csv(C.LONG / f"u_long_select{TAG}_tail.csv")

    for k, v in pick.items():
        print(k, v["mode"], f"train {v['train_cagr']:.3f}/{v['train_dd']:.3f}", v["w"])
    main_ = evd.filter((pl.col("slip") == 0.5) & pl.col("capital").is_in([25_000, SEL_CAP]))
    print(main_.select("label", "fold", "capital", "start", "end", "n",
                       *[pl.col(c).round(4) for c in ("cagr", "dd", "sharpe", "worst_m", "worst_day")]).sort("fold", "capital", "label"))
    # 向前滚动拼接：3 折测试段收益连乘
    wf = (main_.filter(pl.col("fold").is_in(["F1", "F2", "F3"])).group_by("label", "capital")
          .agg(wf_growth=(pl.col("ret") + 1).product(), wf_worst_dd=pl.col("dd").min()).sort("capital", "label"))
    print(wf)
    print(evd.filter(pl.col("fold") != "F1").group_by("label", "fold").agg(med_cagr=pl.col("cagr").median().round(4),
                                                                          med_dd=pl.col("dd").median().round(4),
                                                                          worst_dd=pl.col("dd").min().round(4))
          .filter(pl.col("fold").is_in(["FULL", "SEL", "HOLD6"])).sort("fold", "label"))
    print(tl.group_by("label", "wd", "drop").agg(pl.col("v").min().round(3)).sort("label", "wd", "drop"))


def main_tail():
    """只重跑账本尾部（读 long/u_long_select.json 的终选），给周一 / 周四 / 周五组在同跌 3% / 4.7% / 8% / 12% 的最坏值。"""
    pick = json.loads((C.LONG / f"u_long_select{TAG}.json").read_text(encoding="utf-8"))["pick"]
    jobs = [(f"new_{role}", (pick[f"FINAL|{role}"]["w"], pick[f"FINAL|{role}"]["mode"]), s, c) for role in ROLES for s, c in U.CONDS] \
        + [(t, t, s, c) for t in ("C80G", "B4G", "B4XG") for s, c in U.CONDS]
    with mp.get_context("spawn").Pool(4) as pool:
        tl = pl.DataFrame([r for x in pool.map(tail_job, jobs) for r in x])
    tl.write_csv(C.LONG / f"u_long_select{TAG}_tail.csv")
    pl.Config.set_tbl_rows(100)
    print(tl.group_by("label", "wd", "drop").agg(pl.col("v").min().round(3)).sort("drop")
          .pivot(on="drop", index=["label", "wd"], values="v").sort("label", "wd"))


if __name__ == "__main__":
    main_tail() if sys.argv[1:] == ["tail"] else main()     # 参数：无 = 第 1 轮；r2 / r3 = 第 2 / 3 轮；tail = 只重跑第 1 轮的账本尾部
