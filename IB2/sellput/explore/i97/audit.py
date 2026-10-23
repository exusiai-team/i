"""#97 记录 4 的只读诊断（P1、P4–P8）：IWMW 的利润按持有时段拆段、周五开仓时刻、iwm_mon1 拿全份预算、
限价没成交、容量、统计区间。全部用框架回测的成交与真实报价（minute_path / 分钟快照 / 原始 1 分钟报价），不改策略。
在 IB2/ 下运行：python -B sellput/explore/i97/audit.py [P1 P4 P5 P6 P7 P8]，输出写到 logs/audit_<项>.log。

口径说明（记录 5 里逐项写局限）：
  - 段 = 同一组价差在两个时点的中间价之差 × 张数 × 100；中间价取截至该分钟的最后一笔有效报价（最多回看 15 分钟）。
    时点：开仓成交那一分钟、每天 09:35 与 15:59、到期日最后一点用结算内在价值。
  - 逐笔：开仓成交相对中间价 + 各段 + 出场与费用 = 实际盈亏（出场与费用 = 实际盈亏 − 持有到结算的毛盈亏，
    再拆成佣金与买回效果；只持有到期的单，出场与费用必须正好等于开仓佣金，用来核对段的实现）。
  - IS / OOS 按开仓日分：开仓日 ≤ spec.IS_END 为 IS。回测从 IWM 周二到期挂牌后第一个周五起算、本金 $25k。"""
import math
import sys
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import polars as pl
from scipy import stats as sps

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))

import hive  # noqa: E402
from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.engine.market import MarketView  # noqa: E402
from scripts.evaluate.metrics import summary  # noqa: E402
from scripts.evaluate.stress import parse_legs  # noqa: E402
from scripts.plugin import registry  # noqa: E402
from scripts.plugin.greeks import black76, implied_vol  # noqa: E402
from scripts.plugin.weekday import LISTED, WeekdaySpreads  # noqa: E402
from strategy.iwmw import VARIANTS  # noqa: E402

LOGS = Path(__file__).parent / "logs"
START = LISTED[1] - timedelta(days=4)                 # 2024-04-19：第一个能开 iwm_fri2 的周五
FRI, MON = "iwm_fri2_d25_w2", "iwm_mon1_d25_w2"
OPEN_AT, LATE_AT = time(13, 30), time(15, 50)         # P4：现行开仓时刻与对照
AM, PM = time(9, 35), time(15, 59)                    # P1：每天上午的第一个点、下午的最后一个点
SEGS = {FRI: ("周五开仓→收盘", "周末跳空", "周一盘中", "周一隔夜", "周二盘中→结算"),
        MON: ("周一开仓→收盘", "周一隔夜", "周二盘中→结算")}
WINDOWS = {"IS": (START, spec.IS_END), "OOS": spec.OOS, "挂牌起": (START, spec.DATA_END)}


def seg(d: date) -> str:
    return "IS" if d <= spec.IS_END else "OOS"


def unit(pnl, risk) -> float:
    return float(pnl.sum() / risk.sum()) if len(pnl) else float("nan")


def quarter(d: date) -> str:
    return f"{d.year}Q{(d.month - 1) // 3 + 1}"


class Ctx:
    def __init__(self):
        self.st = registry.get("IWMW")
        self.m = load_market([self.st])
        self.cal = self.m.days()
        self.trading = frozenset(self.cal)
        self.res = {}

    def run(self, cap=spec.CAPITAL, window=(START, spec.DATA_END), st=None):
        st = st or self.st
        k = (st.name, cap, window)
        if k not in self.res:
            self.res[k] = backtest(st, self.m, cap, window)
        return self.res[k]

    def trades(self, cap=spec.CAPITAL):
        r = self.run(cap)
        return (r.trades.group_by("id", maintain_order=True)
                .agg(pl.col("tag").first(), pl.col("opened").first(), pl.col("closed").max(), pl.col("qty").first(),
                     pl.col("open_net").first(), pl.col("risk").first(), pl.col("pnl").sum(), pl.col("exit").last(),
                     pl.col("expiration").first(), pl.col("legs").first())
                .with_columns((pl.col("risk") * pl.col("qty")).alias("R")))

    def quote(self, legs, day: date, at: time):
        """价差（短腿 − 长腿，每股，正数 = 卖方的负债）在截至 at 的中间价，以及两腿买卖价差之和与最旧一腿的报价年龄（分钟）。
        各腿取截至 at 的最后一笔有效报价（最多回看 15 分钟）；有一腿没有就 (nan, nan, nan)。"""
        cons = [x.contract for x in legs]
        lo = (datetime.combine(day, at) - timedelta(minutes=15)).time()
        ts, b, a = self.m.minute_path(cons, day, lo, at)
        v = w = age = 0.0
        for i, x in enumerate(legs):
            ok = np.isfinite(b[i]) & np.isfinite(a[i]) & (a[i] > 0) & (a[i] >= b[i]) if len(ts) else np.array([], bool)
            if not ok.any():
                return float("nan"), float("nan"), float("nan")
            j = np.flatnonzero(ok)[-1]
            v += -x.ratio * (b[i, j] + a[i, j]) / 2
            w += a[i, j] - b[i, j]
            age = max(age, (datetime.combine(day, at) - ts[j]).total_seconds() / 60)
        return v, w, age

    def mid(self, legs, day: date, at: time) -> float:
        return self.quote(legs, day, at)[0]


