"""反向检查：旧版 thetadl（只认 theta/raw/<SYM>/）对着"删旧路径后"的模拟 data/extra 读不到 2026-09 前的数据；
新版对着模拟目录读得到，且与旧版读真实旧路径逐值相同。
用法：python -B old_reader_on_sim.py <旧 worktree 的 IB2> <新 worktree 的 IB2> <模拟 extra/theta/raw> <真实 extra/theta/raw>"""
import importlib
import sys
from datetime import date
from pathlib import Path

old, new, sim, real = (Path(p).resolve() for p in sys.argv[1:5])
CASES = [('option-eod', 'IWM', {'max_dte': 50}), ('option-quote', 'IWM', {'interval': '1m', 'start': '0930', 'end': '1600', 'max_dte': 10}),
         ('option-eod', 'SOXL', {'max_dte': 45})]
A, B = date(2025, 3, 1), date(2025, 3, 31)


def load(root: Path):
    for m in ('paths', 'hive', 'thetadecode', 'thetadl'):
        sys.modules.pop(m, None)
    sys.path.insert(0, str(root / 'download'))
    T = importlib.import_module('thetadl')
    sys.path.pop(0)
    return T


got = {}
for tag, root, cache in (('old@sim', old, sim), ('new@sim', new, sim), ('old@real', old, real)):
    T = load(root)
    if tag == 'new@sim':            # 新版的 hive 根由 THETA_EXTRA 推出：指向模拟目录
        T.THETA_EXTRA = sim
    for ep, sym, p in CASES:
        try:
            df = T.load_cached(ep, sym, p, A, B, cache=cache)
        except FileNotFoundError as e:
            df = None
            print(tag, ep, sym, 'FileNotFoundError:', str(e)[:60])
        else:
            print(tag, ep, sym, 'rows', df.height)
        got[(tag, ep, sym)] = df
for ep, sym, _ in CASES:
    a, b = got[('new@sim', ep, sym)], got[('old@real', ep, sym)]
    print('new@sim == old@real:', ep, sym, a is not None and b is not None and a.equals(b))
