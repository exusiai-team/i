"""#41 R32：周末 put 价差的波动率溢价有没有在衰减（记录 69 方向 1，只研究、不加变体）。

每个周五都按 VS15 的选腿规则（WeekdaySpreads._pick：该分钟的链、Δ 最接近、长腿低 width × F）开 1 组，不看门槛、不受预算，
持有到期按标的到期日收盘价的内在价值结算（与框架一致；不模拟买回短腿），开仓手续费 2 × $0.65。
损益拆成方向与残差：开仓 → 当日收盘 → 每个收盘 → 到期收盘，每段用段首各腿中间价反推 IV、算价差 Δ，方向 = Σ Δ × 平价远期变动；
残差 = 损益 − 方向（时间价值 + 波动率 + gamma + 成交成本）。全部用真实报价与真实收盘价，不合成。

在 IB2/ 下运行：python -B sellput/explore/r32/vrp_decay.py
输出：sellput/explore/r32/out/vrp_<流>.csv（逐周）与终端的按季度 / IS-OOS 汇总、残差率对时间的回归。"""
import math
import sys
from datetime import date, datetime, time
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))

from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.market import MarketView, day_number  # noqa: E402
from scripts.plugin import registry  # noqa: E402
from scripts.plugin.greeks import forward_from_cols, implied_vol, put_delta  # noqa: E402
from scripts.plugin.weekday import ENTRY, normal_gap  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
# 流：名字、标的、开仓星期几、h（开仓后第 h 个交易日到期）、Δ、宽度、从哪天起（该到期星期几挂牌）。
# 前三条回答"是否衰减"，后四条是 VS15 其余的流（不模拟止盈，一律持有到期），用来比每单位尾部预算收到的溢价。
FLOWS = (("iwm_fri2_d25_w2", "IWM", 4, 2, 0.25, 0.02, date(2024, 4, 19)),
         ("spy_fri2_d15_w2", "SPY", 4, 2, 0.15, 0.02, date(2022, 11, 1)),
         ("iwm_fri1_d25_w2", "IWM", 4, 1, 0.25, 0.02, date(2021, 10, 15)),
         ("iwm_mon1_d25_w8", "IWM", 0, 1, 0.25, 0.08, date(2024, 4, 22)),
         ("iwm_mon2_d10_w8", "IWM", 0, 2, 0.10, 0.08, date(2021, 10, 11)),
         ("spy_thu6_d40_w16", "SPY", 3, 6, 0.40, 0.16, date(2020, 12, 1)),
         ("spy_fri5_d20_w8", "SPY", 4, 5, 0.20, 0.08, date(2020, 12, 1)),
         # 周一的预算现在给宽 8% 的两条流；同 Δ 的窄宽度结构（STREAMS 里已有 iwm_mon1_d25_w2）作对比
         ("iwm_mon1_d25_w2", "IWM", 0, 1, 0.25, 0.02, date(2024, 4, 22)),
         ("iwm_mon2_d10_w2", "IWM", 0, 2, 0.10, 0.02, date(2021, 10, 11)),
         ("iwm_mon2_d25_w2", "IWM", 0, 2, 0.25, 0.02, date(2021, 10, 11)))


def forward(market, sym, day, minute, E):
    arr = market.chain_arrays(sym, day, minute)
    if arr is None:
        return np.nan
    exp, K, call, b, a = arr
    m = exp == day_number(E)
    return forward_from_cols(K[m], call[m], b[m], a[m], 1.0) if m.any() else np.nan


def spread_delta(legs, bid, ask, F, T):
    mid = (bid + ask) / 2
    K = np.array([x.contract.strike for x in legs])
    r = np.array([x.ratio for x in legs], float)
    return float(r @ put_delta(F, K, T, implied_vol(mid, F, K, T, False)))


def years(t0: datetime, E: date) -> float:
    return max((datetime.combine(E, spec.MARKET_CLOSE) - t0).total_seconds(), 600) / 86400 / 365


