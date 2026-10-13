"""#97 记录 10（第 5 轮 S2）：周五开仓时点曲线——同一条规则（Δ0.25、宽 2%、到周二）在 10:00 … 15:30 每 30 分钟开，持有到结算，哪个时点每单位风险收益最高。
只读诊断，不改策略。对象：IWMW 实际开了 iwm_fri2 的周五（门槛已过；到期 = 那一单的周二），挂牌起 2024-04-19 → DATA_END。
每个时点 m：
  - 用 m 那一分钟的链（截至该分钟的最后有效报价）按 IWMW 的规则选腿（WeekdaySpreads._pick，同一套代码）；
  - 成交价按 IWMW 的限价：中间价 + 0.5 × (对手价 − 中间价)（假设成交，乐观；另报对手价成交）；
  - 持有到周二结算的内在价值（不含到期日 15:50 买回，各时点同样不含）；
  - 单位风险收益 u = (权利金 − 结算内在价值) ÷ (宽度 − 权利金)；同时报权利金 / 宽度、对手价相对中间价少收多少（÷ 每股最大亏损）。
与 13:30 逐周配对比较（同一个周末，方向大体相同），IS / OOS 分开，报均值、t、胜出比例。
事先定的判定（记录 4 P4 的延续）：某时点对 13:30 的配对差 IS 均值 > 0 且 t ≥ 2、OOS 同号，才开该时点的变体；否则维持 13:30。
在 IB2/ 下运行：python -B sellput/explore/i97/entry_time.py，输出 logs/entry_time.log 与 logs/entry_time.parquet。"""
import math
import sys
from datetime import datetime, time, timedelta
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))

import thetadl  # noqa: E402
from paths import THETA_EXTRA  # noqa: E402

from scripts import spec  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.engine.market import RIGHT, Market, MarketView, _Chains, _quote_params, asof_snapshot  # noqa: E402
from scripts.plugin import registry  # noqa: E402
from scripts.plugin.weekday import LISTED  # noqa: E402

LOGS = Path(__file__).parent / "logs"
START = LISTED[1] - timedelta(days=4)
SLOTS = tuple(time(h, m) for h in range(10, 16) for m in (0, 30))       # 10:00 … 15:30
BASE = time(13, 30)
FRI = "iwm_fri2_d25_w2"


def friday_snaps(days) -> pl.DataFrame:
    """这些天、SLOTS 各时点的整条链（框架 asof_snapshot：截至该分钟的最后有效报价），缓存到 scripts/_cache/i97_entry_time_snaps.parquet（不入库）。"""
    f = IB2 / "scripts" / "_cache" / "i97_entry_time_snaps.parquet"
    if f.exists():
        return pl.read_parquet(f).with_columns(pl.col("right").cast(RIGHT))
    p = _quote_params("IWM", SLOTS)
    parts = []
    for i, d in enumerate(days):
        q = thetadl.load_cached("option-quote", "IWM", p, d, d, cache=THETA_EXTRA, lazy=True).filter(pl.col("date") == d)
        parts.append(asof_snapshot(q, SLOTS))
        print(f"  快照 {i + 1}/{len(days)} {d}", flush=True)
    out = pl.concat(parts)
    out.write_parquet(f)
    return out.with_columns(pl.col("right").cast(RIGHT))


def main():
    LOGS.mkdir(exist_ok=True)
    log = (LOGS / "entry_time.log").open("w", encoding="utf-8")

    def say(s=""):
        print(s, flush=True)
        log.write(s + "\n")

    st = registry.get("IWMW")
    m0 = Market.load(st.needs(), START, spec.DATA_END, tickers=st.tickers())
    trades = backtest(st, m0, spec.CAPITAL, (START, spec.DATA_END)).trades.filter(pl.col("tag") == FRI)
    weeks = sorted({(o.date(), e) for o, e in zip(trades["opened"].to_list(), trades["expiration"].to_list())})
    m = m0                                    # 日线、EOD 链照用；分钟链换成只含这些周五、各时点的快照（框架按月建全部交易日太慢）
    m._snap = {"IWM": _Chains(friday_snaps([d for d, _ in weeks]), ["date", "minute"])}
    cal = m.days()
    rows = []
    for d0, E in weeks:
        prev = cal[cal.index(d0) - 1]
        S = m.close("IWM", E)
        st.reset()
        for at in SLOTS:
            v = MarketView(m, datetime.combine(d0, at))
            pick = st._pick(v, "IWM", E, 0.25, 0.02, at, prev)
            if pick is None or isinstance(pick, str):
                continue
            legs, nat = pick
            bid, ask = v.quotes([x.contract for x in legs], at)
            mid = sum(x.ratio * (float(b) + float(a)) / 2 for x, b, a in zip(legs, bid, ask))
            if not math.isfinite(mid) or mid >= 0:
                continue
            ks, kl = legs[0].contract.strike, legs[1].contract.strike
            width = ks - kl
            intrinsic = max(ks - S, 0) - max(kl - S, 0)
            row = dict(d0=d0, seg="IS" if d0 <= spec.IS_END else "OOS", slot=at.strftime("%H:%M"),
                       cw=-nat / width, cost=(nat - mid) / (width + mid))
            for name, px in (("lim", mid + 0.5 * (nat - mid)), ("nat", nat)):
                credit = -px
                row[f"u_{name}"] = (credit - intrinsic) / (width - credit)
            rows.append(row)
    df = pl.DataFrame(rows)
    df.write_parquet(LOGS / "entry_time.parquet")
    base = df.filter(pl.col("slot") == BASE.strftime("%H:%M")).select("d0", pl.col("u_lim").alias("b_lim"), pl.col("u_nat").alias("b_nat"))
    j = df.join(base, on="d0")
    say(f"周五开仓时点曲线：{len(weeks)} 个 IWMW 开了 iwm_fri2 的周五（IS {sum(d <= spec.IS_END for d, _ in weeks)}、"
        f"OOS {sum(d > spec.IS_END for d, _ in weeks)}）；u = 每单位风险收益（按 IWMW 限价成交，持有到周二结算）")
    say("| 时点 | 段 | n | u 均值 | 权利金/宽度 中位 | 对手价成本 | 对 13:30 配对差：均值 / t / 胜出 | 同上，对手价成交 |")
    say("|---|---|---|---|---|---|---|---|")
    for slot in [s.strftime("%H:%M") for s in SLOTS]:
        for seg in ("IS", "OOS"):
            x = j.filter((pl.col("slot") == slot) & (pl.col("seg") == seg))
            if not x.height:
                continue
            dl = (x["u_lim"] - x["b_lim"]).to_numpy()
            dn = (x["u_nat"] - x["b_nat"]).to_numpy()
            t = lambda a: a.mean() / a.std(ddof=1) * math.sqrt(len(a)) if len(a) > 1 and a.std(ddof=1) > 0 else float("nan")
            say(f"| {slot} | {seg} | {x.height} | {x['u_lim'].mean():+.2%} | {x['cw'].median():.3f} | {x['cost'].mean():.2%} | "
                f"{dl.mean():+.2%} / {t(dl):+.1f} / {(dl > 0).mean():.0%} | {dn.mean():+.2%} / {t(dn):+.1f} |")
    log.close()


if __name__ == "__main__":
    main()
