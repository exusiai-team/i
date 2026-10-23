"""Sell put 安全边际：从开仓日到周期权结算，标的跌了多少。notebook 只填参数、调用这里的函数。

口径与取舍：.agents/notes/implemented/feature/2026-09-26-sell-put-safety-margin-research.md
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
import sys

import numpy as np
import plotly.graph_objects as go
import polars as pl

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "download"))       # IB2/download：全部下载代码与数据根
import hive  # noqa: E402  数据读写只经 hive.py（布局见 IB2/AGENTS.md 八）
from paths import DATA, ENV, LOCAL, EXTRA as CACHE  # noqa: E402,F401  数据根只在 download/paths.py 定义
from thetadl import load_range  # noqa: E402  options.py 也从这里导入 load_range

# ---------------------------------------------------------------- 数据

def et_today() -> date:
    """ThetaData 按美东日期判断"未来日期"，本地（UTC+8）日期会早一天越界。"""
    return datetime.now(ZoneInfo("America/New_York")).date()


def _theta_stock(ticker: str, start: date, end: date, *, download=True) -> pl.DataFrame:
    """ThetaData 免费档股票 EOD（2023-06 起，最多到美东昨天）。close 与 IB 逐日一致，open 不是官方开盘价（实测差到 0.8）。
    读 hive stock_eod 的整月原始文件生成内存视图（只下整月）；download=False 禁止联网。"""
    return load_range("stock-eod", ticker, start, end, cache=CACHE, download=download).with_columns(pl.lit("theta").alias("source")).sort("date")


def load_daily(ticker: str, start: date, end: date, *, download=True) -> pl.DataFrame:
    """[start, end] 日线。优先读 data/local 的 hive ib_1d 里 ibdata.py 落的 IB 日线，缺的首尾用 ThetaData 股票 EOD 补。"""
    cols = ["date", "open", "high", "low", "close", "volume"]
    fs = hive.files("ib_1d", ticker, root=LOCAL)
    ib = (pl.concat([pl.read_parquet(f).select(cols) for f in fs]).unique("date").with_columns(pl.lit("ib").alias("source"))
          if fs else pl.DataFrame(schema={**{c: pl.Float64 for c in cols}, "date": pl.Date, "source": pl.String}))
    ib = ib.filter(pl.col("date").is_between(start, end))
    frames = [ib]
    if ib.is_empty():
        frames.append(_theta_stock(ticker, start, end, download=download))
    else:
        lo, hi = ib["date"].min(), ib["date"].max()
        if start < lo:
            frames.append(_theta_stock(ticker, start, lo - timedelta(days=1), download=download))
        if hi < end:
            frames.append(_theta_stock(ticker, hi + timedelta(days=1), end, download=download))
    df = pl.concat([f.select(pl.col("date"), pl.col(cols[1:]).cast(pl.Float64), "source")
                    for f in frames if not f.is_empty()])
    return df.filter(pl.col("date").is_between(start, end)).unique("date").sort("date")


def integrity(daily: pl.DataFrame, jump: float = 0.40) -> dict:
    """行数、来源、日期缺口、疑似拆合股（隔夜涨跌 > jump）。"""
    d = daily.with_columns((pl.col("open") / pl.col("close").shift() - 1).alias("gap"),
                           pl.col("date").diff().dt.total_days().alias("cal_gap"))
    return {
        "rows": d.height,
        "range": (d["date"].min(), d["date"].max()),
        "source": dict(d.group_by("source").len().iter_rows()),
        "gaps_over_4_days": d.filter(pl.col("cal_gap") > 4).select("date", "cal_gap"),
        "suspect_splits": d.filter(pl.col("gap").abs() > jump).select("date", "gap"),
    }


# ---------------------------------------------------------------- 核心表

def expiry_calendar(dates: list[date] | pl.Series) -> list[date]:
    """周期权到期日 = 每个 ISO 周的最后一个交易日（周五休市自动落到周四）。
    数据最后一周若不以周五结束，说明这周还没走完，不算到期日。"""
    s = pl.DataFrame({"date": list(dates)}).with_columns(pl.col("date").dt.strftime("%G-%V").alias("wk"))
    last = s.group_by("wk").agg(pl.col("date").max()).sort("date")["date"].to_list()
    if last and last[-1] == max(dates) and last[-1].weekday() != 4:
        last = last[:-1]
    return last


def build_pairs(daily: pl.DataFrame, start: date | None = None, ref: str = "mid", h_max: int = 10,
                expiries: list[date] | None = None) -> pl.DataFrame:
    """一行 = 第 t 天按参考价 P_t 开仓、在到期日 E 结算。h = t 之后到 E 的交易日数（不含 t，含 E）。

    r_settle = close_E / P_t - 1          决定是否被行权，用来选 strike
    r_path   = min(low_t..low_E) / P_t - 1 持仓期最深回撤；含 t 当天 low（日K看不出先后，偏保守）
    start 之前的行只用来算 prev_ret / rv20。
    """
    d = daily.sort("date")
    dates = d["date"].to_list()
    o, h, l, c = (d[k].to_numpy() for k in ("open", "high", "low", "close"))
    P = {"mid": (h + l) / 2, "high": h, "open": o, "close": c}[ref]
    logret = np.diff(np.log(c), prepend=np.nan)
    exp_idx = [dates.index(e) for e in (expiries or expiry_calendar(dates)) if e in set(dates)]
    rows = []
    for i, t in enumerate(dates):
        if start and t < start:
            continue
        prev = c[i - 1] / c[i - 2] - 1 if i >= 2 else np.nan
        win = logret[max(i - 20, 1):i]
        rv = np.std(win, ddof=1) * np.sqrt(252) if len(win) >= 20 else np.nan
        for j in exp_idx:
            if 0 < j - i <= h_max:
                rows.append((t, dates[j], j - i, P[i], c[j], l[i:j + 1].min(), prev, rv))
    df = pl.DataFrame(rows, orient="row", schema=[("t", pl.Date), ("E", pl.Date), ("h", pl.Int64), ("P_t", pl.Float64),
                                                   ("settle", pl.Float64), ("path_low", pl.Float64),
                                                   ("prev_ret", pl.Float64), ("rv20", pl.Float64)])
    return df.with_columns(
        (pl.col("settle") / pl.col("P_t") - 1).alias("r_settle"),
        (pl.col("path_low") / pl.col("P_t") - 1).alias("r_path"),
    ).with_columns(
        (pl.col("r_settle") / (pl.col("rv20") * (pl.col("h") / 252).sqrt())).alias("z"),
        pl.col("t").dt.strftime("%a").alias("weekday"),
        pl.when(pl.col("prev_ret") < 0).then(pl.lit("prev down")).otherwise(pl.lit("prev up")).alias("prev_dir"),
        pl.when(pl.col("prev_ret") < -0.05).then(pl.lit("< -5%"))
          .when(pl.col("prev_ret") < 0).then(pl.lit("-5%..0")).otherwise(pl.lit(">= 0")).alias("prev_bucket"),
    ).with_columns(
        pl.col("rv20").qcut(5, labels=[f"rv Q{k}" for k in range(1, 6)], allow_duplicates=True)
          .cast(pl.String).alias("rv_bucket"),
    )


# ---------------------------------------------------------------- 统计

def _boot(vals: np.ndarray, groups: np.ndarray, stat, n_boot: int, seed: int) -> np.ndarray:
    """按到期周整块重抽（持有期重叠，行不独立）。返回 n_boot × len(stat 输出)。"""
    uniq, inv = np.unique(groups, return_inverse=True)
    buckets = [vals[inv == k] for k in range(len(uniq))]
    rng = np.random.default_rng(seed)
    return np.array([stat(np.concatenate([buckets[k] for k in rng.integers(0, len(uniq), len(uniq))]))
                     for _ in range(n_boot)])


def _groups(pairs: pl.DataFrame, by: str | None):
    if by is None:
        return [("all", pairs)]
    return [(k[0], g) for k, g in sorted(pairs.partition_by(by, as_dict=True).items(),
                                         key=lambda kv: (kv[0][0] is None, kv[0][0]))]


def margin_table(pairs: pl.DataFrame, qs=(0.005, 0.01, 0.025, 0.05), col: str = "r_settle", by: str | None = None,
                 n_boot: int = 1000, seed: int = 0) -> pl.DataFrame:
    """安全边际 m(q) = -quantile_q(col)，附 90% 区间（按到期周 bootstrap）。"""
    qs = np.asarray(qs)
    out = []
    for key, g in _groups(pairs, by):
        v, e = g[col].drop_nulls().to_numpy(), g.filter(pl.col(col).is_not_null())["E"].to_numpy()
        if len(v) == 0:
            continue
        est = -np.quantile(v, qs)
        b = -_boot(v, e, lambda x: np.quantile(x, qs), n_boot, seed)
        lo, hi = np.quantile(b, [0.05, 0.95], axis=0)
        for q, m, a, z in zip(qs, est, lo, hi):
            out.append((str(key), len(v), len(np.unique(e)), float(q), float(m), float(a), float(z)))
    return pl.DataFrame(out, orient="row", schema=["group", "n_rows", "n_weeks", "q", "margin", "ci_lo", "ci_hi"])


def breach_table(pairs: pl.DataFrame, margins=(0.10, 0.15, 0.20, 0.25, 0.30, 0.35), col: str = "r_settle",
                 by: str | None = None) -> pl.DataFrame:
    """击穿 = col < -m。同时给行级比例与"至少有一行击穿的到期周"数——后者才是独立事件数。"""
    out = []
    for key, g in _groups(pairs, by):
        n_w = g["E"].n_unique()
        for m in margins:
            hit = g.filter(pl.col(col) < -m)
            out.append((str(key), g.height, n_w, m, hit.height, hit.height / g.height if g.height else np.nan,
                        hit["E"].n_unique()))
    return pl.DataFrame(out, orient="row",
                        schema=["group", "n_rows", "n_weeks", "margin", "hits", "rate", "hit_weeks"])


def worst(pairs: pl.DataFrame, n: int = 10, col: str = "r_settle") -> pl.DataFrame:
    return pairs.sort(col).head(n).select("t", "E", "h", "P_t", "settle", "path_low", "r_settle", "r_path", "prev_ret")


def sigma_multiple(m: float, iv: float, h: int) -> float:
    """价外 m 相当于几个 σ√(h/252)（简单收益口径，与 z 列一致）。"""
    return m / (iv * np.sqrt(h / 252))


# ---------------------------------------------------------------- 图（配色取 dataviz 参考调色板）

BLUE, ORANGE, AQUA = "#2a78d6", "#eb6834", "#1baf7a"
INK, INK2, GRID = "#0b0b0b", "#52514e", "#e8e7e3"
SEQ = ["#cde2fb", "#9ec5f4", "#6da7ec", "#3987e5", "#256abf", "#184f95", "#0d366b"]


def _layout(fig: go.Figure, title: str, x: str, y: str, pct_x=False, pct_y=False) -> go.Figure:
    fig.update_layout(title=dict(text=title, font=dict(size=15, color=INK)), template="simple_white",
                      font=dict(color=INK2, size=12), hovermode="closest", margin=dict(l=60, r=20, t=60, b=50),
                      legend=dict(orientation="h", y=1.02, x=0, yanchor="bottom"))
    fig.update_xaxes(title=x, showgrid=True, gridcolor=GRID, tickformat=".0%" if pct_x else None, zeroline=False)
    fig.update_yaxes(title=y, showgrid=True, gridcolor=GRID, tickformat=".0%" if pct_y else None, zeroline=False)
    return fig


def _vlines(fig: go.Figure, pairs: pl.DataFrame, margins, col: str) -> None:
    for m in margins:
        rate = (pairs[col] < -m).mean()
        fig.add_vline(x=-m, line=dict(color=INK2, width=1, dash="dash"),
                      annotation=dict(text=f"-{m:.0%}: {rate:.1%}", font=dict(color=INK2, size=11)),
                      annotation_position="top left")


def fig_hist(pairs: pl.DataFrame, col: str = "r_settle", margins=(0.25, 0.30), title: str = "") -> go.Figure:
    fig = go.Figure(go.Histogram(x=pairs[col], nbinsx=80, marker=dict(color=BLUE, line=dict(color="white", width=1)),
                                 name=col, hovertemplate="%{x:.1%}: %{y} 行<extra></extra>"))
    _vlines(fig, pairs, margins, col)
    return _layout(fig, title or f"{col} 分布（虚线处标注击穿率）", col, "行数", pct_x=True)


def fig_ecdf(pairs: pl.DataFrame, margins=(0.25, 0.30), title: str = "") -> go.Figure:
    """左尾 ECDF：y = 跌幅不小于 x 的比例。r_settle 选 strike，r_path 看盯市浮亏。"""
    fig = go.Figure()
    for col, color in (("r_settle", BLUE), ("r_path", ORANGE)):
        v = np.sort(pairs[col].drop_nulls().to_numpy())
        v = v[v <= 0]
        y = np.arange(1, len(v) + 1) / pairs.height
        fig.add_trace(go.Scatter(x=v, y=y, mode="lines", line=dict(color=color, width=2), name=col,
                                 hovertemplate=col + " ≤ %{x:.1%}: %{y:.2%}<extra></extra>"))
    _vlines(fig, pairs, margins, "r_settle")
    fig.update_yaxes(type="log")
    return _layout(fig, title or "左尾累积分布（对数纵轴）", "相对开仓参考价的涨跌", "比例", pct_x=True, pct_y=True)


def fig_heat(pairs: pl.DataFrame, qs=(0.005, 0.01, 0.025, 0.05, 0.10), col: str = "r_settle", title: str = "") -> go.Figure:
    """安全边际 × 离到期交易日数 h。格子里的数字就是该分位的安全边际。"""
    hs = sorted(pairs["h"].unique().to_list())
    z = np.array([[-np.quantile(pairs.filter(pl.col("h") == h)[col].to_numpy(), q) for h in hs] for q in qs])
    nw = [pairs.filter(pl.col("h") == h)["E"].n_unique() for h in hs]
    fig = go.Figure(go.Heatmap(z=z, x=[f"h={h}<br>{n}周" for h, n in zip(hs, nw)], y=[f"q={q:.1%}" for q in qs],
                               colorscale=[[i / (len(SEQ) - 1), c] for i, c in enumerate(SEQ)],
                               text=[[f"{v:.1%}" for v in r] for r in z], texttemplate="%{text}",
                               hovertemplate="%{x}, %{y}: 安全边际 %{z:.1%}<extra></extra>",
                               colorbar=dict(tickformat=".0%", title="边际")))
    return _layout(fig, title or f"安全边际 = -quantile({col})，按离到期交易日数", "离到期交易日数 h", "分位 q")


def fig_cond(tab: pl.DataFrame, q: float, title: str = "", min_weeks: int = 30) -> go.Figure:
    """margin_table(by=...) 的某个分位：点 = 估计，误差线 = 90% bootstrap 区间；到期周 < min_weeks 标灰。"""
    t = tab.filter(pl.col("q") == q)
    ok = t["n_weeks"] >= min_weeks
    fig = go.Figure(go.Scatter(
        x=t["group"], y=t["margin"], mode="markers",
        marker=dict(size=10, color=[BLUE if k else "#b5b3ad" for k in ok], line=dict(color="white", width=2)),
        error_y=dict(type="data", symmetric=False, array=t["ci_hi"] - t["margin"], arrayminus=t["margin"] - t["ci_lo"],
                     color=INK2, thickness=1.5, width=6),
        customdata=np.stack([t["n_rows"], t["n_weeks"], t["ci_lo"], t["ci_hi"]], axis=1),
        hovertemplate="%{x}: %{y:.1%}（90%区间 %{customdata[2]:.1%}–%{customdata[3]:.1%}）<br>"
                      "%{customdata[0]} 行 / %{customdata[1]} 到期周<extra></extra>", showlegend=False))
    return _layout(fig, title or f"q={q:.1%} 安全边际（灰点：到期周 < {min_weeks}，不下结论）", "", "安全边际", pct_y=True)


def fig_timeline(pairs: pl.DataFrame, h: int = 5, margins=(0.25, 0.30), title: str = "") -> go.Figure:
    """固定 h，看跌幅随时间分布：尾部是否扎堆在少数几段行情里。"""
    p = pairs.filter(pl.col("h") == h)
    fig = go.Figure(go.Scatter(x=p["t"], y=p["r_settle"], mode="markers",
                               marker=dict(size=8, color=BLUE, line=dict(color="white", width=1)), name="r_settle",
                               customdata=p["E"], hovertemplate="开仓 %{x}<br>到期 %{customdata}<br>%{y:.1%}<extra></extra>"))
    for m in margins:
        fig.add_hline(y=-m, line=dict(color=INK2, width=1, dash="dash"),
                      annotation=dict(text=f"-{m:.0%}", font=dict(color=INK2, size=11)))
    return _layout(fig, title or f"h={h} 的 r_settle 随开仓日", "开仓日 t", "r_settle", pct_y=True)
