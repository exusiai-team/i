"""#97 第 6 轮（记录 12 立项）：找能挡住 2022-06-10 那个周末的周五门槛，并按"c 的压力测试"口径比较。
样本 = IWMW + 替身流（记录 8：周二到期挂牌前 iwm_fri2 改开 iwm_fri1，周五 → 周一），2021-10-18 → DATA_END，c = 0.5，$25k。
三步，在 IB2/ 下运行：
  python -B sellput/explore/i97/gates.py data     跑"现行门槛"与"去掉现行门槛"两份，拼出每个周五的特征表（logs/gates_universe.parquet）
  python -B sellput/explore/i97/gates.py scan     单因子 + 过关因子两两组合扫描，按记录 12 的判定输出（logs/gates_scan.log）
  python -B sellput/explore/i97/gates.py verify   过关候选用框架实跑 c 扫描（logs/gates_verify.log）
特征只用周五 13:30 前已知的信息：前一交易日收盘的日线量、周五 13:30 的 IWM 链（平价远期、ATM / 25Δ put 的 IV）、事件日历。"""
import math
import sys
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))

from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.engine.market import MarketView  # noqa: E402
from scripts.plugin import weekday as wk  # noqa: E402
from scripts.plugin.greeks import implied_vol  # noqa: E402
from scripts.plugin.weekday import LISTED, WeekdaySpreads  # noqa: E402
from strategy.iwmw import VARIANTS  # noqa: E402

LOGS = Path(__file__).parent / "logs"
UNIV = LOGS / "gates_universe.parquet"
START = LISTED[1] - timedelta(days=4)                    # 2024-04-19：IWM 周二到期挂牌后的第一个周五
PRE = (LISTED[0], START - timedelta(days=1))             # 替身段
ALT = {"iwm_fri2_d25_w2": "iwm_fri1_d25_w2"}
FRI = ("iwm_fri2_d25_w2", "iwm_fri1_d25_w2")
BIG = date(2022, 6, 10)
AT = time(13, 30)


class Gated(WeekdaySpreads):
    """周五开的流按 SKIP（周五日期集合）不开；SKIP 由各候选门槛的规则算出，其余照 IWMW。"""
    SKIP: dict = {}
    FRI_FREE: frozenset = frozenset()                   # 这些档的周五流不查现行门槛（VIX、FOMC；VIX / VIX3M 由 Tier.ts 关），周一流照查
    VARIANTS = {"now": replace(VARIANTS["IWMW"], alt=ALT), "none": replace(VARIANTS["IWMW"], alt=ALT, ts=False)}

    def _open(self, bt, s, at, sym=None, weight=None):
        if s.weekday == 4 and bt.now.date() in self.SKIP.get(self.name, ()):
            return
        if s.weekday == 4 and self.name in self.FRI_FREE:
            return no_gates(lambda: super(Gated, self)._open(bt, s, at, sym, weight))
        return super()._open(bt, s, at, sym, weight)


def no_gates(run):
    """去掉现行三道门槛跑一份：VIX ≤ 30、FOMC 两项改模块常量，VIX / VIX3M 由 Tier.ts = False 关掉。"""
    vmax, fomc = wk.VIX_MAX, wk._FOMC_SORTED
    wk.VIX_MAX, wk._FOMC_SORTED = 1e9, []
    try:
        return run()
    finally:
        wk.VIX_MAX, wk._FOMC_SORTED = vmax, fomc


def trades_of(r) -> pl.DataFrame:
    """每笔（按 id 合并部分平仓）：开仓日、到期日、盈亏 ÷ 开仓前一交易日收盘权益（contrib）、单位风险收益 u。"""
    dates = r.equity["date"].to_list()
    eq = dict(zip(dates, [float(r.capital)] + [float(x) for x in r.equity["equity"].to_list()[:-1]]))
    t = (r.trades.group_by("id", maintain_order=True)
         .agg(pl.col("tag").first(), pl.col("opened").first(), pl.col("expiration").first(), pl.col("qty").first(),
              pl.col("risk").first(), pl.col("pnl").sum(), pl.col("closed").max())
         .with_columns(pl.col("opened").dt.date().alias("d0")))
    return t.with_columns(pl.col("d0").replace_strict(eq, default=None).alias("eq0")).with_columns(
        (pl.col("pnl") / pl.col("eq0")).alias("contrib"), (pl.col("pnl") / (pl.col("risk") * pl.col("qty"))).alias("u"))


