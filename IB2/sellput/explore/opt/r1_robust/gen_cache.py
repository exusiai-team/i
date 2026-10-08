"""给行权价阶梯的新流生成正式交易缓存（final.gen_trades → opt/out/trades/），供 b4/verify.py 与 gate_lib.Offline 读取。
只读本地 _enriched 盘口，不联网。用法：PYTHONUTF8=1 ../../../../../.venv/Scripts/python.exe -B gen_cache.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import final  # noqa: E402
import strategy as S  # noqa: E402

NEW = [S.STREAMS[n] for n in ("iwm_fri1_w4_d15", "iwm_fri1_w4_d25", "iwm_mon2_d15", "iwm_mon2_d25")]

if __name__ == "__main__":
    for s in NEW:
        cfg = S.backtest_spec(s)["cfg"]
        for slip in (0.5, 1.0):
            tr = final.gen_trades(cfg, slip)
            print(s.name, slip, len(tr), final.OUT / "trades" / f"{cfg['sym']}_{final._key({**cfg, 'slip': slip})}.pkl")
