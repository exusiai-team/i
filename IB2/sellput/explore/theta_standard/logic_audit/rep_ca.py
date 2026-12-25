"""补数进度（只读两份进度文件）：收盘前时点逐个标的·月的状态、两天成交列、整批做完没有；再复查 b4_files.csv 里新补的文件。"""
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

import common as C

F = ['_meta/repair/phase_p_progress.json', '_meta/repair/phase_o_progress.json']
g = C.fetch_path(F, Path('dl'))
print('拿到', sorted(g))
if F[0] in g:
    s = json.load(open(g[F[0]][0]))
    print('整批做完', s.get('done'), '键', sorted(s))
    pre = s.get('preclose', {})
    print('收盘前时点', len(pre), Counter(str(v.get('status', ''))[:14] for v in pre.values()).most_common(12))
    for k, v in sorted(pre.items()):
        print('PS', v.get('sym'), v.get('month'), v.get('days'), v.get('hole_rows'), v.get('filled_rows'), v.get('quote_time'), v.get('validated'), str(v.get('status'))[:60], sep='\t')
    rf = s.get('refix', {})
    print('漏补重做', len(rf), Counter(str(v.get('status', ''))[:22] for v in rf.values()).most_common(12))
    for k, v in sorted(rf.items()):
        print('RS', v.get('sym'), v.get('month'), v.get('days'), v.get('hole_rows'), v.get('filled_rows'), v.get('quote_time'), v.get('validated'), v.get('close_time'), str(v.get('status'))[:60], json.dumps(v.get('check'), ensure_ascii=False)[:120], sep='\t')
    for k in ('trade_md', 'aug30_md', 'unreg_md'):
        print('MD', k, str(s.get(k))[:900].replace('\n', ' '))
for p in F[1:]:
    if p in g:
        o = json.load(open(g[p][0]))
        t = o.get('tradeagg_done', {})
        print('成交列', len(t), Counter((k[-8:] if k[-8:].isdigit() else k.split('|')[-1], str(v.get('status', ''))[:24]) for k, v in t.items()).most_common(20))
        for k, v in sorted(t.items()):
            if not str(v.get('status', '')).startswith('已'):
                print('TS', k, str(v.get('status'))[:70], sep='\t')
sys.stdout.flush()
subprocess.run([sys.executable, '-B', str(Path(__file__).with_name('rep_by.py')), sys.argv[1] if len(sys.argv) > 1 else 'b4_files.csv'], check=True)
