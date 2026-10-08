"""A5 自测：python IB2/sellput/explore/opt/b4/test_a5.py（先跑 b4/verify.py A A5）。"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import polars as pl

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import strategy as S  # noqa: E402


def test_config():
    a, a5 = S.TIERS["A"], S.TIERS["A5"]
    assert list(a5) == [*a, "iwm_fri2"]                             # iwm_fri2 排在最后，只吃余量
    assert all(math.isclose(a5[n], 0.94 * w, rel_tol=1e-12) for n, w in a.items()) and a5["iwm_fri2"] == 0.10
    scen = S.tail_scen("A5")
    assert scen == S.tail_scen("B4L") and len(scen) == len(set(scen)) == 34
    assert set(S.TAIL_CAP["A5"]) == {0, 4} and all(len(S.TAIL_CAP["A5"][wd]) == 34 for wd in (0, 4))
    assert "A" not in S.TAIL_CAP                                    # A 本身不设预算


def _verify():
    return json.loads((HERE / "out" / "verify_A_A5.json").read_text(encoding="utf-8"))


def test_plan_and_tail():
    d = _verify()
    assert d["old"] == "A" and d["new"] == "A5"
    assert len(d["plan_drill"]) == 12 and all("error" not in x for x in d["plan_drill"])
    assert all(x["backtest"] == x["plan"] for x in d["plan_drill"])
    # 上限取 A 在 12 个条件里的最坏账本：A 自己在每个资金规模都不触顶（不会被削），A5 每个情景都在上限内
    for key, vals in d["book_tail"].items():
        tier, _, grp = key.split("|")
        caps = S.TAIL_CAP["A5"][4 if grp == "weekend" else 0]
        assert all(v >= -c - 1e-9 for v, c in zip(vals, caps)), (key, tier)


def test_metrics():
    m = pl.read_csv(HERE / "out" / "metrics_A_A5.csv")
    a = {(r["basis"], r["slip"], r["capital"]): r for r in m.filter(pl.col("tier") == "A").iter_rows(named=True)}
    b = {(r["basis"], r["slip"], r["capital"]): r for r in m.filter(pl.col("tier") == "A5").iter_rows(named=True)}
    assert len(a) == len(b) == 12 and set(a) == set(b)
    bad = [k for k in a if not (b[k]["cagr"] > a[k]["cagr"] and b[k]["dd"] >= a[k]["dd"] and b[k]["sharpe"] > a[k]["sharpe"])]
    assert not bad, bad                                             # 12 个条件年化、回撤、Sharpe 都不劣于 A


if __name__ == "__main__":
    n = fail = 0
    for k, f in sorted(globals().items()):
        if k.startswith("test_") and callable(f):
            n += 1
            try:
                f()
                print("PASS", k)
            except AssertionError as e:
                fail += 1
                print("FAIL", k, repr(e))
    print(f"{n - fail}/{n} PASSED")
    sys.exit(1 if fail else 0)