def daily() -> pl.DataFrame:
    """日线特征，值是"这一天收盘时已知"；用的时候取周五的前一交易日。"""
    rd = lambda f: pl.read_parquet(IB2 / "data" / "yf" / f"{f}.parquet").select("date", pl.col("adj").alias(f))
    raw = pl.read_parquet(IB2 / "data" / "yf" / "IWM.parquet").select("date", pl.col("close").alias("iwm_close"))    # 未复权，和期权链的远期同一口径
    d = rd("IWM").join(raw, on="date").join(rd("_VIX"), on="date").join(rd("_VIX3M"), on="date").join(rd("SPY"), on="date").join(rd("_IRX"), on="date", how="left")
    d = d.sort("date").with_columns(pl.col("_IRX").forward_fill())
    lr = pl.col("IWM").log().diff()
    d = d.with_columns(
        pl.col("_VIX").alias("vix"),
        (pl.col("_VIX") / pl.col("_VIX3M")).alias("ts"),
        (pl.col("_VIX") / pl.col("_VIX").shift(1) - 1).alias("vix_d1"),
        (pl.col("_VIX") / pl.col("_VIX").shift(5) - 1).alias("vix_d5"),
        (pl.col("_VIX") / pl.col("_VIX").rolling_mean(20) - 1).alias("vix_ma20"),
        (pl.col("IWM") / pl.col("IWM").shift(1) - 1).alias("iwm_r1"),
        (pl.col("IWM") / pl.col("IWM").shift(5) - 1).alias("iwm_r5"),
        (pl.col("IWM") / pl.col("IWM").shift(20) - 1).alias("iwm_r20"),
        (pl.col("IWM") / pl.col("IWM").rolling_mean(20) - 1).alias("iwm_ma20"),
        (pl.col("IWM") / pl.col("IWM").rolling_mean(50) - 1).alias("iwm_ma50"),
        (pl.col("IWM") / pl.col("IWM").rolling_mean(200) - 1).alias("iwm_ma200"),
        (lr.rolling_std(20) * math.sqrt(252) * 100).alias("rv20"),
        (lr.rolling_std(5) * math.sqrt(252) * 100).alias("rv5"),
        (pl.col("_IRX") - pl.col("_IRX").shift(20)).alias("irx_d20"),
        ((pl.col("IWM") / pl.col("IWM").shift(20)) / (pl.col("SPY") / pl.col("SPY").shift(20)) - 1).alias("iwm_spy20"),
        (pl.col("IWM").rolling_max(252) / 1).alias("hi252"),
        (lr.rolling_std(10) * math.sqrt(252) * 100).alias("rv10"),
        (lr.rolling_std(60) * math.sqrt(252) * 100).alias("rv60"),
    ).with_columns((pl.col("vix") - pl.col("rv20")).alias("vrp"), (pl.col("IWM") / pl.col("hi252") - 1).alias("iwm_dd252"))
    # 最近 8 个周末（跨 ≥ 3 个日历日的相邻收盘）的 IWM 涨跌均方根：直接量"周末那一段最近有多大"
    w = d.with_columns(lr.alias("lr"), (pl.col("date") - pl.col("date").shift(1)).dt.total_days().alias("gap")).filter(pl.col("gap") >= 3)
    w = w.select("date", ((pl.col("lr") ** 2).rolling_mean(8).sqrt() * 100).alias("gap8"), (pl.col("lr").abs() * 100).alias("gap_last"))
    return d.join_asof(w.sort("date"), on="date")


def iv_at(st, v, E: date, at: time | None, gday: date):
    """到期 E 的 (远期, ATM put IV, 25Δ put IV)；at = None 用 EOD 链。算不出为 None。"""
    g = st._greeks(v, "IWM", E, at, gday)
    if g is None or isinstance(g, str):
        return None
    K, b, a, dl, F = g
    if at is not None:
        T = max((datetime.combine(E, spec.MARKET_CLOSE) - v.now).total_seconds(), 60) / 86400 / 365
    else:
        T = max((E - v.today).days, 0.5) / 365
    df = math.exp(-st._rate(v, gday) * T)
    ok = np.isfinite(dl) & (b > 0) & (a > b)
    if not ok.any():
        return None
    iv = lambda j: float(implied_vol(np.array([(b[j] + a[j]) / 2 / df]), F, np.array([K[j]]), T, False)[0])
    j0 = np.flatnonzero(ok)[np.argmin(np.abs(K[ok] - F))]
    j25 = np.flatnonzero(ok)[np.argmin(np.abs(dl[ok] + 0.25))]
    return F, iv(j0), iv(j25)


