"""模拟 PLAN 步骤 3（删旧路径）之后的 data/：不删任何真实文件，全用硬链接 / 目录联接拼出来。

  <out>/extra/  = data/extra 的 hive 目录 + ref/ + 旧路径里删除后仍会留下的文件（2026-10 区间、_partial、水位等）
  <out>/<其余>  = 目录联接到真实 data/<其余>（theta/、yf/、ib/ 等，本轮不动）

用法：python -B sellput/explore/hive113/make_sim.py <out>   （out 须与 data/ 同盘；已存在就报错）
"""
import os
import subprocess
import sys
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2 / 'download'))
import hive as H
from paths import DATA, EXTRA

out = Path(sys.argv[1]).resolve()
if out.exists():
    raise SystemExit(f'{out} 已存在')
links, drop = H.plan(EXTRA.resolve(), (2026, 9))
moved = {str(p.resolve()) for p in links.values()}                 # 已链入 hive 的旧路径：步骤 3 删旧名
dropped = {str((EXTRA / r).resolve()) for r in drop['src']}         # 被超集覆盖：步骤 3 删除
n = {'hive': 0, 'ref': 0, 'left': 0}
for dp, _, files in os.walk(EXTRA):
    for f in files:
        p = Path(dp) / f
        rel = p.relative_to(EXTRA)
        top = rel.parts[0]
        if top in H.DATASETS or top == 'ref':
            kind = 'hive' if top != 'ref' else 'ref'
        else:
            gaps_of = str(p.resolve()).removesuffix('.gaps.json') + '.parquet'
            if str(p.resolve()) in moved | dropped or (f.endswith('.gaps.json') and gaps_of in moved | dropped):
                continue
            kind = 'left'
        q = out / 'extra' / rel
        q.parent.mkdir(parents=True, exist_ok=True)
        os.link(p, q)
        n[kind] += 1
for d in DATA.iterdir():
    if d.is_dir() and d.name != 'extra':
        subprocess.run(['cmd', '/c', 'mklink', '/J', str(out / d.name), str(d)], check=True, capture_output=True)
print(n)
left = sorted((out / 'extra').rglob('*'))
names = pl.Series([p.name for p in left if p.is_file() and p.relative_to(out / 'extra').parts[0] not in (*H.DATASETS, 'ref')])
print('leftover kinds:', names.str.replace(r'^[A-Z]+_', '').str.replace(r'\d{8}_\d{8}', 'RANGE').str.replace(r'\d{6}', 'YM')
      .value_counts().sort('count', descending=True).head(30).rows())