def commission(qty: int, exit_: str) -> float:
    """这笔的全部佣金（美元）：开仓 2 腿；买回短腿 1 腿；整组平仓 2 腿；到期现金交割不收（spec.EXERCISE_FEE = 0）。"""
    legs = 2
    for k in exit_.split("+"):
        if k == "buyback":
            legs += 1
        elif k != "expiry":
            raise ValueError(f"unknown exit kind: {k}")
    return spec.FEE_PER_CONTRACT * legs * qty


# ---- P1：利润按持有时段拆段 ----
def decompose(c: Ctx, r: dict, am: time = AM) -> dict:
    """一笔的逐段盈亏（美元）。"""
    legs = parse_legs(r["legs"])
    d0, E = r["opened"].date(), r["expiration"]
    days = [d for d in c.cal if d0 <= d <= E]
    names = SEGS[r["tag"]]
    if len(names) != 2 * len(days) - 1:
        raise ValueError(f"{r['tag']} {d0}: {len(days)} 个交易日对不上 {len(names)} 段")
    q = r["qty"] * 100
    pts = [(d0, r["opened"].time()), (d0, PM)]
    for d in days[1:]:
        pts += [(d, am), (d, PM)]
    v = [c.mid(legs, d, at) for d, at in pts]
    S = c.m.close("IWM", E)
    ks, kl = legs[0].contract.strike, legs[1].contract.strike
    intrinsic = max(ks - S, 0) - max(kl - S, 0)
    v[-1] = intrinsic                                    # 到期日：盘中段算到收盘结算的内在价值
    credit = -r["open_net"]
    row = {"开仓成交相对中间价": (credit - v[0]) * q}      # 成交价相对开仓那一分钟中间价多收（+）/ 少收（−）
    for n, a, b in zip(names, v[:-1], v[1:]):
        row[n] = -(b - a) * q if np.isfinite(a) and np.isfinite(b) else float("nan")
    fee = commission(r["qty"], r["exit"])
    exit_fee = r["pnl"] - (credit - intrinsic) * q       # 实际盈亏 − 持有到结算的毛盈亏 = 买回效果 − 佣金
    row["出场与费用"], row["其中佣金"], row["其中买回效果"] = exit_fee, -fee, exit_fee + fee
    return row