def build():
    LOGS.mkdir(exist_ok=True)
    sts = {n: Gated(n) for n in Gated.VARIANTS}
    m = load_market([sts["now"]])
    raw = LOGS / "gates_raw_now.parquet", LOGS / "gates_raw_none.parquet"     # 两份回测的逐笔，重跑特征时不必再回测
    if not all(f.exists() for f in raw):
        trades_of(backtest(sts["now"], m, spec.CAPITAL, "FULL")).write_parquet(raw[0])
        trades_of(no_gates(lambda: backtest(sts["none"], m, spec.CAPITAL, "FULL"))).write_parquet(raw[1])
    t_now, t_none = pl.read_parquet(raw[0]), pl.read_parquet(raw[1])
    fri = t_none.filter(pl.col("tag").is_in(FRI) & (pl.col("d0") >= LISTED[0]))
    mon = t_none.filter(~pl.col("tag").is_in(FRI) & (pl.col("d0") >= LISTED[0]))
    passed = set(t_now.filter(pl.col("tag").is_in(FRI))["d0"].to_list())
    feats = daily()
    cal = feats["date"].to_list()
    fd = dict(zip(cal, feats.iter_rows(named=True)))
    cpi = set(pl.read_csv(IB2 / "sellput/explore/ab_xasset/cpi_dates.csv", try_parse_dates=True)["date"].to_list())
    st = sts["none"]
    rows = []
    for x in fri.sort("d0").iter_rows(named=True):
        d0, E = x["d0"], x["expiration"]
        prev = cal[cal.index(d0) - 1]
        p = fd[prev]
        st.reset()
        intr = iv_at(st, MarketView(m, datetime.combine(d0, AT)), E, AT, prev)
        eod = iv_at(st, MarketView(m, datetime.combine(prev, spec.MARKET_CLOSE)), E, None, prev)
        third = 15 <= d0.day <= 21
        row = dict(d0=d0, E=E, tag=x["tag"], qty=x["qty"], contrib=x["contrib"], u=x["u"], passed_now=d0 in passed,
                   seg="PRE" if d0 <= PRE[1] else ("IS" if d0 <= spec.IS_END else "OOS"),
                   **{k: p[k] for k in ("vix", "ts", "vix_d1", "vix_d5", "vix_ma20", "iwm_r1", "iwm_r5", "iwm_r20", "iwm_ma20",
                                        "iwm_ma50", "iwm_ma200", "rv20", "rv5", "vrp", "irx_d20", "iwm_spy20", "iwm_dd252",
                                        "rv10", "rv60", "gap8", "gap_last")},
                   cpi_fri=d0 in cpi, nfp_fri=d0.day <= 7, opex_fri=third,
                   fomc_hold=wk.bisect_right(wk._FOMC_SORTED, E) > wk.bisect_right(wk._FOMC_SORTED, d0))
        if intr:
            row |= dict(intra_r=intr[0] / p["iwm_close"] - 1, iv_atm=intr[1] * 100, skew25=intr[2] / intr[1],
                        iv_vrp=intr[1] * 100 - p["rv20"],
                        rv_iv=p["rv20"] / (intr[1] * 100), gap_iv=p["gap8"] / (intr[1] * 100))
            if eod:
                row |= dict(iv_chg=intr[1] / eod[1] - 1)
        rows.append(row)
        print(f"  {d0} {x['tag']} contrib {x['contrib']:+.2%}", flush=True)
    u = pl.DataFrame(rows, infer_schema_length=None)
    u.write_parquet(UNIV)
    mon.select("d0", "expiration", "tag", "contrib", "u").write_parquet(LOGS / "gates_mon.parquet")
    t_now.select("d0", "expiration", "tag", "contrib", "u").write_parquet(LOGS / "gates_now_trades.parquet")
    print(f"周五 {u.height} 个（现行门槛放行 {u['passed_now'].sum()}），周一单 {mon.height} 笔")


# ---- scan：周末收益按线性缩放近似（张数 99% 卡在尾部预算、按权益比例走：c 变成 s × 0.5，每笔占权益的盈亏 × s）----
TARGETS = (-0.15, -0.20)                                 # 替身段最差一个周末的容忍度
CONT = ("vix", "ts", "vix_d1", "vix_d5", "vix_ma20", "iwm_r1", "iwm_r5", "iwm_r20", "iwm_ma20", "iwm_ma50", "iwm_ma200",
        "rv20", "rv5", "vrp", "irx_d20", "iwm_spy20", "iwm_dd252", "intra_r", "iv_atm", "skew25", "iv_vrp", "iv_chg",
        "rv10", "rv60", "gap8", "gap_last", "rv_iv", "gap_iv")
