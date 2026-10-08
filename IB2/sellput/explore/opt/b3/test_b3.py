"""B3 / tail.py 离线自测：python IB2/sellput/explore/opt/b3/test_b3.py（先跑 verify.py 生成 out/verify.json）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import strategy as S  # noqa: E402
import tail  # noqa: E402


def test_unit_payoff():
    legs = [(100.0, -1), (96.0, 1)]
    assert tail.unit_payoff(legs, 101.0) == 0.0
    assert tail.unit_payoff(legs, 98.0) == -200.0
    assert tail.unit_payoff(legs, 90.0) == -400.0          # 宽度封顶


def test_cap_units():
    # 权益 100k、上限 30%：旧仓已亏 −20k，本单每张 −400 → 最多 25 张
    assert tail.cap_units(100, [-400.0], [-20_000.0], [0.30], 100_000) == 25
    assert tail.cap_units(10, [-400.0], [-20_000.0], [0.30], 100_000) == 10     # 不超就不削
    assert tail.cap_units(10, [-400.0], [-40_000.0], [0.30], 100_000) == 0      # 旧仓已超上限：不开
    assert tail.cap_units(10, [0.0, -400.0], [-1e9, 0.0], [0.30, 0.30], 100_000) == 10   # pay = 0 的情景不约束


def test_strategy_config():
    assert set(S.TIERS["B3"]) == set(S.TIERS["B2"])
    assert all(abs(S.TIERS["B3"][n] - 1.14 * S.TIERS["B2"][n]) < 1e-12 for n in S.TIERS["B2"])
    caps = S.TAIL_CAP["B3"]
    assert set(caps) == {0, 4} and all(len(v) == len(S.TAIL_SCEN) for v in caps.values())
    assert all(0 < c < 1 for v in caps.values() for c in v)
    assert "B2" not in S.TAIL_CAP                            # 旧档位行为不变


def test_verify_outputs():
    d = json.loads((HERE / "out" / "verify.json").read_text(encoding="utf-8"))
    assert d["caps_none_equals_bt_portfolio"]["max_abs_diff"] == 0.0
    assert d["book_tail_b3_within_cap_all"] is True
    m = {(r["tier"], r["basis"], r["slip"], r["capital"]): r for r in d["metrics"]}
    b2, b3 = m[("B2", "readme", 0.5, 25000)], m[("B3", "readme", 0.5, 25000)]
    assert abs(b2["cagr"] - 2.362) < 5e-4 and abs(b2["dd"] + 0.168) < 5e-4   # README 的 B2 复现
    assert b3["cagr"] > b2["cagr"] and all(r["cuts"] == 0 for k, r in m.items() if k[0] == "B2")
    drill = [x for x in d["plan_drill"] if "error" not in x]
    assert drill and all(x["backtest"] == x["plan"] for x in drill)           # 实盘 plan 与回测逐单一致
    assert any(x["tail_notes"] for x in drill)


if __name__ == "__main__":
    n = 0
    for k, f in sorted(globals().items()):
        if k.startswith("test_") and callable(f):
            f()
            n += 1
            print("PASS", k)
    print(f"ALL {n} PASSED")