def p1(c: Ctx, out):
    t = c.trades()
    rows = []
    for r in t.iter_rows(named=True):
        d0 = r["opened"].date()
        row = dict(id=r["id"], tag=r["tag"], d0=d0, seg=seg(d0), R=r["R"], pnl=r["pnl"], q=r["qty"], exit=r["exit"])
        row |= decompose(c, r)
        rows.append(row)
    df = pl.DataFrame(rows)
    out(f"P1 逐笔拆段（{df.height} 笔；中间价口径，单位 $；单位风险收益 = Σ / Σ(每组最大亏损 × 张数)）")

    # 核对：逐笔各段加总 = 实际盈亏；只持有到期的单，出场与费用 = −开仓佣金
    parts = ["开仓成交相对中间价", "出场与费用"]
    err, err_exp = 0.0, 0.0
    for r in df.iter_rows(named=True):
        s = sum(r[k] for k in parts + list(SEGS[r["tag"]]))
        err = max(err, abs(s - r["pnl"]))
        if r["exit"] == "expiry":
            err_exp = max(err_exp, abs(r["出场与费用"] - r["其中佣金"]))
    n_exp = df.filter(pl.col("exit") == "expiry").height
    out(f"核对：逐笔 开仓成交相对中间价 + 各段 + 出场与费用 − 实际盈亏 的最大绝对误差 ${err:.2e}（{df.height} 笔，缺值 "
        f"{sum(int(any(not math.isfinite(r[k]) for k in SEGS[r['tag']])) for r in df.iter_rows(named=True))} 笔）；"
        f"只持有到期的 {n_exp} 笔，出场与费用 − (−佣金) 的最大绝对误差 ${err_exp:.2e}")

    for tag in (FRI, MON):
        for s in ("IS", "OOS"):
            x = df.filter((pl.col("tag") == tag) & (pl.col("seg") == s))
            R, P = x["R"].sum(), x["pnl"].sum()
            out(f"\n{tag} {s}：{x.height} 笔，盈亏 ${P:,.0f}，Σ风险 ${R:,.0f}，单位风险收益 {P / R:.2%}")
            out(f"  {'段':16s} {'合计 $':>10s} {'单位风险':>8s} {'占盈亏':>7s} {'中位/单 $':>10s} {'为正的比例':>9s} 缺")
            if tag == FRI:
                x = x.with_columns((pl.col("周末跳空") + pl.col("周一盘中")).alias("小计：周五收盘→周一收盘"))
            for k in ("开仓成交相对中间价", *SEGS[tag], *(["小计：周五收盘→周一收盘"] if tag == FRI else []), "出场与费用", "其中佣金", "其中买回效果"):
                col = x[k].drop_nans().drop_nulls()
                label = ("  " + k) if k.startswith(("其中", "小计")) else k
                out(f"  {label:16s} ${col.sum():>9,.0f} {col.sum() / R:>8.2%} {col.sum() / P:>7.0%}"
                    f" {col.median():>10,.0f} {(col > 0).mean():>9.0%} {x.height - col.len()}")
            xs = x.with_columns((pl.col("pnl") / pl.col("R")).alias("u")).sort("u")
            w = xs.head(3)
            out(f"  最差 3 笔（按单位风险收益）：{', '.join(f'{d} {u:+.1%}' for d, u in zip(w['d0'], w['u']))}"
                f"（合计 ${w['pnl'].sum():,.0f}）；去掉后单位风险收益 {unit(xs['pnl'][3:], xs['R'][3:]):.2%}")

    # 09:35 中间价是否合理：开盘头几分钟价差宽、报价陈旧会让"周末跳空"与"周一盘中"之间串账（两段合计不变）
    out("\n09:35 中间价的合理性：")
    qs = {at: [] for at in (AM, time(10, 0), PM)}
    for r in t.iter_rows(named=True):
        legs = parse_legs(r["legs"])
        d0, E = r["opened"].date(), r["expiration"]
        for d in [d for d in c.cal if d0 < d <= E]:
            for at in qs:
                qs[at].append(c.quote(legs, d, at)[1:])
    for at, v in qs.items():
        a = np.array(v)
        out(f"  {at:%H:%M} 两腿买卖价差之和：中位 ${np.nanmedian(a[:, 0]):.3f}、90 分位 ${np.nanpercentile(a[:, 0], 90):.3f}；"
            f"最旧一腿的报价年龄 最大 {np.nanmax(a[:, 1]):.0f} 分钟，缺值 {int(np.isnan(a[:, 0]).sum())} / {len(a)}")
    out("  把上午的点从 09:35 换成 10:00（只挪 周末跳空 与 周一盘中 的分界，两段合计不变；10:00 有经济数据发布，价差反而更宽）：")
    alt = []
    for r in t.filter(pl.col("tag") == FRI).iter_rows(named=True):
        z = decompose(c, r, time(10, 0))
        alt.append(dict(seg=seg(r["opened"].date()), 跳空=z["周末跳空"], 盘中=z["周一盘中"], 隔夜=z["周一隔夜"], 周二=z["周二盘中→结算"]))
    alt = pl.DataFrame(alt)
    for s in ("IS", "OOS"):
        a, b = df.filter((pl.col("tag") == FRI) & (pl.col("seg") == s)), alt.filter(pl.col("seg") == s)
        out(f"  {FRI} {s}  09:35：周末跳空 ${a['周末跳空'].sum():,.0f} + 周一盘中 ${a['周一盘中'].sum():,.0f} = ${a['周末跳空'].sum() + a['周一盘中'].sum():,.0f}"
            f"；10:00：周末跳空 ${b['跳空'].sum():,.0f} + 周一盘中 ${b['盘中'].sum():,.0f} = ${b['跳空'].sum() + b['盘中'].sum():,.0f}"
            f"；周一隔夜 ${a['周一隔夜'].sum():,.0f} → ${b['隔夜'].sum():,.0f}，周二盘中 ${a['周二盘中→结算'].sum():,.0f} → ${b['周二'].sum():,.0f}")

    # 按季度的走势
    out("\n按季度的单位风险收益（Σ盈亏 / Σ风险；n = 笔数）：")
    d = df.with_columns(pl.col("d0").map_elements(quarter, return_dtype=pl.String).alias("q"))
    qs_ = sorted(d["q"].unique().to_list())
    tab = {}
    for q in qs_:
        out_row = []
        for tag in (FRI, MON, None):
            x = d.filter((pl.col("q") == q) & ((pl.col("tag") == tag) if tag else pl.lit(True)))
            out_row.append(f"{'合计' if tag is None else tag[:8]} n={x.height:2d} {unit(x['pnl'], x['R']):>7.2%} ${x['pnl'].sum():>9,.0f}")
            tab[(q, tag)] = unit(x["pnl"], x["R"])
        out(f"  {q} ({seg(date(int(q[:4]), 3 * (int(q[-1]) - 1) + 1, 1))[:3]}) " + "   ".join(out_row))
    out("  注：2025Q3 跨 IS / OOS 分界（2025-09-24），2026Q3 只到 2026-09-18 的周五。")
    out("\n衰减检验（按笔，单位风险收益 = 盈亏 / 风险；t 都是朴素 t，笔与笔当作独立）：")
    for tag in (FRI, MON):
        x = d.filter(pl.col("tag") == tag).sort("d0")
        u = (x["pnl"] / x["R"]).to_numpy()
        yrs = np.array([(a - START).days / 365.25 for a in x["d0"]])
        lr = sps.linregress(yrs, u)
        isu, oos = u[(x["seg"] == "IS").to_numpy()], u[(x["seg"] == "OOS").to_numpy()]
        wt = sps.ttest_ind(isu, oos, equal_var=False)
        qq = [tab[(q, tag)] for q in qs_ if not math.isnan(tab[(q, tag)])]
        rho = sps.spearmanr(range(len(qq)), qq)
        out(f"  {tag}：IS 每笔均值 {isu.mean():+.2%}（n={len(isu)}）→ OOS {oos.mean():+.2%}（n={len(oos)}），Welch t = {wt.statistic:+.2f}，p = {wt.pvalue:.2f}；"
            f"按笔对时间回归 斜率 {lr.slope:+.2%} / 年（t = {lr.slope / lr.stderr:+.2f}）；季度序列与季序号的 Spearman ρ = {rho.statistic:+.2f}（p = {rho.pvalue:.2f}，{len(qq)} 季）")
    df.drop("exit").write_parquet(LOGS / "p1_segments.parquet")
    return df