EVENTS = ("cpi_fri", "nfp_fri", "opex_fri")
QS = (0.05, 0.10, 0.15, 0.20, 0.30)
SEGS = {"PRE": PRE, "LST": (START, spec.DATA_END), "IS": (START, spec.IS_END), "OOS": (spec.IS_END + timedelta(days=1), spec.DATA_END)}


class Book:
    """周末收益表：每个到期日一行，fri = 周五那笔占权益的盈亏，mon = 同一到期日周一那笔（按模式取现行或去门槛的跑法）。"""

    def __init__(self, mode: str):
        u = pl.read_parquet(UNIV)
        mon = pl.read_parquet(LOGS / ("gates_mon.parquet" if mode == "replace" else "gates_now_trades.parquet"))
        mon = mon.filter(~pl.col("tag").is_in(FRI)).group_by("expiration").agg(pl.col("contrib").sum().alias("mon"))
        self.u = u
        self.mode = mode
        self.base_block = set() if mode == "replace" else set(u.filter(~pl.col("passed_now"))["d0"].to_list())
        w = u.select("d0", pl.col("E").alias("expiration"), pl.col("contrib").alias("fri")).join(mon, on="expiration", how="full", coalesce=True)
        w = w.with_columns(pl.col("fri").fill_null(0.0), pl.col("mon").fill_null(0.0)).sort("expiration")
        self.E = w["expiration"].to_list()
        self.d0 = w["d0"].to_list()
        self.fri = w["fri"].to_numpy()
        self.mon = w["mon"].to_numpy()
        self.seg = {k: np.array([a <= e <= b for e in self.E]) for k, (a, b) in SEGS.items()}

    def weekend(self, block: set) -> np.ndarray:
        keep = np.array([d not in block and d not in self.base_block for d in self.d0])
        return self.fri * keep + self.mon

    def stats(self, block: set, s: float = 1.0) -> dict:
        r = self.weekend(block) * s
        out = {}
        for k, m in self.seg.items():
            x = r[m]
            eq = np.cumprod(1 + x)
            days = (SEGS[k][1] - SEGS[k][0]).days
            out[k] = dict(cagr=eq[-1] ** (365 / days) - 1, dd=float(np.min(eq / np.maximum.accumulate(eq) - 1)), worst=float(x.min()))
        return out

    def risk_eq(self, block: set, target: float) -> tuple[float, dict]:
        """替身段最差一个周末 = target 时的 s（c = 0.5 s）与各段成绩。"""
        w = self.stats(block)["PRE"]["worst"]
        s = target / w if w < 0 else float("inf")
        return s, self.stats(block, s)


def gate_sets(u: pl.DataFrame) -> dict:
    """单因子候选：连续量按全样本分位挡最极端的 q（高 / 低两个方向），事件按"是就挡"。值缺失的周不挡。"""
    out = {}
    for f in CONT:
        x = u.select("d0", f).drop_nulls()
        for q in QS:
            hi, lo = x[f].quantile(1 - q), x[f].quantile(q)
            out[(f, "高", q)] = (set(x.filter(pl.col(f) >= hi)["d0"].to_list()), hi)
            out[(f, "低", q)] = (set(x.filter(pl.col(f) <= lo)["d0"].to_list()), lo)
    for f in EVENTS:
        out[(f, "是", None)] = (set(u.filter(pl.col(f))["d0"].to_list()), None)
    return out


def judge(bk: Book, block: set, base: dict) -> dict:
    """记录 12 的判定 1–3 与加分项，逐项给值。"""
    u = bk.u
    eff = block - bk.base_block
    b = u.filter(pl.col("d0").is_in(list(eff)))
    pre, lst = b.filter(pl.col("seg") == "PRE"), b.filter(pl.col("seg") != "PRE")
    out = dict(n_pre=pre.height, n_lst=lst.height, big=BIG in eff or BIG in bk.base_block,
               pre_sum=pre["contrib"].sum(), pre_sum_x=pre.filter(pl.col("d0") != BIG)["contrib"].sum(),
               lst_sum=lst["contrib"].sum(), lst_big=lst.filter(pl.col("u") < -0.10).height)
    for t in TARGETS:
        s, st = bk.risk_eq(block, t)
        out[f"c{t}"] = 0.5 * s
        for k in ("LST", "IS", "OOS"):
            out[f"{k}{t}"] = st[k]["cagr"]
    t = TARGETS[0]
    out["ok1"] = out["big"]
    out["ok2"] = out["pre_sum"] < 0 and out["pre_sum_x"] <= 0
    out["ok3"] = bool(base) and out[f"LST{t}"] > base[f"LST{t}"] and all(out[f"{k}{t}"] >= base[f"{k}{t}"] for k in ("IS", "OOS"))
    return out


