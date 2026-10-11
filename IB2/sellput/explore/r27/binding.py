"""#41 第27轮诊断：每条流每次下单时，想要的张数（比例 × 波动倍数 × 权益 / 每组最大亏损）、在场上限、尾部预算各允许多少，
最后下了多少。只读：包一层 weekday 模块里的 max_loss / tail_qty 与 Broker.submit 记数，不改策略的任何决定。

用法（IB2/ 下）：python -B -W ignore sellput/explore/r27/binding.py VS15 [VS15RF ...]  → out/binding_<变体>.parquet，并打印汇总
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine import backtest as B  # noqa: E402
from scripts.plugin import registry  # noqa: E402
from scripts.plugin import weekday as W  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
pl.Config.set_tbl_rows(60)
pl.Config.set_tbl_width_chars(220)

_cur: dict = {}
_rows: list = []
_ml, _tq, _open = W.max_loss, W.tail_qty, W.WeekdaySpreads._open


def _max_loss(legs, net):
    r = _ml(legs, net)
    _cur["risk"] = r
    return r


def _tail_qty(*a, **k):
    c = _tq(*a, **k)
    _cur["tail"] = c
    return c


def _open_wrap(self, bt, s, at, sym=None):
    _cur.clear()
    _cur.update(self=self, bt=bt, s=s, at=at)
    return _open(self, bt, s, at, sym)


def _submit_wrap(orig):
    def f(self, order, *a, **k):
        out = orig(self, order, *a, **k)
        st, s = _cur.get("self"), _cur.get("s")
        if st is not None and s is not None and order.tag.split("~")[0] == s.name and "risk" in _cur:
            risk = _cur["risk"]
            want = math.floor(st.tier.weights[s.name] * st._mult * self.prev_equity / risk + 1e-9)
            _rows.append({"t": self.now, "tag": s.name, "sym": order.legs[0].contract.underlying, "want": want,
                          "tail": _cur.get("tail"), "qty": order.qty, "filled": out is not None, "risk": risk,
                          "eq": self.prev_equity})
            _cur.pop("risk", None)
        return out
    return f


def main(names):
    W.max_loss, W.tail_qty, W.WeekdaySpreads._open = _max_loss, _tail_qty, _open_wrap
    B.Broker.submit = _submit_wrap(B.Broker.submit)
    sts = [registry.get(n) for n in names]
    m = load_market(sts)
    OUT.mkdir(exist_ok=True)
    for st in sts:
        _rows.clear()
        B.backtest(st, m, spec.CAPITAL, "FULL")
        d = pl.DataFrame(_rows).with_columns(capped=(pl.col("tail").is_not_null() & (pl.col("tail") < pl.col("want"))),
                                             got=pl.col("qty") / pl.col("want"))
        d.write_parquet(OUT / f"binding_{st.name}.parquet")
        print(f"## {st.name}")
        print(d.group_by("tag").agg(pl.len().alias("n"), pl.col("capped").mean().round(3).alias("尾部卡住比例"),
                                    pl.col("got").mean().round(3).alias("实得/想要"), pl.col("qty").sum().alias("张数合计"),
                                    (pl.col("qty") * pl.col("risk")).sum().round(0).alias("最大亏损合计")).sort("tag"))


if __name__ == "__main__":
    main(sys.argv[1:] or ["VS15"])
