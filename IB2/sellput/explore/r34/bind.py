"""#41 R34：尾部预算卡住时，是哪个情景卡的（逐个情景单独算 tail_qty，取最小的那个）。
在 IB2/ 下运行：python -B sellput/explore/r34/bind.py [变体]"""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ledger as A  # noqa: E402
from ledger import W, backtest, load_market, spec  # noqa: E402

HITS: Counter = Counter()
CUR: dict = {}


def _tq(legs, spots, book, scen, caps, equity, memo=None):
    c = A._tail_qty(legs, spots, book, scen, caps, equity, memo)
    if c is not None:
        per = [A._tail_qty(legs, spots, book, scen[k:k + 1], caps[k:k + 1], equity) for k in range(len(scen))]
        k = next(k for k, n in enumerate(per) if n == c)
        HITS[(CUR["stream"], scen[k], round(caps[k], 3))] += 1
    A.LAST["cap"] = c
    return c


class Rec2(A.Rec):
    def _open(self, bt, s, at, sym=None):
        CUR["stream"] = s.name
        super()._open(bt, s, at, sym)


def main(name="VS15M5XRS3I"):
    W.max_loss, W.tail_qty = A._ml, _tq
    try:
        st = Rec2(name)
        backtest(st, load_market([st]), spec.CAPITAL, "FULL")
    finally:
        W.max_loss, W.tail_qty = A._max_loss, A._tail_qty
    for k, n in sorted(HITS.items(), key=lambda x: (x[0][0], -x[1])):
        print(k, n)


if __name__ == "__main__":
    main(*sys.argv[1:])