def scan():
    log = (LOGS / "gates_scan.log").open("w", encoding="utf-8")

    def say(s=""):
        print(s, flush=True)
        log.write(s + "\n")

    pct = lambda x: f"{x:+.1%}"
    for mode in ("add", "replace"):
        bk = Book(mode)
        u = bk.u
        base = judge(bk, set(), {})
        nb = judge(Book("add"), set(), {}) if mode == "replace" else base     # 两种用法都和"现行门槛"比
        st0 = bk.stats(set())
        say(f"\n## 用法：{'加在现行门槛上' if mode == 'add' else '替换现行门槛（先去掉 VIX ≤ 30、VIX/VIX3M < 1、FOMC 三道）'}")
        say(f"基准（{'现行门槛' if mode == 'add' else '不设门槛'}）：替身段最差周末 {pct(st0['PRE']['worst'])}，c = 0.5 时挂牌起年化 {st0['LST']['cagr']:.1%}；"
            f"最差周末 = −15% 时 c = {base['c-0.15']:.3f}，挂牌起 / IS / OOS 年化 {base['LST-0.15']:.1%} / {base['IS-0.15']:.1%} / {base['OOS-0.15']:.1%}；"
            f"= −20% 时 c = {base['c-0.2']:.3f}，挂牌起 {base['LST-0.2']:.1%}")
        sets = gate_sets(u)
        res = {}
        for k, (blk, thr) in sets.items():
            res[k] = judge(bk, blk, nb) | dict(thr=thr)
        # 判定 4：同一因子、同一方向，q 往两边挪一格，判定 3 方向不变
        for (f, d, q), r in res.items():
            if q is None:
                r["ok4"] = r["ok3"]
                continue
            i = QS.index(q)
            nbr = [res[(f, d, QS[j])]["ok3"] for j in (i - 1, i + 1) if 0 <= j < len(QS)]
            r["ok4"] = r["ok3"] and all(nbr)
        say(f"单因子试验 {len(res)} 个；挡住 2022-06-10 的 {sum(r['ok1'] for r in res.values())} 个，"
            f"判定 1–2 都过 {sum(r['ok1'] and r['ok2'] for r in res.values())} 个，1–3 都过 {sum(r['ok1'] and r['ok2'] and r['ok3'] for r in res.values())} 个，"
            f"1–4 都过 {sum(r['ok1'] and r['ok2'] and r['ok3'] and r['ok4'] for r in res.values())} 个")
        say("\n挡住 2022-06-10 的单因子（按最差周末 = −15% 时挂牌起年化排序，前 25）：")
        say("| 门槛 | 阈值 | 挡掉 替身段 / 挂牌起 | 替身段被挡合计（去掉 06-10） | 挂牌起被挡合计 / 挡掉大亏单 | −15% 时 c | 挂牌起 / IS / OOS 年化 | −20% 时挂牌起 | 判定 2 / 3 / 4 |")
        say("|---|---|---|---|---|---|---|---|---|")
        hit = sorted(((k, r) for k, r in res.items() if r["ok1"]), key=lambda kr: -kr[1]["LST-0.15"])
        thr = lambda r: "" if r["thr"] is None else f"{r['thr']:.4g}"
        fmt = lambda k, r: (f"| {k[0]} {k[1]}{'' if k[2] is None else f' {k[2]:.0%}'} | {thr(r)} | "
                            f"{r['n_pre']} / {r['n_lst']} | {pct(r['pre_sum'])}（{pct(r['pre_sum_x'])}） | {pct(r['lst_sum'])} / {r['lst_big']} | "
                            f"{r['c-0.15']:.3f} | {r['LST-0.15']:.1%} / {r['IS-0.15']:.1%} / {r['OOS-0.15']:.1%} | {r['LST-0.2']:.1%} | "
                            f"{'过' if r['ok2'] else '×'} / {'过' if r['ok3'] else '×'} / {'过' if r['ok4'] else '×'} |")
        for k, r in hit[:25]:
            say(fmt(k, r))
        say("\n挂牌起挡掉大亏单（u < −10%）最多的单因子（不要求挡住 06-10，前 10）：")
        for k, r in sorted(res.items(), key=lambda kr: (-kr[1]["lst_big"], -kr[1]["LST-0.15"]))[:10]:
            say(fmt(k, r))
        # 两两组合：只用挡住 06-10 且判定 2 过的单因子做"且"，再和挂牌起挡大亏最多的做"或"
        good = [k for k, r in res.items() if r["ok1"] and r["ok2"]]
        tail = [k for k, r in sorted(res.items(), key=lambda kr: -kr[1]["lst_big"])[:10]]
        combo = {}
        for i, a in enumerate(good):
            for b in good[i + 1:]:
                if a[0] != b[0]:
                    combo[(a, "且", b)] = sets[a][0] & sets[b][0]
            for b in tail:
                if a[0] != b[0]:
                    combo[(a, "或", b)] = sets[a][0] | sets[b][0]
        cres = {k: judge(bk, blk, nb) for k, blk in combo.items()}
        ok = {k: r for k, r in cres.items() if r["ok1"] and r["ok2"] and r["ok3"]}
        say(f"\n两两组合试验 {len(cres)} 个（「且」= 两个都满足才挡，「或」= 任一满足就挡）；判定 1–3 都过 {len(ok)} 个。按 −15% 时挂牌起年化前 15：")
        say("| 组合 | 挡掉 替身段 / 挂牌起 | 替身段被挡合计（去掉 06-10） | 挂牌起被挡合计 / 挡掉大亏单 | −15% 时 c | 挂牌起 / IS / OOS 年化 | −20% 时挂牌起 |")
        say("|---|---|---|---|---|---|---|")
        name = lambda k: f"{k[0]} {k[1]}{'' if k[2] is None else f' {k[2]:.0%}'}"
        for k, r in sorted(cres.items(), key=lambda kr: -kr[1]["LST-0.15"] if kr[1]["ok1"] and kr[1]["ok2"] else 9)[:15]:
            say(f"| {name(k[0])} {k[1]} {name(k[2])} | {r['n_pre']} / {r['n_lst']} | {pct(r['pre_sum'])}（{pct(r['pre_sum_x'])}） | "
                f"{pct(r['lst_sum'])} / {r['lst_big']} | {r['c-0.15']:.3f} | {r['LST-0.15']:.1%} / {r['IS-0.15']:.1%} / {r['OOS-0.15']:.1%} | {r['LST-0.2']:.1%} |")
        # 扫描后补的：过关的已实现波动门槛换成整数阈值，看邻域；同时报 c 不变（0.5）时的代价，和 −15% 口径下 c 对应的同跌 12%
        # （记录 8：同跌 12% 的在场亏损 ≈ 0.81 c，门槛改变不了这个假想情景）
        say("\n整数阈值邻域（周五 IWM 已实现波动 ≥ 阈值就不开）：")
        say("| 门槛 | 挡掉 替身段 / 挂牌起 | 替身段被挡合计（去掉 06-10） | 挂牌起被挡合计 | c = 0.5：替身段最差周末 / 挂牌起年化 | −15% 时 c（同跌 12% ≈） | 挂牌起 / IS / OOS 年化 |")
        say("|---|---|---|---|---|---|---|")
        say(f"| {'现行门槛' if mode == 'add' else '不设门槛'} | 0 / 0 | — | — | {pct(st0['PRE']['worst'])} / {st0['LST']['cagr']:.1%} | "
            f"{base['c-0.15']:.3f}（{-0.81 * base['c-0.15']:+.0%}） | {base['LST-0.15']:.1%} / {base['IS-0.15']:.1%} / {base['OOS-0.15']:.1%} |")
        for f, thrs in (("rv20", (24, 26, 27, 28, 29, 30, 32)), ("rv60", (22, 24, 25, 26, 27, 28, 30))):
            for x in thrs:
                blk = set(u.filter(pl.col(f) >= x)["d0"].to_list())
                r, s1 = judge(bk, blk, nb), bk.stats(blk)
                say(f"| {f} ≥ {x} | {r['n_pre']} / {r['n_lst']} | {pct(r['pre_sum'])}（{pct(r['pre_sum_x'])}） | {pct(r['lst_sum'])} | "
                    f"{pct(s1['PRE']['worst'])} / {s1['LST']['cagr']:.1%} | {r['c-0.15']:.3f}（{-0.81 * r['c-0.15']:+.0%}） | "
                    f"{r['LST-0.15']:.1%} / {r['IS-0.15']:.1%} / {r['OOS-0.15']:.1%} |")
        pl.DataFrame([{"mode": mode, "gate": str(k), **{kk: vv for kk, vv in r.items() if kk != "thr"}} for k, r in res.items()]
                     + [{"mode": mode, "gate": str(k), **r} for k, r in cres.items()], infer_schema_length=None
                     ).write_parquet(LOGS / f"gates_scan_{mode}.parquet")
    log.close()


