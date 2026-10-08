"""B4L 自测：python IB2/sellput/explore/opt/b4/test_b4l.py（先跑 b4/verify.py B4 B4L）。"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import polars as pl

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import strategy as S  # noqa: E402

LADDER = {"iwm_fri1_w4": ("iwm_fri1_w4_d15", "iwm_fri1_w4", "iwm_fri1_w4_d25"),
          "iwm_mon2": ("iwm_mon2_d15", "iwm_mon2", "iwm_mon2_d25")}


def test_config():
    b4, b4l = S.TIERS["B4"], S.TIERS["B4L"]
    assert math.isclose(sum(b4l.values()), sum(b4.values()), rel_tol=1e-12)
    expect, order = {}, []
    for n, w in b4.items():
        if n in LADDER:
            for m, share in zip(LADDER[n], (0.25, 0.5, 0.25)):    # 顺序 d15、base、d25，占 base 流的位置
                expect[m] = w * share
                order.append(m)
        else:
            expect[n] = w
            order.append(n)
    assert list(b4l) == order                                      # 额度顺序：梯子在原位展开，其余流次序不变
    assert set(b4l) == set(expect) and all(math.isclose(b4l[k], expect[k], rel_tol=1e-12) for k in expect)
    assert all(b4l[n] == w for n, w in b4.items() if n not in LADDER)   # 其余流权重逐位相同
    # 尾部预算：细网格包含 B4 的全部 11 个情景，且每个情景的上限不比 B4 宽（B4L 的上限取 B4 自己出现过的最坏值）
    scen = S.tail_scen("B4L")
    assert len(scen) == len(set(scen)) == 34 and set(S.TAIL_CAP["B4L"]) == {0, 4}
    for wd in (0, 4):
        caps = dict(zip(scen, S.TAIL_CAP["B4L"][wd]))
        assert len(caps) == len(scen)
        for s, c in zip(S.tail_scen("B4"), S.TAIL_CAP["B4"][wd]):
            assert s in caps and caps[s] <= c + 1e-12, (wd, s, caps.get(s), c)
    for base, (d15, mid, d25) in LADDER.items():                   # 梯子三腿只有 Δ 不同
        a, b, c = (S.STREAMS[x] for x in (d15, mid, d25))
        assert (a.delta, b.delta, c.delta) == (0.15, 0.20, 0.25)
        for s in (a, c):
            assert (s.sym, s.weekday, s.h, s.width, s.tp, s.ts_gate, s.fomc_gate) == \
                   (b.sym, b.weekday, b.h, b.width, b.tp, b.ts_gate, b.fomc_gate)


def _verify():
    return json.loads((HERE / "out" / "verify_B4_B4L.json").read_text(encoding="utf-8"))


def test_plan_and_tail():
    d = _verify()
    assert d["old"] == "B4" and d["new"] == "B4L"
    assert len(d["plan_drill"]) == 12 and all("error" not in x for x in d["plan_drill"])
    assert all(x["backtest"] == x["plan"] for x in d["plan_drill"])
    # 账本尾部：IWM 跌 ≥ 2% 的情景全部在上限内（项目规则的范围）。预算只约束新单，周五带进周一的旧仓（iwm_fri2 等）
    # 可能让浅跌情景略超：已知唯一一处是 $25k 周一组同跌 1%（−8.08% 对上限 −7.73%），这里允许 IWM 跌 < 2% 的情景超出 ≤ 0.5pp。
    scen = S.tail_scen("B4L")
    for key, vals in d["book_tail"].items():
        tier, cap, grp = key.split("|")
        if tier != "B4L":
            continue
        caps = S.TAIL_CAP["B4L"][4 if grp == "weekend" else 0]
        for (di, _), v, c in zip(scen, vals, caps):
            assert v >= -c - (1e-9 if di >= 0.02 else 0.005), (key, di, v, c)


def test_metrics():
    m = pl.read_csv(HERE / "out" / "metrics_B4_B4L.csv")
    a = {(r["basis"], r["slip"], r["capital"]): r for r in m.filter(pl.col("tier") == "B4").iter_rows(named=True)}
    b = {(r["basis"], r["slip"], r["capital"]): r for r in m.filter(pl.col("tier") == "B4L").iter_rows(named=True)}
    assert len(a) == len(b) == 12 and set(a) == set(b)
    bad = {"sharpe": [], "cagr": [], "dd": []}
    for k in a:
        if not b[k]["sharpe"] > a[k]["sharpe"]:
            bad["sharpe"].append(k)
        if abs(b[k]["cagr"] - a[k]["cagr"]) > 0.05:
            bad["cagr"].append((k, round((b[k]["cagr"] - a[k]["cagr"]) * 100, 2)))
        if b[k]["dd"] - a[k]["dd"] < -0.005:
            bad["dd"].append((k, round((b[k]["dd"] - a[k]["dd"]) * 100, 2)))
    assert not any(bad.values()), bad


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
