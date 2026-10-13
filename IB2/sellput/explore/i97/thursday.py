"""#97 记录 16：IWM 周二到期挂牌（2024-04-23）前，改成周四 13:30 开、下周一到期（持有 2 个交易日，和挂牌后的周五 → 周二一样长）会怎样。
替身流 iwm_fri1（周五 → 周一，记录 8）只持有 1 个交易日、权利金薄约两成；周四 → 周一多吃周五一天。只读诊断，流在这里临时注册，不改 plugin。
档位（都只在挂牌前开周四单；挂牌后照 IWMW / IWMWG60 原样）：
  FRI1  现行替身：周五 → 周一
  THU2  周四 → 周一
  BOTH  周四 → 周一 + 周五 → 周一（同一份尾部预算，周五用周四剩下的）
IWMWG60 的 RV 门槛同样套在周四单上（前一交易日 IWM 60 日 RV ≥ 26% 不开）。
在 IB2/ 下运行：python -B sellput/explore/i97/thursday.py，输出 logs/thursday.log。"""
import sys
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))

from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.evaluate.metrics import summary  # noqa: E402
from scripts.plugin import weekday as wk  # noqa: E402
from scripts.plugin.weekday import LISTED, Stream, WeekdaySpreads  # noqa: E402
from strategy.iwmw import FRI, VARIANTS  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
from risk_cap import span_dd, worst_week  # noqa: E402

LOGS = Path(__file__).parent / "logs"
THU = "iwm_thu2_d25_w2"
wk.STREAMS[THU] = Stream(THU, "IWM", 3, 2, 0.25, 0.02, None, 2.0)       # 同 iwm_fri2_d25_w2 的 Δ、宽度、停损（停损倍数由 Tier.stop = 3 覆盖）
ALT = {"iwm_fri2_d25_w2": "iwm_fri1_d25_w2"}
PRE = (LISTED[0], LISTED[1] - timedelta(days=5))
W22 = (date(2022, 1, 3), spec.DATA_END)
_rv_ok = wk.rv_gate_ok


def rv_gate_thu(s, tier, rv):
    """IWMWG60 的 RV 门槛也套在周四单上（plugin 里只管周五）。"""
    return _rv_ok(replace(s, weekday=4) if s.name == THU else s, tier, rv)


wk.rv_gate_ok = rv_gate_thu


def tiers():
    out = {}
    for b in ("IWMW", "IWMWG60"):
        t = VARIANTS[b]
        out[f"{b}|FRI1"] = replace(t, alt=ALT)
        out[f"{b}|THU2"] = replace(t, weights={THU: FRI, **t.weights})
        out[f"{b}|BOTH"] = replace(t, weights={THU: FRI, **t.weights}, alt=ALT)
    return out


class Thu(WeekdaySpreads):
    VARIANTS = tiers()

    def _open(self, bt, s, at, sym=None, weight=None):
        if s.name == THU and bt.now.date() >= LISTED[1] - timedelta(days=5):      # 挂牌后不开周四单
            return
        return super()._open(bt, s, at, sym, weight)


def main():
    log = (LOGS / "thursday.log").open("w", encoding="utf-8")

    def say(s=""):
        print(s, flush=True)
        log.write(s + "\n")

    sts = {k: Thu(k) for k in Thu.VARIANTS}
    m = load_market([sts["IWMW|BOTH"]])
    pct = lambda x: f"{x:+.1%}"
    say("| 档位 | 挂牌前 笔数（周四 / 周五） | 周四单 权利金/宽度中位、胜率、平均每笔（÷ 风险） | 挂牌前 年化 / 回撤 / 最差一周 | 2022 至今 年化 / 回撤 / Calmar | 逐年 |")
    say("|---|---|---|---|---|---|")
    for k, st in sts.items():
        r = backtest(st, m, spec.CAPITAL, W22)
        rp = backtest(st, m, spec.CAPITAL, PRE)
        t = (rp.trades.group_by("id").agg(pl.col("tag").first(), pl.col("qty").first(), pl.col("open_net").first(), pl.col("risk").first(),
                                          pl.col("pnl").sum())
             .with_columns((pl.col("pnl") / (pl.col("risk") * pl.col("qty"))).alias("u"),
                           (-pl.col("open_net") / (-pl.col("open_net") + pl.col("risk") / 100)).alias("cw")))
        th, fr = t.filter(pl.col("tag") == THU), t.filter(pl.col("tag") == "iwm_fri1_d25_w2")
        s22, sp = summary(r), summary(rp)
        e = r.equity.with_columns(pl.col("date").dt.year().alias("y")).group_by("y", maintain_order=True).agg(pl.col("equity").last())
        ys = e["equity"].to_list()
        yr = " ".join(f"{y}:{a / b - 1:+.0%}" for y, a, b in zip(e["y"].to_list(), ys, [spec.CAPITAL] + ys[:-1]))
        thu = (f"{th['cw'].median():.3f}、{(th['u'] > 0).mean():.0%}、{th['u'].mean():+.1%}" if th.height else "—")
        say(f"| {k} | {th.height} / {fr.height} | {thu} | {sp['cagr']:.1%} / {sp['maxdd']:.1%} / {pct(worst_week(rp)[0])} | "
            f"{s22['cagr']:.1%} / {s22['maxdd']:.1%} / {s22['calmar']:.1f} | {yr} |")
    log.close()


if __name__ == "__main__":
    main()