# ---- scan2（记录 16）：在 IWMWG60 之上再加一道周五门槛，能不能多挡 2022–23 剩下的亏损、又放行赚钱的周 ----
def scan2():
    log = (LOGS / "gates_scan2.log").open("w", encoding="utf-8")

    def say(s=""):
        print(s, flush=True)
        log.write(s + "\n")

    pct = lambda x: f"{x:+.1%}"
    bk = Book("replace")
    u = bk.u
    bk.base_block = set(u.filter(pl.col("rv60") >= 26)["d0"].to_list())         # IWMWG60：周五 rv60 ≥ 26% 不开，周一照现行门槛
    bk.mon = Book("add").mon
    st0 = bk.stats(set())
    left = u.filter(~pl.col("d0").is_in(list(bk.base_block)))
    say(f"IWMWG60（线性近似，c = 0.5）：替身段最差周末 {pct(st0['PRE']['worst'])}，挂牌起年化 {st0['LST']['cagr']:.1%}；"
        f"放行的周五 替身段 {left.filter(pl.col('seg') == 'PRE').height} 个（亏的 {left.filter((pl.col('seg') == 'PRE') & (pl.col('contrib') < 0)).height} 个，"
        f"合计 {pct(left.filter((pl.col('seg') == 'PRE') & (pl.col('contrib') < 0))['contrib'].sum())}）")
    rows = []
    for k, (blk, thr) in gate_sets(left).items():
        b = left.filter(pl.col("d0").is_in(list(blk)))
        pre, lst = b.filter(pl.col("seg") == "PRE"), b.filter(pl.col("seg") != "PRE")
        st = bk.stats(blk)
        rows.append(dict(gate=f"{k[0]} {k[1]}{'' if k[2] is None else f' {k[2]:.0%}'}", thr=thr, n_pre=pre.height, n_lst=lst.height,
                         pre_sum=pre["contrib"].sum(), pre_loss=(pre["contrib"] < 0).sum(), pre_win=(pre["contrib"] >= 0).sum(),
                         lst_sum=lst["contrib"].sum(), worst=st["PRE"]["worst"], lst=st["LST"]["cagr"], is_=st["IS"]["cagr"], oos=st["OOS"]["cagr"],
                         pre_cagr=st["PRE"]["cagr"]))
    df = pl.DataFrame(rows, infer_schema_length=None)
    both = df.filter((pl.col("pre_sum") < 0) & (pl.col("lst_sum") <= 0))
    say(f"单因子 {df.height} 个；替身段被挡合计亏、挂牌起被挡合计也 ≤ 0（两段都「挡亏放赚」）的 {both.height} 个：")
    say("| 门槛 | 阈值 | 挡掉 替身段（亏 / 赚）/ 挂牌起 | 替身段被挡合计 | 挂牌起被挡合计 | 替身段年化 / 最差周末 | 挂牌起 / IS / OOS 年化 |")
    say("|---|---|---|---|---|---|---|")
    say(f"| （IWMWG60 本身） | | — | — | — | {st0['PRE']['cagr']:.1%} / {pct(st0['PRE']['worst'])} | {st0['LST']['cagr']:.1%} / {st0['IS']['cagr']:.1%} / {st0['OOS']['cagr']:.1%} |")
    for r in both.sort("pre_sum").iter_rows(named=True):
        say(f"| {r['gate']} | {'' if r['thr'] is None else f'{r['thr']:.4g}'} | {r['n_pre']}（{r['pre_loss']} / {r['pre_win']}）/ {r['n_lst']} | {pct(r['pre_sum'])} | "
            f"{pct(r['lst_sum'])} | {r['pre_cagr']:.1%} / {pct(r['worst'])} | {r['lst']:.1%} / {r['is_']:.1%} / {r['oos']:.1%} |")
    say("\n替身段被挡合计最负的前 10（不要求挂牌起）：")
    for r in df.sort("pre_sum").head(10).iter_rows(named=True):
        say(f"| {r['gate']} | {'' if r['thr'] is None else f'{r['thr']:.4g}'} | {r['n_pre']}（{r['pre_loss']} / {r['pre_win']}）/ {r['n_lst']} | {pct(r['pre_sum'])} | "
            f"{pct(r['lst_sum'])} | {r['pre_cagr']:.1%} / {pct(r['worst'])} | {r['lst']:.1%} / {r['is_']:.1%} / {r['oos']:.1%} |")
    log.close()


