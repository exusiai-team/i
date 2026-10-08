"""1) 构建新流成交；2) 等价性断言：三标的尾部回测在只有 IWM/SPY 时与 tail.portfolio_tail 逐位一致。"""
import json, time
import numpy as np
import lib
from lib import *
import strategy

env = Env4()
t = time.time()
info = {}
for n in NEW:
    for slip in (0.5, 1.0):
        try:
            raw = gen_raw(make_stream(n), slip)
            info[f"{n}@{slip}"] = {"raw": len(raw)}
            for basis in lib.SK.BASES:
                info[f"{n}@{slip}"][basis] = len(env.new_trades(n, basis, slip, 0.1))
            print(n, slip, info[f"{n}@{slip}"], round(time.time() - t), flush=True)
        except Exception as e:
            info[f"{n}@{slip}"] = {"error": repr(e)}
            print(n, slip, "ERR", repr(e), flush=True)
json.dump(info, open(lib.OUT / "build.json", "w"), indent=1)

# 等价性
caps = strategy.TAIL_CAP["B3"]
ok = True
for basis in lib.SK.BASES:
    for slip in gl.SLIPS:
        for cap in gl.CAPITALS:
            e0, d0, c0 = env.run(basis, slip, cap, 1.14, caps)
            e1, d1, c1 = env.run3(basis, slip, cap, 1.14, caps)
            same = e0["equity"].to_list() == e1["equity"].to_list() and c0 == c1 and len(d0) == len(d1) \
                and all(a[1] == b[1] for a, b in zip(d0, d1))
            ok &= same
            print(basis, slip, cap, "identical" if same else "DIFF", c0, c1)
print("EQUIV_ALL", ok)
assert ok
