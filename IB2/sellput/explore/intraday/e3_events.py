"""E3：SPY 周四流 2022-08 → 10 月连续亏损的机制（issue #41 探索轮，交接优先级 a）。

只用已入库的逐笔表 out/e1_trades.csv（VS15 六条流，组合定仓之前，L 口径）和仓库里的事件日历：
  FOMC  opt/strategy.fomc_days 的来源：events.parquet（kind = FOMC）+ strategy.FOMC_PAST
  CPI   events.parquet（kind = CPI）+ ab_xasset/cpi_dates.csv
持有窗口 = (t0, E]，E = t0 后第 H 个 NYSE 交易日（H 取流名里的数字）。FOMC 14:00、CPI 08:30，
开仓 15:50 之后的事件才算在持有期内，所以 t0 当天不算。

检验：
  1. 各流 × 持有期含 FOMC / CPI / 两者之一：笔数、均值 rr、亏损率、最差一笔；IS / OOS 分开。
  2. 合并回归 rr_z ~ fomc + cpi（流内按 IS 标准化 rr），按 ISO 周聚类标准误。
  3. 亏损聚集：每条流相邻两笔 rr 的相关、"上一笔亏 → 这一笔亏"的条件亏损率对无条件亏损率。
用法（intraday 目录）：python -B e3_events.py → out/e3_{cell,reg,cluster}.csv
"""
from __future__ import annotations

import ast
import collections
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pandas_market_calendars as mcal

HERE = Path(__file__).resolve().parent
EXP = HERE.parent
OUT = HERE / "out"


def fomc_past() -> list[str]:
    """opt/strategy.py 的 FOMC_PAST（直接解析源码，避免导入 polars 依赖链）。"""
    src = (EXP / "opt" / "strategy.py").read_text()
    m = re.search(r"FOMC_PAST = (\[.*?\])", src, re.S)
    return ast.literal_eval(m.group(1))


def events() -> dict[str, set]:
    e = pd.read_parquet(EXP / "events.parquet")
    e["d"] = pd.to_datetime(e["d"])
    fomc = set(e.loc[e.kind == "FOMC", "d"]) | set(pd.to_datetime(fomc_past())) | {pd.Timestamp("2023-06-14")}
    cpi = set(e.loc[e.kind == "CPI", "d"]) | set(pd.to_datetime(pd.read_csv(EXP / "ab_xasset" / "cpi_dates.csv")["date"]))
    return {"fomc": fomc, "cpi": cpi}


def tdays() -> pd.DatetimeIndex:
    s = mcal.get_calendar("NYSE").schedule("2019-12-01", "2026-12-31")
    return pd.DatetimeIndex(s.index.normalize())


def hold_h(stream: str) -> int:
    return int(re.match(r"\w+?_[a-z]{3}(\d+)_", stream).group(1))


def flags(df: pd.DataFrame) -> pd.DataFrame:
    td, ev = tdays(), events()
    pos = {t: i for i, t in enumerate(td)}
    out = {k: [] for k in ev}
    E = []
    for t0, s in zip(df.t0, df.stream):
        i, h = pos[t0], hold_h(s)
        win = td[i + 1:i + h + 1]
        E.append(win[-1])
        for k, days in ev.items():
            out[k].append(any(d in days for d in win))
    df = df.assign(E=E, **out)
    return df.assign(any_ev=df.fomc | df.cpi)


def cluster_t(g: pd.DataFrame, cols: list[str]) -> dict:
    cols = [c for c in cols if g[c].nunique() > 1]          # 某段里全是 / 全不是事件窗口时去掉该列
    X =np.column_stack([np.ones(len(g))] + [g[c].astype(float).to_numpy() for c in cols])
    y = g["rr_z"].to_numpy()
    b = np.linalg.lstsq(X, y, rcond=None)[0]
    e = y - X @ b
    A = np.linalg.inv(X.T @ X)
    S = collections.defaultdict(lambda: np.zeros(X.shape[1]))
    for w, xi, ei in zip(g["t0"].dt.strftime("%G-%V"), X, e):
        S[w] += xi * ei
    M = sum(np.outer(v, v) for v in S.values())
    se = np.sqrt(np.diag(A @ M @ A))
    return {**{f"b_{c}": b[k + 1] for k, c in enumerate(cols)}, **{f"t_{c}": b[k + 1] / se[k + 1] for k, c in enumerate(cols)}}


def main():
    df = pd.read_csv(OUT / "e1_trades.csv", parse_dates=["t0"])
    df = flags(df[df.seg != "FWD"].copy())
    st = df[df.seg == "IS"].groupby("stream").rr.agg(["mean", "std"])
    df["rr_z"] = (df.rr - df.stream.map(st["mean"])) / df.stream.map(st["std"])

    cell = []
    for (s, seg), g in df.groupby(["stream", "seg"]):
        for k in ("fomc", "cpi", "any_ev"):
            for v in (True, False):
                x = g[g[k] == v]
                if len(x):
                    cell.append(dict(stream=s, seg=seg, ev=k, inside=v, n=len(x), rr=x.rr.mean(), loss=(x.rr < 0).mean(),
                                     worst=x.rr.min(), p5=x.rr.quantile(0.05)))
    cell = pd.DataFrame(cell)
    cell.to_csv(OUT / "e3_cell.csv", index=False)

    reg = []
    for grp, flt in (("all", df.stream.notna()), ("spy_thu6", df.stream == "spy_thu6_d40_w16"),
                     ("spy_multi", df.stream.isin(["spy_thu6_d40_w16", "spy_fri5_d20_w8"]))):
        for seg in ("IS", "OOS"):
            g = df[flt & (df.seg == seg)]
            reg.append(dict(grp=grp, seg=seg, n=len(g), **cluster_t(g, ["fomc", "cpi"])))
    reg = pd.DataFrame(reg)
    reg.to_csv(OUT / "e3_reg.csv", index=False)

    clu = []
    for s, g in df.sort_values("t0").groupby("stream"):
        r = g.rr.to_numpy()
        lo = r < 0
        prev = lo[:-1]
        clu.append(dict(stream=s, n=len(r), ac1=np.corrcoef(r[:-1], r[1:])[0, 1], p_loss=lo.mean(),
                        p_loss_after_loss=lo[1:][prev].mean() if prev.any() else np.nan, n_after=int(prev.sum())))
    clu = pd.DataFrame(clu)
    clu.to_csv(OUT / "e3_cluster.csv", index=False)

    pd.set_option("display.width", 250)
    pd.set_option("display.max_rows", 200)
    print(cell[cell.ev == "any_ev"].round(4).to_string(index=False))
    print(reg.round(3).to_string(index=False))
    print(clu.round(3).to_string(index=False))
    thu = df[(df.stream == "spy_thu6_d40_w16") & (df.t0 >= "2022-06-01") & (df.t0 <= "2022-12-31")]
    print(thu[["t0", "E", "cr", "rr", "rv", "exit", "fomc", "cpi"]].sort_values("t0").round({"cr": 4, "rr": 4, "rv": 4}).to_string(index=False))


if __name__ == "__main__":
    main()