def measure(market, st, name, sym, wd, h, delta, width, start):
    cal = market.days()
    at = ENTRY[sym]
    rows = []
    for i, d in enumerate(cal):
        if d.weekday() != wd or d < start or i + h >= len(cal) or i == 0:
            continue
        E = cal[i + h]
        if (E - d).days > normal_gap(wd, h) or E > spec.DATA_END:
            continue
        now = datetime.combine(d, at)
        v = MarketView(market, now)
        gday = cal[i - 1]
        st.reset()
        pick = st._pick(v, sym, E, delta, width, at, gday)
        if pick is None or pick == "defer":
            continue
        legs, net = pick
        credit = -net
        cs = [x.contract for x in legs]
        settle = market.close(sym, E)
        if settle is None:
            continue
        payoff = sum(x.ratio * x.contract.intrinsic(settle) for x in legs)
        pnl = (credit + payoff) * spec.MULTIPLIER - 2 * spec.FEE_PER_CONTRACT
        # 方向：开仓分钟 → 当日收盘 → 各收盘 → 到期收盘
        marks = [(d, at)] + [(x, None) for x in cal[i:i + h]]
        direction, ok = 0.0, True
        for k, (d0, m0) in enumerate(marks):
            b, a = market.quotes(cs, d0, m0)
            F0 = forward(market, sym, d0, m0, E)
            F1 = forward(market, sym, *marks[k + 1], E) if k + 1 < len(marks) else settle
            if not (np.all(np.isfinite(b)) and np.all(np.isfinite(a)) and np.isfinite(F0) and np.isfinite(F1)):
                ok = False
                continue
            dl = spread_delta(legs, b, a, F0, years(datetime.combine(d0, m0 or spec.MARKET_CLOSE), E))
            if np.isfinite(dl):
                direction += dl * (F1 - F0) * spec.MULTIPLIER
        w = abs(legs[0].contract.strike - legs[1].contract.strike)
        rows.append({"flow": name, "opened": d, "expiration": E, "sample": "IS" if d <= spec.IS_END else "OOS",
                     "credit": credit * spec.MULTIPLIER, "width": w * spec.MULTIPLIER, "pnl": pnl, "direction": direction,
                     "residual": pnl - direction, "complete": ok, "move": settle / forward(market, sym, d, at, E) - 1})
    return pl.DataFrame(rows)


def trend(f: pl.DataFrame, col: str) -> tuple[float, float]:
    """col 对时间（年）的 OLS 斜率与 t 值（逐周独立近似）。"""
    t = np.array([(x - date(2020, 1, 1)).days / 365.25 for x in f["opened"]])
    y = f[col].to_numpy()
    X = np.column_stack([np.ones_like(t), t])
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    resid = y - X @ beta
    s2 = resid @ resid / (len(y) - 2)
    se = math.sqrt(s2 * np.linalg.inv(X.T @ X)[1, 1])
    return float(beta[1]), float(beta[1] / se)


def main():
    OUT.mkdir(exist_ok=True)
    pl.Config.set_tbl_rows(60)
    pl.Config.set_tbl_cols(14)
    pl.Config.set_tbl_width_chars(220)
    st = registry.get("VS15")
    market = load_market([st])
    eff = []
    for name, sym, wd, h, delta, width, start in FLOWS:
        f = measure(market, st, name, sym, wd, h, delta, width, start)
        f.write_csv(OUT / f"vrp_{name}.csv")
        f = f.with_columns(res_c=pl.col("residual") / pl.col("credit"), pnl_c=pl.col("pnl") / pl.col("credit"),
                           dir_c=pl.col("direction") / pl.col("credit"), cw=pl.col("credit") / pl.col("width"),
                           res_w=pl.col("residual") / pl.col("width"), dir_w=pl.col("direction") / pl.col("width"),
                           q=pl.col("opened").dt.year().cast(pl.String) + "H" + ((pl.col("opened").dt.month() - 1) // 6 + 1).cast(pl.String))
        eff.append(f.group_by("sample").agg(pl.lit(name).alias("flow"), pl.len().alias("n"), pl.col("res_w").mean().round(4).alias("res/width"),
                                            pl.col("dir_w").mean().round(4).alias("dir/width"),
                                            (pl.col("res_w").mean() / pl.col("res_w").std() * math.sqrt(52)).round(2).alias("res_sharpe_ann"))
                   .select("flow", "sample", "n", "res/width", "dir/width", "res_sharpe_ann"))
        agg = [pl.len().alias("n"), pl.col("cw").mean().round(3).alias("credit/width"), pl.col("pnl_c").mean().round(3).alias("pnl/credit"),
               pl.col("dir_c").mean().round(3).alias("dir/credit"), pl.col("res_c").mean().round(3).alias("res/credit"),
               pl.col("res_c").median().round(3).alias("res_med"), (pl.col("residual") > 0).mean().round(2).alias("res_win"),
               pl.col("move").mean().round(4).alias("mean_move")]
        print(f"\n== {name}（{sym}，h={h}，Δ{delta}，宽 {width:.0%}），{f.height} 周，完整拆分 {f['complete'].mean():.0%}")
        print(f.group_by("q").agg(agg).sort("q"))
        print(f.group_by("sample").agg(agg).sort("sample"))
        for col in ("res_c", "pnl_c", "cw"):
            b, t = trend(f, col)
            print(f"  趋势 {col}: 每年 {b:+.3f}（t = {t:+.2f}）")
    print("\n== 每单位尾部预算（宽度）收到的溢价：残差 ÷ 宽度、方向 ÷ 宽度（逐笔平均），残差的年化夏普（按周）")
    print(pl.concat(eff).sort("sample", "res/width", descending=[False, True]))


if __name__ == "__main__":
    main()