# ---- P4：周五开仓时刻 13:30 对 15:50 ----
def afternoon(c: Ctx, d0: date, E: date, legs, credit: float) -> dict | None:
    """同一组价差（短腿 + 长腿）从 13:30 到 15:50 的卖方损益分解，全部 ÷ 每股最大亏损（宽度 − credit）。算不出为 None。"""
    prev = c.cal[c.cal.index(d0) - 1]
    g = {}
    for at in (OPEN_AT, LATE_AT):
        v = MarketView(c.m, datetime.combine(d0, at))
        gr = c.st._greeks(v, "IWM", E, at, prev)
        if gr is None or isinstance(gr, str):
            return None
        K, b, a, dl, F = gr
        ix = [np.flatnonzero(K == x.contract.strike) for x in legs]
        if any(len(i) == 0 for i in ix):
            return None
        ix = [i[-1] for i in ix]
        V = sum(-x.ratio * (b[i] + a[i]) / 2 for x, i in zip(legs, ix))
        D = sum(-x.ratio * dl[i] for x, i in zip(legs, ix))              # 价差（卖方负债）对远期的 Δ
        half = sum((a[i] - b[i]) / 2 for i in ix)                        # 按对手价成交比按中间价少收的（每股）
        # 同一时刻按同样的规则重新选腿：Δ0.25、宽 2% 的权利金厚度（对手价 / 宽度）
        pick = c.st._pick(v, "IWM", E, 0.25, 0.02, at, prev)
        cw = -pick[1] / abs(pick[0][0].contract.strike - pick[0][1].contract.strike) if pick and not isinstance(pick, str) else float("nan")
        T = max((datetime.combine(E, spec.MARKET_CLOSE) - v.now).total_seconds(), 60) / 86400 / 365
        g[at] = dict(V=V, D=D, F=F, cw=cw, T=T, df=math.exp(-c.st._rate(v, prev) * T), half=half,
                     K=np.array([K[i] for i in ix], float), mid=np.array([(b[i] + a[i]) / 2 for i in ix]))
    x0, x1 = g[OPEN_AT], g[LATE_AT]
    # 同一 IV 的全估值：各腿用 13:30 中间价反解的 IV，换成 15:50 的远期与剩余时间重新定价（Black-76，含 Δ、Γ、时间价值）
    iv0 = implied_vol(x0["mid"] / x0["df"], x0["F"], x0["K"], x0["T"], False)
    p1m = x1["df"] * black76(x1["F"], x0["K"], x1["T"], iv0, False)
    V1m = float(sum(-x.ratio * pv for x, pv in zip(legs, p1m)))
    ml = abs(legs[0].contract.strike - legs[1].contract.strike) - credit
    dV, dF = x1["V"] - x0["V"], x1["F"] - x0["F"]
    out = dict(hold=-dV / ml, delta=-x0["D"] * dF / ml, resid=-(dV - x0["D"] * dF) / ml, model=-(V1m - x0["V"]) / ml,
               ivchg=-(x1["V"] - V1m) / ml, dF=x1["F"] / x0["F"] - 1, cw0=x0["cw"], cw1=x1["cw"],
               half0=x0["half"] / ml, half1=x1["half"] / ml, iv0=float(np.mean(iv0)))
    out["gt"] = out["model"] - out["delta"]
    return out


