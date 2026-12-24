"""命令行（在 IB2/ 下运行）：
  python -m scripts build VS15                      建该策略要的缓存（分钟快照），全段
  python -m scripts run VS15 [--window IS] [--capital 1000000]
  python -m scripts evaluate VS15 --vs VS1 [--status 默认] [--register --issue <链接>]
                                                    硬规矩 + 亮点，写 scripts/results.csv 与 RESULT.md 总览，可登记 trials
  python -m scripts result                          只按 results.csv 重写 RESULT.md 总览
  python -m scripts exclude IWM RUTW                剔除名单里管到这些标的的条目数、本机还缺哪些补回文件
  python -m scripts bitcheck --base <引用> --only <代表档…>
                                                    逐位核对：所选变体 × (FULL, OOS, $1M) 与 base 逐表相同（见 bitcheck.py）"""
from __future__ import annotations

import argparse
import sys
import time

import polars as pl

from scripts import spec
from scripts.engine.backtest import backtest
from scripts.engine.market import Market, Need
from scripts.evaluate import gate, report, trials
from scripts.evaluate.metrics import summary
from scripts.plugin import registry

CACHE = report.IB2 / "scripts" / "_cache" / "results"


def load_market(strategies, window="FULL") -> Market:
    a, b = spec.WINDOWS[window] if isinstance(window, str) else window
    needs, tickers = {}, set()
    for s in strategies:
        tickers |= set(s.tickers())
        for sym, n in s.needs().items():
            o = needs.get(sym, n)
            needs[sym] = Need(max(o.eod_max_dte, n.eod_max_dte), tuple(sorted(set(o.minutes) | set(n.minutes))),
                              max(o.raw_dte, n.raw_dte), tuple(dict.fromkeys(o.extra + n.extra)))
    return Market.load(needs, a, b, tickers=tuple(sorted(tickers)))


def _fmt(d: dict) -> str:
    return "  ".join(f"{k}={v:.4f}" if isinstance(v, float) else f"{k}={v}" for k, v in d.items())


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["bitcheck"]:
        from scripts import bitcheck
        sys.exit(bitcheck.main(argv[1:]))
    if argv[:1] == ["exclude"]:
        from scripts.engine import exclude
        print(exclude.report(argv[1:]))
        return
    ap = argparse.ArgumentParser(prog="python -m scripts")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("name")
    r = sub.add_parser("run")
    r.add_argument("name")
    r.add_argument("--window", default="FULL")
    r.add_argument("--capital", type=float, default=spec.CAPITAL)
    e = sub.add_parser("evaluate")
    e.add_argument("name")
    e.add_argument("--vs", required=True)
    e.add_argument("--status", default="对照")
    e.add_argument("--base-status", default=None)
    e.add_argument("--register", action="store_true")
    e.add_argument("--note", default=None, help="登记进 trials.csv 的说明（默认：<新> 对 <对照>）")
    e.add_argument("--issue", default=None, help="登记进 trials.csv 的 issue 链接（--register 时必给）")
    sub.add_parser("result")
    a = ap.parse_args(argv)
    if a.cmd == "evaluate" and a.register and not a.issue:
        ap.error("--register needs --issue")

    t0 = time.perf_counter()
    if a.cmd == "result":
        report.write_overview(pl.read_csv(report.RESULTS))
        return
    st = registry.get(a.name)
    if a.cmd == "build":
        load_market([st])
        print(f"缓存就绪 {time.perf_counter() - t0:.0f}s")
        return
    if a.cmd == "run":
        m = load_market([st])
        res = backtest(st, m, a.capital, a.window)
        out = CACHE / f"{st.name.replace(':', '_')}_{a.window}_{int(a.capital)}"
        res.save(out)
        print(_fmt(summary(res)))
        print(res.trades.group_by("tag").agg(pl.len().alias("n"), pl.col("pnl").sum()).sort("tag"))
        print(res.events.group_by("kind").len())
        print(f"→ {out}  {time.perf_counter() - t0:.0f}s")
        return
    base = registry.get(a.vs)
    m = load_market([st, base])
    v = gate.evaluate(st, base, m)
    print(v.markdown())
    rows = [report.row(st.name, a.status, v.numbers["runs_new"], v.numbers["new"], v.numbers["tail_new"]),
            report.row(base.name, a.base_status or _status_of(base.name), v.numbers["runs_base"], v.numbers["base"],
                       v.numbers["tail_base"])]
    df = report.upsert(rows)
    report.write_overview(df)
    if a.register:
        tid = trials.register(a.note or f"{st.name} 对 {base.name}", 1, "yes",
                              "progress" if v.progress else "no-progress", a.issue)
        print("登记", tid)
    print(f"{time.perf_counter() - t0:.0f}s")


def _status_of(name: str) -> str:
    if report.RESULTS.exists():
        t = pl.read_csv(report.RESULTS).filter(pl.col("name") == name)
        if t.height:
            return t["status"][0]
    return "对照"


if __name__ == "__main__":
    main()
