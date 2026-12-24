"""最终汇总一次跑完：结果只下载一遍，各汇总脚本并排跑，输出按脚本分段打印（行首 @@@ 是段名）。"""
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
JOBS = ['rep_b.py base,grid,frozen,x', 'rep_b.py eod', 'rep_b.py tq,topday,top,years', 'rep_out.py FILES,UNITERR,FILEERR,Q1EOD,Q1BADDAY,GRID,FROZEN,TQEOD,IVQ', 'rep_ad.py', 'rep_ah.py', 'rep_c.py', 'rep_ao.py', 'rep_ak.py']
if len(sys.argv) > 1:
    JOBS = [JOBS[int(i)] for i in sys.argv[1].split(',')]


def one(j):
    s, *a = j.split()
    r = subprocess.run([sys.executable, '-B', str(HERE / s), *a], capture_output=True, text=True, env={**os.environ, 'RMEM': '4500MB'})
    return j, r.stdout, r.stderr[-1500:] if r.returncode else ''


with ThreadPoolExecutor(3) as ex:
    for j, o, e in ex.map(one, JOBS):
        print(f'@@@ {j}\n{o}', flush=True)
        if e:
            print(f'@@@ 出错 {j}\n{e}', flush=True)
