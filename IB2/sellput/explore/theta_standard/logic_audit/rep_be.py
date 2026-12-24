"""给剔除名单备料：只用扫描结果和补漏清单，打印标的·日级的位置和计数。"""
import json
from collections import defaultdict
from pathlib import Path

import common as C
from report_util import db, show

con = db()
E = "(select sym, date, max(n) n, max(vol) vol, max(lt_max) lt, max(noquote) nq from bday_eod where src in ('extra', 'partial') group by 1, 2)"


def lst(tag, rows, w=2500):
    s = ' '.join(rows)
    for i in range(0, len(s) or 1, w):
        print(tag, s[i:i + w], sep='\t')


for d in (20161010, 20170626):
    lst(f'ZV{d}', [r[0] for r in con.execute(f"select sym from {E} where date = {d} order by 1").fetchall()])
for d, c, h in ((20220504, "regexp_matches(sym, '^[QR]')", 14.75), (20231027, "(sym like 'R%' or (sym like 'S%' and sym <= 'SEDG'))", 15.6)):
    lst(f'STOP{d}', [f'{r[0]}:{r[1]:.2f}:{r[2]}' for r in con.execute(f"select sym, lt / 3600000.0, vol from {E} where date = {d} and {c} order by 1").fetchall()])
v = con.execute(f"select v.sym, v.date, max(v.n) c, max(e.n) n from vday v join {E} e using (sym, date) where v.kind = 'eod' and v.chk like 'crossed%' and v.src in ('extra', 'partial') group by 1, 2 having max(v.n) >= 5 order by 2, 1").fetchall()
lst('CR', [f'{a}:{b}:{c}:{n}' for a, b, c, n in v])
show(con, 'vday 里的检查名', "select kind, chk, sum(n) from vday group by 1, 2 order by 1, 2", 80)
for d in (20190202, 20160730, 20160924):
    show(con, f'{d} 行数', f"select 'eod' k, count(distinct sym) s, sum(n) n from bday_eod where date = {d} union all select 'oi', count(distinct sym), sum(n) from bday_oi where date = {d} union all select 'gk', count(distinct sym), sum(n) from bday_gk where date = {d}")
show(con, '2019-10-10 持仓量标的数', "select count(distinct sym) from bday_oi where date = 20191010")
Path('dl').mkdir(exist_ok=True)
ps = ['_meta/repair/remaining.json', '_meta/repair/known_faults.json']
g = C.fetch_path(ps, Path('dl'))
R = json.load(open(g[ps[0]][0]))
R = R if isinstance(R, list) else next((v for v in R.values() if isinstance(v, list)), R)
print('remaining', type(R).__name__, len(R), json.dumps(R[0] if isinstance(R, list) else list(R.items())[0], ensure_ascii=False)[:400])
K = json.load(open(g[ps[1]][0]))
KL = K if isinstance(K, list) else next((v for v in K.values() if isinstance(v, list)), None) or list(K.values())
print('faults', len(KL), json.dumps(KL[0], ensure_ascii=False)[:500])
m = defaultdict(set)
for x in (R if isinstance(R, list) else []):
    rel = x.get('rel') or x.get('path') or x.get('file') or ''
    d = str(x.get('date') or x.get('day') or '')
    m[(rel.split('/')[-4] if rel.count('/') >= 3 else x.get('ds') or x.get('endpoint') or '?', d)].add(rel.rsplit('/', 1)[-1])
for (ds, d), s in sorted(m.items()):
    lst(f'REM\t{ds}\t{d}', sorted({n.split('_')[0] + '|' + n.split('_', 1)[1].rsplit('.', 1)[0] if ds not in ('option_eod', 'option_oi', 'option_greeks_eod') else n.split('_')[0] for n in s}))
kk = defaultdict(set)
for x in KL:
    kk[str(x.get('kind') or x.get('reason') or x.get('why') or x.get('type'))[:90]].add(f"{x.get('sym') or x.get('symbol') or ''}:{x.get('date') or x.get('day') or ''}")
for a, s in kk.items():
    lst('KF\t' + a, sorted(s))
