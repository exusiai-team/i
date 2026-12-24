"""提速前后逐行对比：同样的单元，两次扫描的结果表是不是一模一样，各用了多久。用法 rep_cmp.py 旧run 新run"""
import sys

from report_util import db, show

a, b = sys.argv[1].split(',')
A, B = db(f'prev/{a}'), db(f'prev/{b}')
keys = [r[0] for r in B.execute("select key from unit where err is null").fetchall()]
old = dict((k, (s, d, n)) for k, s, d, n in A.execute("select key, sec, dl, bytes from unit").fetchall())
new = dict((k, (s, d, n)) for k, s, d, n in B.execute("select key, sec, dl, bytes from unit").fetchall())
print('单元\tGB\t旧秒\t旧下载\t新秒\t新等下载')
for k in keys:
    print(k, f'{new[k][2] / 1e9:.2f}', *(f'{x:.0f}' for x in (*old.get(k, (0, 0))[:2], *new[k][:2])), sep='\t')
print('合计', f'旧 {sum(old[k][0] for k in keys if k in old) / 60:.1f} 分', f'新 {sum(new[k][0] for k in keys) / 60:.1f} 分')
import json
ks = [json.loads(k) for k in keys]
cond = ' or '.join(f"(sym = '{s}' and date // 10000 = {y})" for _, s, y in ks)
bad = 0
for t in ('bday_q', 'vq', 'bday_qe', 'bday_te', 'xq', 'bday_b1', 'bday_g1'):
    try:
        x = sorted(map(repr, A.execute(f'select * from {t} where {cond}').fetchall()))
        y = sorted(map(repr, B.execute(f'select * from {t} where {cond}').fetchall()))
    except Exception as e:  # noqa: BLE001
        print(t, '没有', str(e)[:80])
        continue
    d = len(set(x) ^ set(y))
    bad += d + abs(len(x) - len(y))
    print(t, '旧', len(x), '新', len(y), '不同', d)
print('结果完全相同' if not bad else '有不同')
