"""#41 R39：从 IWM 周二到期挂牌起算（$25k 重新起步），比现行最优档与清理后的 IWM 核心档的各步。
核心档要的周二到期 2024-04-23 才有，此前它没有任何可开的单；AGENTS 四"数据在窗口起点还没有就从有数据的那天起算"。
起点 = 第一个能开 iwm_fri2 的周五（LISTED[1] 前一个周五）；子段 = 起点 → IS_END、OOS。框架回测，只换窗口。
在 IB2/ 下运行：python -B sellput/explore/r39/segment.py"""
import sys
from datetime import timedelta
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))

from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.evaluate.metrics import summary  # noqa: E402
from scripts.plugin import registry  # noqa: E402
from scripts.plugin.weekday import LISTED  # noqa: E402

START = LISTED[1] - timedelta(days=4)                   # 2024-04-19（周五）
NAMES = ("VS15M5XRS3IM1W2", "VS15M5XRS3IM1W2O", "IWMWVT", "IWMWV", "IWMW")
WINS = {"挂牌起": (START, spec.DATA_END), "挂牌起 IS": (START, spec.IS_END), "OOS": spec.OOS}


def main():
    pl.Config.set_tbl_rows(40)
    pl.Config.set_tbl_width_chars(200)
    sts = [registry.get(n) for n in NAMES]
    market = load_market(sts)
    rows, streams = [], []
    for st in sts:
        for w, win in WINS.items():
            for cap in (spec.CAPITAL, spec.CAPITAL_BIG):
                if cap == spec.CAPITAL_BIG and w != "挂牌起":
                    continue
                r = backtest(st, market, cap, win)
                s = summary(r)
                rows.append({"档": st.name, "段": w + ("" if cap == spec.CAPITAL else " $1M"), "年化": round(s["cagr"], 4),
                             "回撤": round(s["maxdd"], 4), "Calmar": round(s["calmar"], 2), "Sharpe": round(s["sharpe"], 2),
                             "最差日": round(s["worst_day"], 4), "笔数": r.trades.height})
                if w == "挂牌起" and cap == spec.CAPITAL:
                    streams.append(r.trades.group_by("tag").agg(pl.len().alias("n"), pl.col("pnl").sum().round(0).alias("pnl"))
                                   .with_columns(pl.lit(st.name).alias("档")))
        print(st.name, flush=True)
    print(pl.DataFrame(rows))
    print(pl.concat(streams).pivot(on="档", index="tag", values="pnl"))


if __name__ == "__main__":
    main()