def p4(c: Ctx, out):
    t = c.trades().filter(pl.col("tag") == FRI)
    rows = []
    for r in t.iter_rows(named=True):
        d0 = r["opened"].date()
        z = afternoon(c, d0, r["expiration"], parse_legs(r["legs"]), -r["open_net"])
        if z is not None:
            rows.append(dict(d0=d0, seg=seg(d0), late=r["opened"].time() > OPEN_AT, **z))
    df = pl.DataFrame(rows)
    out(f"P4 iwm_fri2：同一价差 13:30 → 15:50（中间价），÷ 每股最大亏损（{df.height} 笔；其中 {int(df['late'].sum())} 笔实际成交晚于 13:30，仍按 13:30 的中间价比）")
    out("  卖方损益分解：总 = Δ 项（−13:30 的 Δ × 远期变动）+ 残差；残差 = Γ·时间价值（同一 IV 的全估值减 Δ 项）+ IV 变动（实际 − 同 IV 全估值）")
    out("  残差 > 0：下午这段卖方在吃时间价值或 IV 回落（早开多吃）；残差 < 0：溢价在下午变厚（晚开更好）。")
    out("  注：Δ 项只用 13:30 的 Δ，没有 Γ；只扣 Δ 的残差因此含 Γ 的二阶项（下午的 |ΔF|² 对卖方永远是负的），")
    out("  同 IV 全估值把 Γ 和时间价值一起放进「Γ·时间价值」一行，「IV 变动」才是溢价本身有没有变厚 / 变薄。")

    def show(x, ind="    "):
        out(f"{ind}远期 13:30→15:50 的变动：均值 {x['dF'].mean():+.3%}，标准差 {x['dF'].std():.3%}；13:30 两腿 IV 均值 {x['iv0'].mean():.1%}")
        for k, name in (("hold", "总"), ("delta", "Δ 项"), ("resid", "残差"), ("gt", "  其中 Γ·时间价值（同 IV 全估值）"), ("ivchg", "  其中 IV 变动")):
            a = x[k].to_numpy()
            out(f"{ind}{name:26s} 均值 {a.mean():+.3%}  中位 {np.median(a):+.3%}  标准差 {a.std(ddof=1):.3%}  t = {a.mean() / a.std(ddof=1) * math.sqrt(len(a)):+.2f}  为正的比例 {(a > 0).mean():.0%}")
        out(f"{ind}重新选腿的权利金厚度（对手价 / 宽度）中位：13:30 {x['cw0'].median():.3f}，15:50 {x['cw1'].median():.3f}（配对差中位 {(x['cw1'] - x['cw0']).median():+.4f}）")
        out(f"{ind}同一组价差按对手价成交比中间价少收（÷ 每股最大亏损）中位：13:30 {x['half0'].median():.2%}，15:50 {x['half1'].median():.2%}")
    for s in ("IS", "OOS"):
        out(f"\n  {s}（{df.filter(pl.col('seg') == s).height} 笔）：")
        show(df.filter(pl.col("seg") == s))

    # 对照：看下午 IV 回落是不是周五 → 周二特有的
    out("\n  对照：周中同规则（Δ 0.25、宽 2%）的价差 13:30 → 15:50，周一 → 周三、周三 → 周五（都隔 2 个交易日、中间没有周末），只用 VIX ≤ 30 的门槛、credit 取对手价")
    ctl = []
    for i, d0 in enumerate(c.cal):
        if d0 < START or d0.weekday() not in (0, 2) or i + 2 >= len(c.cal):
            continue
        E = c.cal[i + 2]
        if (E - d0).days != 2:
            continue
        prev = c.cal[i - 1]
        vix = c.m.close("^VIX", prev)
        if vix is None or vix > 30:
            continue
        pick = c.st._pick(MarketView(c.m, datetime.combine(d0, OPEN_AT)), "IWM", E, 0.25, 0.02, OPEN_AT, prev)
        if pick is None or isinstance(pick, str):
            continue
        z = afternoon(c, d0, E, pick[0], -pick[1])
        if z is not None:
            ctl.append(dict(d0=d0, seg=seg(d0), wd=d0.weekday(), **z))
    ctl = pl.DataFrame(ctl)
    for wd, nm in ((0, "周一 → 周三"), (2, "周三 → 周五")):
        for s in ("IS", "OOS"):
            x = ctl.filter((pl.col("wd") == wd) & (pl.col("seg") == s))
            out(f"    {nm} {s}（{x.height} 笔）：残差 {x['resid'].mean():+.3%}（t = {x['resid'].mean() / x['resid'].std(ddof=1) * math.sqrt(x.height):+.2f}），"
                f"其中 Γ·时间价值 {x['gt'].mean():+.3%}、IV 变动 {x['ivchg'].mean():+.3%}（t = {x['ivchg'].mean() / x['ivchg'].std(ddof=1) * math.sqrt(x.height):+.2f}，为正 {(x['ivchg'] > 0).mean():.0%}）；"
                f"对手价少收 13:30 {x['half0'].median():.2%} → 15:50 {x['half1'].median():.2%}")
    df.drop("late").write_parquet(LOGS / "p4_entry_time.parquet")
    return df


# ---- P5：iwm_mon1 在周末没有 iwm_fri2 时 ----
def why_alone(c: Ctx, d0: date, unfilled: set) -> str:
    """周一开 iwm_mon1 时周末没有 iwm_fri2 的原因：上一个周五休市 / 限价没成交（半天市另标）/ 门槛（前一交易日收盘的 VIX / VIX3M ≥ 1 或 VIX > 30）。"""
    fri = d0 - timedelta(days=3)
    if fri not in c.trading:
        return "周五休市"
    if fri in unfilled:
        return "限价没成交（半天市）" if fri.month == 11 and fri.day >= 25 else "限价没成交"
    prev = c.cal[c.cal.index(fri) - 1]
    vix, v3 = c.m.close("^VIX", prev), c.m.close("^VIX3M", prev)
    if vix > 30:
        return "VIX > 30"
    if vix / v3 >= 1:
        return "VIX / VIX3M ≥ 1"
    return "其它"


