"""#97：IWMW 跨标的检验的批量评估。每个标的一组：同一个 Market 里跑该标的各变体与对照 IWMW，
  gate.evaluate（硬规矩 + 亮点，同 python -m scripts evaluate，但不写 scripts/results.csv 与 RESULT.md 总览），
  另报"从挂牌 / 有数据起"那段（两边同窗口）、各流成交拆分（IS / OOS）、同跌情景（标的跌 3% / 12% 与 × k）。
结果存 out/<变体>.json 与 out/<变体>.md；--register 登记 IB2/trials.csv（链接 #97）。
用法（在 IB2/ 下）：python -B sellput/explore/xasset_w/run.py QQQ SOXL [--register]"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
import polars as pl  # noqa: E402

from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.evaluate import gate, stress, trials  # noqa: E402
from scripts.evaluate.metrics import summary  # noqa: E402
from scripts.plugin import registry  # noqa: E402
from scripts.plugin.weekday import XK  # noqa: E402
from strategy.iwmw import XGROUPS, XNOTES, XSTART  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
ISSUE = "https://github.com/silverwolfxai/i/issues/97"
BASE = "IWMW"


def _num(d: dict) -> dict:
    return {k: v for k, v in d.items() if isinstance(v, (int, float)) or v is None}


def streams(res, cut: date) -> list:
    t = res.trades.with_columns(pl.col("tag").str.split("~").list.first().alias("s"),
                                (pl.col("opened").dt.date() > cut).alias("oos"))
    g = (t.group_by("s", "oos").agg(pl.len().alias("n"), pl.col("pnl").sum().round(0).alias("pnl"),
                                     (pl.col("pnl") > 0).mean().round(3).alias("win"), pl.col("pnl").min().round(0).alias("worst"))
         .sort("s", "oos"))
    return g.to_dicts()


def exits(res) -> dict:
    """出场方式 → (笔数, 盈亏合计)。"""
    if not res.trades.height:
        return {}
    e = res.trades.group_by("exit").agg(pl.len(), pl.col("pnl").sum().round(0)).sort("exit")
    return {x: (n, p) for x, n, p in e.iter_rows()}


def one(name: str, m, base_live: dict, register: bool) -> dict:
    st, base = registry.get(name), registry.get(BASE)
    sym = st.streams[0].sym
    v = gate.evaluate(st, base, m)
    a0 = XSTART[name]
    live = backtest(st, m, spec.CAPITAL, (a0, spec.DATA_END))
    if a0 not in base_live:
        base_live[a0] = summary(backtest(base, m, spec.CAPITAL, (a0, spec.DATA_END)))
    k = XK[sym]
    full = v.numbers["runs_new"]["FULL"]
    tail = stress.same_drop(v.numbers["runs_new"]["IS"], m.close, drops=(0.03, 0.12, 0.03 * k, 0.12 * k), window=spec.WINDOWS["IS"])
    out = dict(name=name, sym=sym, k=k, note=XNOTES[name], start=str(a0), progress=v.progress, reason=v.reason,
               highlights=[(n, ok, d) for n, ok, d in v.highlights],
               new={w: _num(s) for w, s in v.numbers["new"].items()}, base={w: _num(s) for w, s in v.numbers["base"].items()},
               live=_num(summary(live)), base_live=_num(base_live[a0]),
               tail={f"{x:.4f}": y for x, y in tail.items()}, streams=streams(full, spec.IS_END),
               n_trades=full.trades.height, exits=exits(full),
               fallback=float(full.trades["fallback"].mean()) if full.trades.height else None)
    OUT.mkdir(exist_ok=True)
    full.save(OUT / "runs" / name)
    if not (OUT / "runs" / BASE).exists():
        v.numbers["runs_base"]["FULL"].save(OUT / "runs" / BASE)
    (OUT / f"{name}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (OUT / f"{name}.md").write_text(v.markdown(), encoding="utf-8")
    if register:
        tid = trials.register(f"{name}：{XNOTES[name]}（#97 IWMW 跨标的）", 1, "yes", "progress" if v.progress else "no-progress", ISSUE)
        out["trial"] = tid
        (OUT / f"{name}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    s, b, L = out["new"]["FULL"], out["base"]["FULL"], out["live"]
    print(f"{name:8s} FULL {s['cagr']:7.1%} {s['maxdd']:7.1%} {s['calmar'] or 0:6.2f} | 自 {a0} {L['cagr']:7.1%} {L['maxdd']:7.1%} "
          f"{L['calmar'] or 0:6.2f} | OOS {out['new']['OOS']['cagr']:7.1%} | 成交 {out['n_trades']} | {'进步' if v.progress else '-'}"
          f"{' ' + out.get('trial', '') if register else ''}", flush=True)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("groups", nargs="*", default=list(XGROUPS))
    ap.add_argument("--register", action="store_true")
    a = ap.parse_args(argv)
    for g in a.groups:
        names = XGROUPS[g]
        m = load_market([registry.get(n) for n in names] + [registry.get(BASE)])
        base_live: dict = {}
        for n in names:
            one(n, m, base_live, a.register)
        del m


if __name__ == "__main__":
    main()
