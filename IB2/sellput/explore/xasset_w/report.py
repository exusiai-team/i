"""#97：把 out/<变体>.json 与 analyze.py 的拆解拼成 RESULT2.md 用的成绩表（打印 markdown）。
用法（在 IB2/ 下，先跑 run.py --register 与 analyze.py）：python -B sellput/explore/xasset_w/report.py"""
from __future__ import annotations

import json
import sys
from pathlib import Path

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze import row  # noqa: E402
from strategy.iwmw import XGROUPS  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"


def trio(s: dict) -> str:
    return f"{s['cagr']:.1%} / {s['maxdd']:.1%} / {s['calmar'] or 0:.2f}"


def main():
    head = ("| 变体 | 结构 | k（p10 / p50 / p90） | 起点 | 全段 | 自起点 | 同期 IWMW | OOS | 单位风险收益 IS / OOS | 胜率 | 成交 | 登记 |\n"
            "|---|---|---|---|---|---|---|---|---|---|---|---|")
    lines = [head]
    for n in [x for g in XGROUPS.values() for x in g]:
        d = json.loads((OUT / f"{n}.json").read_text(encoding="utf-8"))
        r = row(n)
        k = d["k"]
        f = lambda x: "—" if x is None else f"{x:.1%}"
        lines.append(f"| {n} | {d['note'].split('：')[0]} | {k['p10']:.2f} / {k['p50']:.2f} / {k['p90']:.2f} | {d['start']} | "
                     f"{trio(d['new']['FULL'])} | {trio(d['live'])} | {trio(d['base_live'])} | "
                     f"{d['new']['OOS']['cagr']:.1%} / {d['new']['OOS']['maxdd']:.1%} | {f(r.get('ror_IS'))} / {f(r.get('ror_OOS'))} | "
                     f"{r['win']:.0%} | {d['n_trades']} | {d.get('trial', '')} |")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
