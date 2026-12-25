"""查命令行跑回测为什么卡住：同样 3 个月的 IWM 分钟快照，分别用加名单以前的代码和现在的代码、走框架自己的子进程建，看哪边卡、卡在哪一行。只读。"""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

TOP = Path(__file__).resolve().parents[5]
BASE = '5af7ed4ab'
T = '''
import faulthandler, sys, time
faulthandler.enable()
tree = sys.argv[1]
sys.path[:0] = [tree, tree + "/download"]
from datetime import date, time as clk
from scripts.engine import market as mk
if __name__ == "__main__":
    t = time.time()
    fs, todo = mk._snapshot_plan("IWM", (clk(13, 30), clk(15, 50)), date(2025, 8, 1), date(2025, 10, 31))
    print("todo", len(todo), flush=True)
    mk._build_snapshots(todo)
    print("OK", round(time.time() - t, 1), "s", sum(f.exists() for f in fs), flush=True)
'''


def main():
    import common as C
    subprocess.run(['git', '-C', str(TOP), 'sparse-checkout', 'disable'], check=True)
    subprocess.run(['git', '-C', str(TOP), 'fetch', '-q', '--depth', '60', 'origin', 'i10/r1-thetadatadx'], check=False)
    subprocess.run(['uv', 'pip', 'install', '-q', '-p', sys.executable, 'polars==2.2.0', 'numpy', 'scipy', 'tzdata', 'pyarrow'], check=True)
    data = TOP / 'IB2' / 'data'
    ps = []
    for m in ('08', '09', '10'):
        for r in C.listing(f'extra/option_quote_1m/underlying=IWM/year=2025/month={m}/'):
            C.KNOWN[r[0]] = (r[1], r[2])
            ps.append(r[0])
    C.fetch(ps, data)
    base = Path('base')
    base.mkdir()
    sha = subprocess.run(['git', '-C', str(TOP), 'log', '--format=%H', '--', 'IB2/scripts/engine/exclude.py'], capture_output=True, text=True).stdout.split()[-1]
    ar = subprocess.run(['git', '-C', str(TOP), 'archive', f'{sha}^', 'IB2/scripts', 'IB2/strategy', 'IB2/download'], capture_output=True)
    subprocess.run(['tar', '-x', '-C', str(base)], input=ar.stdout, check=True)
    (base / 'IB2' / 'data').symlink_to(data)
    Path('t.py').write_text(T)
    for lab, tree in (('以前的代码', base / 'IB2'), ('现在的代码', TOP / 'IB2'), ('以前的代码', base / 'IB2')):
        subprocess.run(['rm', '-rf', str((tree / 'scripts' / '_cache').resolve())])
        for f in ('o.txt', 'e.txt'):
            Path(f).write_text('')
        t0 = time.time()
        p = subprocess.Popen([sys.executable, '-B', 't.py', str(tree.resolve())], stdout=open('o.txt', 'w'), stderr=open('e.txt', 'w'), start_new_session=True)
        try:
            p.wait(75)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGABRT)
            p.wait()
        print('PO', lab, f'{time.time() - t0:.0f} s', p.returncode, Path('o.txt').read_text().replace('\n', ' '), sep='\t')
        print(Path('e.txt').read_text()[:3500], flush=True)


if __name__ == '__main__':
    main()
