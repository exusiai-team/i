"""实盘前核对：重跑默认档 IWMWG60（c = 0.5），先比汇总指标（年化、回撤、Calmar、Sharpe、成交笔数）与 scripts/results.csv、
RESULT.md 是否一致；一致就断言回测没问题，不一致才去逐笔查成交（这时再用 bitcheck）。只读本地数据，不下载。
在 IB2/ 下运行：python -B sellput/explore/i97/verify.py"""
import sys
from datetime import date
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))

from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.evaluate.metrics import summary  # noqa: E402
from scripts.plugin import registry  # noqa: E402

NAME = "IWMWG60"
TOL = 1e-12
LISTED_FROM = date(2024, 4, 19)       # RESULT.md "挂牌起"列：172.5% / −8.9% / 19.4


def main():
    ref = pl.read_csv(IB2 / "scripts" / "results.csv").filter(pl.col("name") == NAME).row(0, named=True)
    st = registry.get(NAME)
    m = load_market([st])
    runs = {"FULL": backtest(st, m, spec.CAPITAL, "FULL"), "IS": backtest(st, m, spec.CAPITAL, "IS"),
            "OOS": backtest(st, m, spec.CAPITAL, "OOS"), "M1": backtest(st, m, spec.CAPITAL_BIG, "FULL")}
    s = {k: summary(r) for k, r in runs.items()}
    n_trades = runs["FULL"].trades["id"].n_unique()
    checks = [("full_cagr", s["FULL"]["cagr"]), ("full_dd", s["FULL"]["maxdd"]), ("full_calmar", s["FULL"]["calmar"]),
              ("full_sharpe", s["FULL"]["sharpe"]), ("is_cagr", s["IS"]["cagr"]), ("is_dd", s["IS"]["maxdd"]),
              ("oos_cagr", s["OOS"]["cagr"]), ("oos_dd", s["OOS"]["maxdd"]), ("m1_cagr", s["M1"]["cagr"]),
              ("m1_dd", s["M1"]["maxdd"]), ("m1_calmar", s["M1"]["calmar"]), ("n_trades", n_trades)]
    bad = []
    for k, v in checks:
        ok = abs(v - ref[k]) <= TOL
        print(f"{k:12s} 重跑 {v:+.10f}  results.csv {ref[k]:+.10f}  {'一致' if ok else '不一致'}")
        bad += [] if ok else [k]
    lst = summary(backtest(st, m, spec.CAPITAL, (LISTED_FROM, spec.DATA_END)))
    print(f"挂牌起 {LISTED_FROM} → {spec.DATA_END}：年化 {lst['cagr']:.1%}  回撤 {lst['maxdd']:.1%}  Calmar {lst['calmar']:.1f}"
          "（RESULT.md：172.5% / −8.9% / 19.4）")
    bad += [] if (round(lst["cagr"], 3), round(lst["maxdd"], 3), round(lst["calmar"], 1)) == (1.725, -0.089, 19.4) else ["listed"]
    assert not bad, f"汇总指标不一致：{bad}，需要逐笔核对成交（python -m scripts bitcheck）"
    print("全部一致：回测结果与登记的榜单相同。")


if __name__ == "__main__":
    main()
