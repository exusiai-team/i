"""专题二：按当日日内状态决定周五流（iwm_fri2）几点下单，经现行 IB2/scripts 引擎完整回测（口径 L；只研究，不进 strategy/、不登记）。

每个政策 = 一个因果规则：从 START 起每 10 分钟看一次 features.py 的状态（只用截至该分钟的 1 分钟 K 线、前一交易日 IV、当天 06:30 的持仓量），
第一次满足条件就在那一分钟下单；到 DEADLINE 还没触发就按 fallback 处理（照开 / 跳过）。规则在看结果前写定（专题二记录），不扫网格。
下单之后与 IWMWG60 完全相同：限价 = 中间价 + 0.5 × 半个对手价差，挂 29 分钟，没成交不补；尾部预算、停损、15:50 买回都不动。周一流照旧 13:30。
决策表先按规则算好（date → 下单分钟），策略子类在那一分钟开周五流；引擎里没有标的日内路径，所以研究阶段这样接，若采用再把 K 线接进 view。

政策（σ 单位见 features.py）：
  P13   固定 13:30（= IWMWG60，基准，核对逐位相同）
  DIP   12:00 起，离日内高点回撤 ≥ 1σ（dd_hi ≤ −1）就开；15:30 照开
  BNC   12:00 起，回撤 ≥ 0.5σ 且近 30 分钟不再跌（z_30 ≥ 0）就开——"跌后企稳"，不追最低点；15:30 照开
  WALL  13:30 开，但价格在 put wall 上方 0 – 0.5 个日 σ 内（压在墙上，墙下做市商空 gamma）就推迟，到 15:30 仍在墙边就跳过
  BW    BNC 的触发再加 WALL 的墙边推迟 / 跳过
在 IB2/ 下运行：python -B sellput/explore/timing/policy.py [政策 ...]   输出 out/policy.parquet、out/ptrades_<政策>.parquet"""
import os
import sys
import time as _t
from dataclasses import replace
from datetime import datetime, time, timedelta
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "sellput" / "explore" / "legs"))

from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.engine.market import Need  # noqa: E402
from scripts.plugin import weekday  # noqa: E402
from strategy.iwmw import IWMW  # noqa: E402
from full import seg  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
SLOTS = [f"{h:02d}{m:02d}" for h in range(10, 16) for m in range(0, 60, 10) if (h, m) <= (15, 30)]
HOLD = timedelta(minutes=29)
FRI = "iwm_fri2_d25_w2"
MKT = os.environ.get("TIMING_MKT") == "1"      # 1 = 开仓改市价单（同 sweep.py），产出加 _mkt
SUF = "_mkt" if MKT else ""


def at(s: str) -> time:
    return time(int(s[:2]), int(s[2:]))


def on_wall(r) -> bool:
    return r["d_pw"] is not None and 0 < r["d_pw"] <= 0.5


RULES = {
    "P13": dict(start="1330", hit=lambda r: True, skip=None),
    "DIP": dict(start="1200", hit=lambda r: r["dd_hi"] <= -1, skip=None),
    "BNC": dict(start="1200", hit=lambda r: r["dd_hi"] <= -0.5 and (r["z_30"] or 0) >= 0, skip=None),
    "WALL": dict(start="1330", hit=lambda r: not on_wall(r), skip=on_wall),
    "BW": dict(start="1200", hit=lambda r: r["dd_hi"] <= -0.5 and (r["z_30"] or 0) >= 0 and not on_wall(r), skip=on_wall),
    # 诊断后补（看过结果，只报不判）：13:30 压在 put wall 上就整天不开
    "WSK": dict(start="1330", hit=lambda r: not on_wall(r), skip=None, now_or_never=True),
    # PLAN #10：非农日（每月第一个周五近似）11:00，其余 13:30（扩样本面板上差中差 t −3.4，见 IWM.md 3.3、4.2）
    "NFP": dict(fixed=lambda d: "1100" if d.day <= 7 else "1330"),
}
DEADLINE = "1530"