def p5(c: Ctx, out):
    r = c.run()
    t = c.trades()
    eq = dict(zip(r.equity["date"].to_list(), [spec.CAPITAL] + r.equity["equity"].to_list()[:-1]))     # 上一交易日收盘权益
    fri = t.filter(pl.col("tag") == FRI)
    unfilled = {e.date() for e in r.events.filter((pl.col("kind") == "limit_unfilled") & (pl.col("tag") == FRI))["at"].to_list()}
    rows = []
    for x in t.filter(pl.col("tag") == MON).iter_rows(named=True):
        d0 = x["opened"].date()
        alone = fri.filter((pl.col("opened") < x["opened"]) & (pl.col("closed") > x["opened"])).height == 0
        has_fri = (d0 - timedelta(days=3)) in set(fri["opened"].dt.date().to_list())
        assert alone != has_fri, f"{d0}：按在场判定与按上一个周五是否开过 fri2 判定不一致"
        rows.append(dict(d0=d0, seg=seg(d0), alone=alone, why=why_alone(c, d0, unfilled) if alone else "", pnl=x["pnl"], R=x["R"],
                         share=x["R"] / eq[d0], ret=x["pnl"] / eq[d0], u=x["pnl"] / x["R"], exit=x["exit"], qty=x["qty"]))
    df = pl.DataFrame(rows)
    out("P5 iwm_mon1：周末有没有 iwm_fri2 在场（alone = 周一开仓时没有，拿到整份周一预算）")
    out("  alone 的判定 = 周一开仓时没有 iwm_fri2 在场；核对过它与「上一个周五（周一 − 3 天）没开过 iwm_fri2」逐笔一致。")
    for s in ("IS", "OOS", None):
        for al in (False, True):
            x = df.filter((pl.col("alone") == al) & ((pl.col("seg") == s) if s else pl.lit(True)))
            if not x.height:
                continue
            u = x["u"].to_numpy()
            out(f"  {s or '合计':4s} alone={al!s:5s} n={x.height:3d}  单位风险收益 {unit(x['pnl'], x['R']):+.2%}（按笔均值 {u.mean():+.2%}）"
                f"  中位每单风险占权益 {x['share'].median():.1%}  胜率 {(x['pnl'] > 0).mean():.0%}"
                f"  最差一笔占权益 {x['ret'].min():+.2%}  合计 ${x['pnl'].sum():,.0f}")
    a, b = df.filter(pl.col("alone"))["u"].to_numpy(), df.filter(~pl.col("alone"))["u"].to_numpy()
    wt = sps.ttest_ind(a, b, equal_var=False)
    mw = sps.mannwhitneyu(a, b)
    out(f"  合计 alone（n={len(a)}）对平常（n={len(b)}）每笔单位风险收益：{a.mean():+.2%} 对 {b.mean():+.2%}，Welch t = {wt.statistic:+.2f}（p = {wt.pvalue:.2f}），Mann-Whitney p = {mw.pvalue:.2f}")
    for s in ("IS", "OOS"):
        a_, b_ = (df.filter((pl.col("seg") == s) & (pl.col("alone") == z))["u"].to_numpy() for z in (True, False))
        wt = sps.ttest_ind(a_, b_, equal_var=False)
        out(f"  {s}：alone（n={len(a_)}）对平常（n={len(b_)}）每笔单位风险收益 {a_.mean():+.2%} 对 {b_.mean():+.2%}，Welch t = {wt.statistic:+.2f}（p = {wt.pvalue:.2f}）")
    out("\n  alone 的原因（决定它是不是和平常可比：门槛类都发生在 VIX / VIX3M 倒挂的压力期，休市与没成交类和行情状态无关）：")
    for why, x in df.filter(pl.col("alone")).group_by("why", maintain_order=True):
        why = why[0]
        out(f"    {why:14s} n={x.height:2d}（IS {x.filter(pl.col('seg') == 'IS').height}、OOS {x.filter(pl.col('seg') == 'OOS').height}）"
            f" 单位风险收益 {unit(x['pnl'], x['R']):+.2%}  胜率 {(x['pnl'] > 0).mean():.0%}  最差一笔占权益 {x['ret'].min():+.2%}  合计 ${x['pnl'].sum():,.0f}")
    gate = df.filter(pl.col("alone") & pl.col("why").str.starts_with("VIX"))
    other = df.filter(pl.col("alone") & ~pl.col("why").str.starts_with("VIX"))
    out(f"  门槛类 {gate.height} 笔 {unit(gate['pnl'], gate['R']):+.2%}；休市与没成交类 {other.height} 笔 {unit(other['pnl'], other['R']):+.2%}；平常 {df.filter(~pl.col('alone')).height} 笔 {unit(df.filter(~pl.col('alone'))['pnl'], df.filter(~pl.col('alone'))['R']):+.2%}")
    out("\n  alone 的各笔：")
    for x in df.filter(pl.col("alone")).sort("d0").iter_rows(named=True):
        out(f"    {x['d0']} {x['seg']:3s} {x['why']:14s} {x['qty']:3d} 张 风险占权益 {x['share']:.1%}  盈亏占权益 {x['ret']:+.2%}  单位风险 {x['u']:+.1%}  {x['exit']}")
    w = df.sort("ret").row(0, named=True)
    wd = w["d0"]
    prev = c.cal[c.cal.index(wd) - 1]
    nxt = c.cal[c.cal.index(wd) + 1]
    out(f"\n  最差一笔 {wd}（{w['why']}）：IWM 收盘 {prev} {c.m.close('IWM', prev):.2f} → {wd} {c.m.close('IWM', wd):.2f} → {nxt} {c.m.close('IWM', nxt):.2f}"
        f"（周一 {c.m.close('IWM', wd) / c.m.close('IWM', prev) - 1:+.2%}，周二 {c.m.close('IWM', nxt) / c.m.close('IWM', wd) - 1:+.2%}）；"
        f"{w['qty']} 张，风险占权益 {w['share']:.1%}，盈亏占权益 {w['ret']:+.2%}，出场 {w['exit']}。上一个周五 {wd - timedelta(days=3)} "
        f"{'休市' if (wd - timedelta(days=3)) not in c.trading else '开市'}，所以周末没有 iwm_fri2，周一的预算全给了 iwm_mon1。")
    df.drop("exit").write_parquet(LOGS / "p5_mon1_alone.parquet")
    return df


