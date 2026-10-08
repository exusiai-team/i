"""B4X 自测：python IB2/sellput/explore/opt/b4/test_b4x.py（先跑 verify.py B4 B4X）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import strategy as S  # noqa: E402


def test_config():
    assert all(abs(S.TIERS["B4X"][n] - 1.1 * S.TIERS["B4"][n]) < 1e-12 for n in S.TIERS["B4"])
    assert list(S.TIERS["B4X"]) == list(S.TIERS["B4"])
    sc = S.tail_scen("B4X")
    assert sc[:len(S.TAIL_SCEN)] == S.TAIL_SCEN and len(sc) == len(S.TAIL_SCEN) + 5
    assert S.tail_scen("B4") == S.TAIL_SCEN
    assert set(S.TAIL_CAP["B4X"]) == {0, 3, 4} and all(c == 0.95 for v in S.TAIL_CAP["B4X"].values() for c in v)


def test_verify_outputs():
    d = json.loads((HERE / "out" / "verify_B4_B4X.json").read_text(encoding="utf-8"))
    assert d["caps_none_equals_bt_portfolio"]["max_abs_diff"] == 0.0
    assert d["book_tail_b3_within_cap_all"] is True                 # 周五 / 周一在场亏损都 ≤ 95%
    m = {(r["tier"], r["basis"], r["slip"], r["capital"]): r for r in d["metrics"]}
    ratios = []
    for basis in ("readme", "patched"):
        for slip in (0.5, 1.0):
            for cap in (25000, 100000, 1000000):
                a, b = m[("B4", basis, slip, cap)], m[("B4X", basis, slip, cap)]
                ratios.append((b["cagr"] / -b["dd"]) / (a["cagr"] / -a["dd"]))
    assert min(ratios) > 1.0 and sorted(ratios)[6] > 1.10             # 12/12 年化 ÷ 回撤更高，中位高 10% 以上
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
