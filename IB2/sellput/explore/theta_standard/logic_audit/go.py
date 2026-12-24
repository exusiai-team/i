"""把 LOGIC_GO 的一行 JSON 变成 workflow 的输出（只用标准库）。`go.py script` 只打印汇总脚本名。"""
import json
import re
import sys
from pathlib import Path

g = json.loads(Path(__file__).with_name('LOGIC_GO').read_text().splitlines()[0])
if sys.argv[1:] == ['script']:
    s = g['script']
    assert re.fullmatch(r'[a-z0-9_]+\.py( [\w,.=-]+)*', s), s
    print(s)
    raise SystemExit
n = int(g.get('n', 6))
frm = ' '.join(str(int(x)) for x in g.get('from', []))
args = f"--na {n} --nb {n}"
for k in ('syms', 'years'):
    if g.get(k):
        v = str(g[k])
        assert re.fullmatch(r'[A-Z0-9,_.]+', v), v
        args += f' --{k} {v}'
if g.get('listing'):          # 用以前某次运行列好的清单，不再列整个 bucket（一次要 285 个请求）
    args += f" --listing prev/{int(g['listing'])}/plan/listing.tsv"
if frm and not g.get('redo'):
    args += ' --done prev'
print(f"stage={g['stage']}")
print(f'shards={json.dumps(list(range(n)))}')
print(f"par={int(g.get('par', n))}")
print(f'from={frm}')
print(f'args={args}')