# ---- P6：限价没成交 ----
def p6(c: Ctx, out):
    r = c.run()
    ev = r.events.filter(pl.col("tag").is_in([FRI, MON]))
    out("P6 事件（限价没成交、没报价等）：")
    for e in ev.sort("at").iter_rows(named=True):
        out(f"  {e['at']} {e['kind']:15s} {e['tag']} {e['detail']}  [{seg(e['at'].date())}]")
    tier = VARIANTS["IWMW"]
    chase = type("IWMWC", (WeekdaySpreads,), {"VARIANTS": {"IWMW+chase": replace(tier, entry=(0.5, True))}})()
    rc = c.run(st=chase)
    days = {e.date() for e in ev.filter(pl.col("kind") == "limit_unfilled")["at"].to_list()}
    tc = rc.trades.filter(pl.col("opened").dt.date().is_in(list(days))).sort("opened")
    out("  反事实：没成交就在 14:00 按对手价补单（Tier.entry = (0.5, True)），这些天补到的单（账户路径与 IWMW 不同，张数随之不同）：")
    for x in tc.iter_rows(named=True):
        out(f"    {x['opened']} {x['tag']} {x['qty']:3d} 张  盈亏 ${x['pnl']:>8,.0f}  单位风险 {x['pnl'] / (x['risk'] * x['qty']):+.2%}  {x['exit']}  [{seg(x['opened'].date())}]")
    R = (tc["risk"] * tc["qty"]).sum()
    out(f"  补到的 {tc.height} 笔合计 ${tc['pnl'].sum():,.0f}，单位风险收益 {tc['pnl'].sum() / R:+.2%}（IWMW 全部 {FRI} 同期为 "
        f"{unit(c.trades().filter(pl.col('tag') == FRI)['pnl'], c.trades().filter(pl.col('tag') == FRI)['R']):+.2%}）；"
        f"赢 {int((tc['pnl'] > 0).sum())} 笔、亏 {int((tc['pnl'] <= 0).sum())} 笔")
    out("  整段（本金都从 $25k 起；年化 / 回撤 / Calmar）：")
    for name, w in WINDOWS.items():
        s0, s1 = summary(c.run(window=w)), summary(c.run(st=chase, window=w))
        out(f"    {name:3s}  IWMW {s0['cagr']:.1%} / {s0['maxdd']:.1%} / {s0['calmar']:.2f}；补单 {s1['cagr']:.1%} / {s1['maxdd']:.1%} / {s1['calmar']:.2f}（只报不判）")


# ---- P7：容量 ----
def p7(c: Ctx, out):
    out("P7 每笔张数 ÷ 开仓那一分钟的盘口量（最优一档：卖短腿看 bid_size、买长腿看 ask_size，取两腿较小的那个；不是深度）")
    out("   另报 张数 ÷ 开仓当天该腿的全天总成交量（EOD volume，取两腿较小的那个）")
    for cap in (spec.CAPITAL, spec.CAPITAL_BIG):
        t = c.trades(cap)
        rows = []
        for r in t.iter_rows(named=True):
            legs = parse_legs(r["legs"])
            at = r["opened"]
            q1 = hive.dirs("option_quote_1m", "IWM", a=at.date(), b=at.date())
            fs = sorted(f for d in q1 for f in d.glob(f"IWM_quote_1m_0930-1600_dte10_{at:%Y%m}*.parquet"))
            es = sorted(f for d in hive.dirs("option_eod", "IWM", a=at.date(), b=at.date()) for f in d.glob(f"IWM_eod_dte*_{at:%Y%m}.parquet"))
            if not fs:
                continue
            exp, ks = f"{r['expiration']:%Y-%m-%d}", [x.contract.strike for x in legs]
            ts = datetime(at.year, at.month, at.day, at.hour, at.minute)
            q = (pl.scan_parquet(fs).filter(pl.col("timestamp").dt.replace_time_zone(None).dt.truncate("1m") == ts)
                 .filter((pl.col("right") == "PUT") & (pl.col("expiration") == exp) & pl.col("strike").is_in(ks))
                 .select("strike", "bid_size", "ask_size").collect())
            vol = (pl.scan_parquet(es).filter((pl.col("created").dt.date() == at.date()) & (pl.col("right") == "PUT")
                                              & (pl.col("expiration") == exp) & pl.col("strike").is_in(ks))
                   .select("strike", "volume").collect()) if es else pl.DataFrame()
            sz, vv = [], []
            for x in legs:
                y = q.filter(pl.col("strike") == x.contract.strike)
                if y.height:
                    sz.append(int(y["bid_size" if x.ratio < 0 else "ask_size"][-1]))
                y = vol.filter(pl.col("strike") == x.contract.strike) if vol.height else vol
                if y.height:
                    vv.append(int(y["volume"][-1]))
            if len(sz) == 2:
                rows.append(dict(tag=r["tag"], d0=at.date(), qty=r["qty"], size=min(sz), ratio=r["qty"] / max(min(sz), 1),
                                 vol=min(vv) if len(vv) == 2 else None, vratio=r["qty"] / max(min(vv), 1) if len(vv) == 2 else None))
        df = pl.DataFrame(rows)
        out(f"\n  本金 ${cap:,.0f}：{df.height} / {t.height} 笔对上了盘口，张数中位 {df['qty'].median():.0f}、最大 {df['qty'].max()}；"
            f"盘口量中位 {df['size'].median():.0f}；张数 / 盘口量 中位 {df['ratio'].median():.1f}、"
            f"90 分位 {df['ratio'].quantile(0.9):.1f}、超过 1 倍的 {(df['ratio'] > 1).mean():.0%}、超过 3 倍的 {(df['ratio'] > 3).mean():.0%}")
        v = df.drop_nulls("vratio")
        out(f"    当天总成交量：{v.height} 笔有数据，中位 {v['vol'].median():.0f}；张数 / 全天成交量 中位 {v['vratio'].median():.2f}、"
            f"90 分位 {v['vratio'].quantile(0.9):.2f}、超过 25% 的 {(v['vratio'] > 0.25).mean():.0%}、超过 100% 的 {(v['vratio'] > 1).mean():.0%}")
        for tag in (FRI, MON):
            x = df.filter(pl.col("tag") == tag).drop_nulls("vratio")
            out(f"    {tag}：张数中位 {x['qty'].median():.0f}，盘口量中位 {x['size'].median():.0f}，比值中位 {x['ratio'].median():.1f}、超过 1 倍的 {(x['ratio'] > 1).mean():.0%}；"
                f"全天成交量中位 {x['vol'].median():.0f}，张数 / 全天成交量 中位 {x['vratio'].median():.2f}")
        for s in ("IS", "OOS"):
            x = df.filter(pl.col("d0").map_elements(seg, return_dtype=pl.String) == s)
            out(f"    {s}：{x.height} 笔，张数 / 盘口量 中位 {x['ratio'].median():.1f}、超过 1 倍的 {(x['ratio'] > 1).mean():.0%}")
        df.write_parquet(LOGS / f"p7_capacity_{cap}.parquet")


