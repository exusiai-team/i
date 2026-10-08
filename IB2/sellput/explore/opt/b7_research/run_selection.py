"""方向 1 入口：V0（对照，必须等于基线）、V1–V3（预注册变体）、V1r（去约束的诊断）。
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 .venv/Scripts/python.exe -B IB2/sellput/explore/opt/b7_research/run_selection.py [V1 V2 ...]
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import selection as sel
from evaluate import OUT, evaluate

if __name__ == "__main__":
    for v in (sys.argv[1:] or ["V0", "V1", "V2", "V3", "V1r"]):
        sel.STATS.clear()
        rows, verdict = evaluate(f"sel_{v}", lambda off, v=v: setattr(off, "gen_trades_cached", sel.provider(off, v)),
                                 notes={"variant": v})
        print(v, json.dumps({t: {k: (round(x, 4) if isinstance(x, float) else x) for k, x in d.items() if k != "trade_count_diff"}
                             for t, d in verdict.items()}, ensure_ascii=False), sel.STATS)