def table(name: str) -> dict:
    """date → 下单分钟（None = 当天跳过）；只按时间顺序逐个看状态，触发即停。"""
    rule, f = RULES[name], pl.read_parquet(OUT / "features.parquet")
    out = {}
    for (d,), g in f.sort("t").group_by(["d"], maintain_order=True):
        if "fixed" in rule:
            out[d] = rule["fixed"](d)
            continue
        rows =[r for r in g.iter_rows(named=True) if rule["start"] <= r["t"] <= DEADLINE]
        pick = None
        for r in rows:
            if r["t"] == DEADLINE:
                pick = None if rule["skip"] and rule["skip"](r) else r["t"]
                break
            if rule["hit"](r):
                pick = r["t"]
                break
            if rule.get("now_or_never"):
                break
        out[d] = pick
    return out


class Timed(IWMW):
    """周五流在 PLAN[date] 那一分钟开；当天不在表里（没有 K 线）退回 13:30。"""
    PLAN: dict = {}

    def needs(self):
        return {"IWM": Need(14, tuple(sorted({at(s) for s in SLOTS} | {weekday.ENTRY["IWM"], weekday.EXPIRY_CHECK})))}

    def times(self, day):
        return tuple(sorted({at(s) for s in SLOTS} | {weekday.ENTRY["IWM"], weekday.ENTRY["SPY"], spec.MARKET_CLOSE}))

    def on_time(self, bt):
        self._bt = bt
        t, now = bt.now.date(), bt.now.time()
        if self._day != t:
            self._start_day(bt)
        if now == weekday.EXPIRY_CHECK:
            self._expiry(bt, minute=True)
        for s in self.streams:
            if s.weekday != t.weekday():
                continue
            want = weekday.ENTRY["IWM"]
            if s.name == FRI and t in self.PLAN:
                want = at(self.PLAN[t]) if self.PLAN[t] else None
            if want == now:
                weekday.LIMIT_TILL["IWM"] = min((datetime.combine(t, now) + HOLD).time(), time(15, 59))
                self._open(bt, s, now)
        if now == spec.MARKET_CLOSE:
            self._expiry(bt, minute=False)
            for s, sym, w in self.deferred:
                self._open(bt, s, None, sym, w)
            self._exits(bt)


def run(name: str, market=None):
    plan = table(name)
    tier = IWMW.VARIANTS["IWMWG60"]
    st = type(name, (Timed,), {"PLAN": plan, "VARIANTS": {name: replace(tier, entry=None) if MKT else tier}})(name)
    market = market or load_market([st])
    res = backtest(st, market, spec.CAPITAL, (spec.S0, spec.DATA_END))
    return res, plan, market


def main():
    rows, market = [], None
    for name in sys.argv[1:] or list(RULES):
        t0 = _t.perf_counter()
        res, plan, market = run(name, market)
        res.trades.write_parquet(OUT / f"ptrades{SUF}_{name}.parquet")
        res.equity.write_parquet(OUT / f"pequity{SUF}_{name}.parquet")
        n_skip = sum(v is None for v in plan.values())
        row = dict(policy=name, n=res.trades.height, skip=n_skip,
                   unfilled=sum(e["kind"] == "limit_unfilled" for e in res.events.iter_rows(named=True)))
        for k, (a, b) in {"full": (spec.S0, spec.DATA_END), "is": (spec.S0, spec.IS_END), "oos": spec.OOS}.items():
            for m, v in seg(res.equity, a, b).items():
                row[f"{k}_{m}"] = v
        rows.append(row)
        print(f"{name:5s} full {row['full_cagr']:.1%} / {row['full_mdd']:.1%} / {row['full_calmar']:.2f}  "
              f"is {row['is_cagr']:.1%} / {row['is_mdd']:.1%}  oos {row['oos_cagr']:.1%} / {row['oos_mdd']:.1%}  "
              f"n {row['n']}  跳过 {n_skip}  未成交 {row['unfilled']}  {_t.perf_counter() - t0:.0f}s", flush=True)
    pl.DataFrame(rows).write_parquet(OUT / f"policy{SUF}.parquet")


if __name__ == "__main__":
    main()