# ---- P8：统计区间 ----
def p8(c: Ctx, out):
    def block_stats(rr, yrs):
        p = np.cumprod(rr)
        cagr = p[-1] ** (1 / yrs) - 1
        pp = np.concatenate([[1], p])
        dd = float(np.min(pp / np.maximum.accumulate(pp) - 1))
        return cagr, dd, cagr / -dd if dd < 0 else float("inf")

    B = spec.BOOT_BLOCK
    out(f"P8 按周循环分块自助抽样（块长 {B} 周，{spec.BOOT_N} 次，种子 {spec.SEED}）；各段都从 $25k 起，周 = ISO 周，周内逐日收益连乘")
    for name, win in WINDOWS.items():
        eq = c.run(window=win).equity
        v = np.concatenate([[spec.CAPITAL], eq["equity"].to_numpy()])
        d = v[1:] / v[:-1]
        wk = eq["date"].dt.strftime("%G-%V").to_list()
        weeks = list(dict.fromkeys(wk))
        first = {w: eq["date"][wk.index(w)] for w in weeks}
        blocks = [d[[w == x for w in wk]] for x in weeks]
        yrs = ((eq["date"][-1] - eq["date"][0]).days + 1) / spec.YEAR_DAYS
        rng = np.random.default_rng(spec.SEED)
        nb = len(blocks)
        res = []
        for _ in range(spec.BOOT_N):
            idx = []
            while len(idx) < nb:
                s = int(rng.integers(0, nb))
                idx += [(s + i) % nb for i in range(B)]
            res.append(block_stats(np.concatenate([blocks[i] for i in idx[:nb]]), yrs))
        a = np.array(res)
        base = block_stats(d, yrs)
        out(f"\n  {name}（{eq['date'][0]} → {eq['date'][-1]}，{nb} 周）原样：年化 {base[0]:.1%} / 回撤 {base[1]:.1%} / Calmar {base[2]:.2f}")
        for i, n in enumerate(("年化", "回撤", "Calmar")):
            lo, mid, hi = np.quantile(a[:, i], [0.05, 0.5, 0.95])
            fmt = (lambda z: f"{z:.1%}") if i < 2 else (lambda z: f"{z:.1f}")
            out(f"    {n}：90% 区间 [{fmt(lo)}, {fmt(hi)}]  中位 {fmt(mid)}")
        wret = np.array([np.prod(b) - 1 for b in blocks])
        order = np.argsort(-wret)
        for k in (1, 5):
            rr = d.copy()
            for i in order[:k]:
                rr[[w == weeks[i] for w in wk]] = 1.0
            s = block_stats(rr, yrs)
            out(f"    去掉最好的 {k} 周（该周收益记 0）：年化 {s[0]:.1%} / 回撤 {s[1]:.1%} / Calmar {s[2]:.2f}"
                f"（{', '.join(f'{first[weeks[i]]}{wret[i]:+.1%}' for i in order[:k])}）")
        if name == "挂牌起":
            out(f"    周收益：为正的 {int((wret > 0).sum())} 周、为负的 {int((wret < 0).sum())} 周（其余持平）、最差一周 {wret.min():+.1%}")


def main():
    want = sys.argv[1:] or ["P1", "P4", "P5", "P6", "P7", "P8"]
    LOGS.mkdir(exist_ok=True)
    c = Ctx()
    for p in want:
        f = (LOGS / f"audit_{p}.log").open("w", encoding="utf-8")

        def out(s, f=f):
            print(s, flush=True)
            f.write(s + "\n")
        {"P1": p1, "P4": p4, "P5": p5, "P6": p6, "P7": p7, "P8": p8}[p](c, out)
        f.close()


if __name__ == "__main__":
    main()
