import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _base import *
daily, q, feats, ch = load_local("SOXL")
P0 = (date(2023, 7, 3), date(2023, 12, 29))
for name, per in (("P0 (OOS)", P0), ("DEV", SP.DEV), ("REP", SP.REPORT)):
    tr, eq, acct = SP.backtest(ch, daily, feats, period=per)
    m = SP.metrics(eq, acct); bh = SP.metrics(SP.buy_hold(daily, *per), pl.DataFrame())
    days = daily.filter(pl.col("date").is_between(*per))["date"].to_list()
    f, paths = trades_for(ch, daily, feats, SP.FINAL, 0.15, *per)
    _, _, mf = account([(f, paths)], days, SP.FINAL)
    print(f"{name:9s} int: ret {m['total_return']:.1%} cagr {m['cagr']:.1%} dd {m['max_dd']:.1%} sh {m['sharpe']:.2f} n {m['trades']} win {m['win_rate']:.0%} | "
          f"frac: cagr {mf['cagr']:.1%} dd {mf['max_dd']:.1%} sh {mf['sharpe']:.2f} | B&H {bh['total_return']:.1%} dd {bh['max_dd']:.1%}")
tr, eq, acct = SP.backtest(ch, daily, feats, period=P0)
print(acct.select("t", "E", "S", "K_short", "K_long", "credit", "n", "exit", "pnl_acct", "ror"))
print(tr.group_by("exit").len())
