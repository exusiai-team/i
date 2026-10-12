"""iwm_fri2（IWM 周五→周二）滚动表现监控：只读、只提醒，不改仓位、不改比例（issue #41 记录 18–19 第七轮）。

E14：VS15 的盈亏 75%（IS）–90%（OOS）来自 iwm_fri2_d25_w2；E15：2026H2 里 Δ ≥ 0.15 的周五→周二格走弱、Δ ≤ 0.10 的没有。
这里用 EOD 收盘盘口（data.load，与 plan.py 的演练同一份数据、同一选腿 plan._pick、同一限价 mid − 0.5 × 半价差）
把每个周五的两格重算一遍，按到期日 IWM 收盘的内在价值结算：
  现行格 Δ0.25 宽 2%（iwm_fri2_d25_w2）与对照格 Δ0.10 宽 4%（trials.csv T055 登记、FWD 并排跟踪）。
门槛同 plan：周五收盘或前一日收盘任一 VIX ≤ 30 且 VIX / VIX3M < TS_MAX；持有期内有 FOMC 不开；中间夹休市不开。
提醒：现行格最近 N 笔（默认 12）的 SR < 0.3 或亏损率 ≥ 25% 时打印"注意"。只是提醒人看，阈值不进任何回测、不触发减仓。
与回测的差别：回测 L 在 13:30 成交（E13：短腿相同的只有 35%–46%），这里是收盘价，逐笔数字会差，只看趋势。
用法：python monitor.py [--n 12] [--since 2024-04-15] [--history]   （--history 另报提醒在过去出现过几次、之后 N 笔的表现）
"""
from __future__ import annotations

import argparse
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl

from chain import enrich
from plan import SLIP, _gate, _pick
from strategy import STREAMS, fomc_ok, normal_gap

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from windows import DATA_END  # noqa: E402

CELLS = {"d25_w2": (0.25, 0.02), "d10_w4": (0.10, 0.04)}
SR_MIN, LOSS_MAX = 0.3, 0.25
OUT = Path(__file__).resolve().parent / "out"


def _closes(t):
    from data import yf_daily
    d = yf_daily(t).sort("date")
    return dict(zip(d["date"].to_list(), d["close"].to_list()))


def trades(since: date, end: date = DATA_END) -> pl.DataFrame:
    from data import load
    s = STREAMS["iwm_fri2_d25_w2"]
    vix, v3, iwm = _closes("^VIX"), _closes("^VIX3M"), _closes("IWM")
    days = sorted(d for d in iwm if since <= d <= end)
    allday = sorted(iwm)
    rows = []
    for t in (d for d in days if d.weekday() == 4):
        i = allday.index(t)
        if i + s.h >= len(allday):
            break
        E = allday[i + s.h]
        if E > end:
            break
        pv, pv3 = vix.get(allday[i - 1]), v3.get(allday[i - 1])
        if not (_gate(s, vix.get(t), v3.get(t)) or _gate(s, pv, pv3)):
            continue
        if (E - t).days > normal_gap(s.weekday, s.h) or not fomc_ok(s, t, E):
            continue
        q = load("IWM", 50, start=t, end=t)
        if q.is_empty() or not (q["expiration"] == E).any():
            continue
        q = enrich(q)
        for cell, (dl, w) in CELLS.items():
            legs = _pick(q, E, dl, w)
            if legs is None:
                continue
            sh, lg = legs
            credit = sh["mid"] - lg["mid"] - SLIP * ((sh["ask"] - sh["bid"]) + (lg["ask"] - lg["bid"])) / 2
            if credit <= 0:
                continue
            spot = iwm[E]
            pay = max(sh["strike"] - spot, 0.0) - max(lg["strike"] - spot, 0.0)
            risk = sh["strike"] - lg["strike"] - credit
            rows.append(dict(t0=t, E=E, cell=cell, short=sh["strike"], long=lg["strike"], credit=credit, spot_E=spot,
                             rr=(credit - pay) / risk))
    return pl.DataFrame(rows)


def rolling(df: pl.DataFrame, n: int) -> pl.DataFrame:
    """每格按开仓日排序，最近 n 笔的均值、SR、亏损率、最坏；flag = 现行格触发提醒。"""
    out = []
    for cell, g in df.sort("t0").partition_by("cell", as_dict=True).items():
        rr = g["rr"].to_numpy()
        for j in range(n - 1, len(rr)):
            x = rr[j - n + 1: j + 1]
            sd = x.std(ddof=1)
            sr = x.mean() / sd if sd > 0 else math.inf
            out.append(dict(cell=cell[0], t0=g["t0"][j], mean=x.mean(), sr=sr, loss=(x < 0).mean(), worst=x.min()))
    r = pl.DataFrame(out)
    return r.with_columns(flag=(pl.col("cell") == "d25_w2") & ((pl.col("sr") < SR_MIN) | (pl.col("loss") >= LOSS_MAX)))


def history(df: pl.DataFrame, r: pl.DataFrame, n: int) -> pl.DataFrame:
    """提醒的事后检验：每次提醒（现行格）之后的 n 笔，与全部"之后 n 笔"相比是否更差。"""
    g = df.filter(pl.col("cell") == "d25_w2").sort("t0")
    rr, t0 = g["rr"].to_numpy(), g["t0"].to_list()
    fl = dict(zip(*r.filter(pl.col("cell") == "d25_w2").select("t0", "flag").to_dict(as_series=False).values()))
    rows = []
    for j in range(len(rr) - n):
        if t0[j] not in fl:
            continue
        nxt = rr[j + 1: j + 1 + n]
        rows.append(dict(t0=t0[j], flag=fl[t0[j]], next_mean=nxt.mean(), next_loss=(nxt < 0).mean(), next_worst=nxt.min()))
    h = pl.DataFrame(rows)
    return h.group_by("flag").agg(n=pl.len(), next_mean=pl.col("next_mean").mean(), next_loss=pl.col("next_loss").mean(),
                                  next_worst=pl.col("next_worst").min()).sort("flag")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=12)
    ap.add_argument("--since", type=date.fromisoformat, default=date(2024, 4, 15))
    ap.add_argument("--history", action="store_true")
    a = ap.parse_args()
    df = trades(a.since)
    r = rolling(df, a.n)
    OUT.mkdir(exist_ok=True)
    df.write_csv(OUT / "monitor_trades.csv")
    r.write_csv(OUT / "monitor_rolling.csv")
    pl.Config.set_tbl_rows(40); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(200)
    last = r.sort("t0").group_by("cell", maintain_order=True).last()
    print(f"最近 {a.n} 笔（截至 {df['t0'].max()}，EOD 近似）：")
    print(last.with_columns(pl.col(pl.Float64).round(3)))
    cur = last.filter(pl.col("cell") == "d25_w2")
    if cur.height and cur["flag"][0]:
        print(f"注意：iwm_fri2_d25_w2 最近 {a.n} 笔 SR {cur['sr'][0]:.2f} / 亏损率 {cur['loss'][0]:.0%} 越过提醒线"
              f"（SR < {SR_MIN} 或亏损率 ≥ {LOSS_MAX:.0%}）。只是提醒，仓位与比例不变。")
    if a.history:
        h = history(df, r, a.n)
        h.write_csv(OUT / "monitor_history.csv")
        print(f"提醒的事后检验（之后 {a.n} 笔）：")
        print(h.with_columns(pl.col(pl.Float64).round(4)))
        print("提醒出现在：", r.filter(pl.col("flag"))["t0"].to_list())


if __name__ == "__main__":
    main()
