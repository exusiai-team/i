"""B4 自测：python IB2/sellput/explore/opt/b4/test_b4.py（先跑 verify.py B3 B4）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import strategy as S  # noqa: E402


def test_config():
    assert {k: v for k, v in S.TIERS["B4"].items() if k != "iwm_fri2"} == S.TIERS["B3"]
    assert list(S.TIERS["B4"])[-1] == "iwm_fri2"                  # 排在最后：只吃余量
    assert S.TAIL_CAP["B4"] is S.TAIL_CAP["B3"]
    s = S.STREAMS["iwm_fri2"]
    assert (s.sym, s.weekday, s.h, s.delta, s.width, s.tp) == ("IWM", 4, 2, 0.20, 0.04, None)
    assert s.ts_gate and s.fomc_gate


def test_verify_outputs():
    d = json.loads((HERE / "out" / "verify.json").read_text(encoding="utf-8"))
    assert d["old"] == "B3" and d["new"] == "B4"
    assert d["caps_none_equals_bt_portfolio"]["max_abs_diff"] == 0.0
    assert d["book_tail_b3_within_cap_all"] is True                 # 键名沿用 b3/verify.py，这里指 B4
    m = {(r["tier"], r["basis"], r["slip"], r["capital"]): r for r in d["metrics"]}
    for basis in ("readme", "patched"):
        for slip in (0.5, 1.0):
            for cap in (25000, 100000, 1000000):
                b3, b4 = m[("B3", basis, slip, cap)], m[("B4", basis, slip, cap)]
                assert b4["cagr"] > b3["cagr"] and b4["REP"] > b3["REP"]
                assert b4["dd"] > b3["dd"] - 0.009                   # 回撤最多深 0.9pp（$25k slip 1.0 为 0.83）
    drill = [x for x in d["plan_drill"] if "error" not in x]
    assert drill and all(x["backtest"] == x["plan"] for x in drill)


if __name__ == "__main__":
    n = 0
    for k, f in sorted(globals().items()):
        if k.startswith("test_") and callable(f):
            f()
            n += 1
            print("PASS", k)
    print(f"ALL {n} PASSED")