# ---- verify：过关的门槛用框架实跑（不再线性近似），记录 8 同格式 ----
# 用法："now" = 现行门槛照查再叠加；"fri" = 周五流的现行门槛换成 RV 门槛、周一流照查现行门槛；
# "none" = 周五、周一都去掉现行门槛（第一次实跑用的；周一 2025-04-07 这类 VIX > 40 的单也会开，见记录 14）
CANDS = {"现行门槛": ("now", None, None),
         "周五换：rv20 ≥ 28": ("fri", "rv20", 28), "周五换：rv20 ≥ 26（邻域）": ("fri", "rv20", 26),
         "周五换：rv60 ≥ 26": ("fri", "rv60", 26), "周五换：rv60 ≥ 24（邻域）": ("fri", "rv60", 24),
         "全换：rv20 ≥ 28": ("none", "rv20", 28), "全换：rv60 ≥ 26": ("none", "rv60", 26),
         "叠加：现行 + rv20 ≥ 28": ("now", "rv20", 28), "叠加：现行 + rv60 ≥ 26": ("now", "rv60", 26)}
VCS = (0.3, 0.4, 0.5)


def skip_days(f: str | None, thr: float | None) -> frozenset:
    """周五的前一交易日 f ≥ thr 的周五（全部交易日，不限已开仓的周）。"""
    if f is None:
        return frozenset()
    d = daily().select("date", pl.col(f).shift(1).alias("prev"))
    return frozenset(d.filter((pl.col("date").dt.weekday() == 5) & (pl.col("prev") >= thr))["date"].to_list())


def verify():
    from scripts.evaluate import stress
    from scripts.evaluate.metrics import summary
    sys.path.insert(0, str(Path(__file__).parent))
    from risk_cap import span_dd, weekend, worst_week

    variants, skips = {}, {}
    for name, (g, f, thr) in CANDS.items():
        for c in VCS:
            for alt in (True, False):
                k = f"{name}|{c}|{alt}"
                variants[k] = replace(VARIANTS["IWMW"], cap_c=c, alt=ALT if alt else None, ts=g == "now")
                skips[k] = skip_days(f, thr)

    class V(Gated):
        VARIANTS = variants
        SKIP = skips
        FRI_FREE = frozenset(k for k in variants if CANDS[k.split("|")[0]][0] == "fri")

    log = (LOGS / "gates_verify.log").open("w", encoding="utf-8")

    def say(s=""):
        print(s, flush=True)
        log.write(s + "\n")

    m = load_market([V(next(iter(variants)))])
    pct = lambda x: f"{x:+.1%}" if x is not None and np.isfinite(x) else "—"
    rows = []
    for name, (g, f, thr) in CANDS.items():
        for c in VCS:
            run = no_gates if g == "none" else (lambda fn: fn())
            st, sa = V(f"{name}|{c}|False"), V(f"{name}|{c}|True")
            lst = run(lambda: backtest(st, m, spec.CAPITAL, (START, spec.DATA_END)))
            full = run(lambda: backtest(st, m, spec.CAPITAL, "FULL"))
            ra = run(lambda: backtest(sa, m, spec.CAPITAL, "FULL"))
            sd = stress.same_drop(full.until(spec.IS_END), m.close, window=spec.WINDOWS["IS"])
            s_l, s_is, s_o = summary(lst), summary(lst.until(spec.IS_END)), summary(run(lambda: backtest(st, m, spec.CAPITAL, "OOS")))
            pw, pk = worst_week(ra, *PRE)
            rows.append(dict(name=name, c=c, sd3=sd[0.03], sd12=sd[0.12], big=weekend(ra, BIG, date(2022, 6, 13)), pw=pw, pk=pk,
                             pdd=span_dd(ra, *PRE), l=s_l, i=s_is, o=s_o, ww=worst_week(lst)[0]))
            say(f"{name} c = {c} 完成")
    say("\n| 门槛 | c | 同跌 3% / 12%（IS） | 2022-06-10 周末（替身） | 替身段最差一周 / 回撤 | 挂牌起 年化 / 回撤 / Calmar | IS | OOS | 挂牌起最差一周 |")
    say("|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        say(f"| {r['name']} | {r['c']:.2f} | {pct(r['sd3'])} / {pct(r['sd12'])} | {pct(r['big'])} | {pct(r['pw'])}（{r['pk']}）/ {pct(r['pdd'])} | "
            f"{r['l']['cagr']:.1%} / {r['l']['maxdd']:.1%} / {r['l']['calmar']:.1f} | {r['i']['cagr']:.1%} / {r['i']['maxdd']:.1%} | "
            f"{r['o']['cagr']:.1%} / {r['o']['maxdd']:.1%} | {pct(r['ww'])} |")
    log.close()


if __name__ == "__main__":
    {"data": build, "scan": scan, "scan2": scan2, "verify": verify}[sys.argv[1]]()
