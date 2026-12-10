import json, collections
from pathlib import Path
from huggingface_hub import HfApi
L = json.load(open('listing.json', encoding='utf-8'))
G = [x['path'] for x in L if x['path'].endswith('.gaps.json')]
dst = Path('gaps'); dst.mkdir(exist_ok=True)
loc = lambda p: dst / p.replace('/', '__')
miss = [(p, loc(p)) for p in G if not loc(p).exists()]
if miss: HfApi().download_bucket_files('silverwolf-x/i', miss, raise_on_missing_files=True)
tot = collections.Counter(); byday = collections.Counter(); kinds = collections.Counter(); per = []
ex = None
for p in G:
    j = json.loads(loc(p).read_text(encoding='utf-8'))
    ex = ex or j
    items = j if isinstance(j, list) else j.get('gaps', j.get('items', []))
    per.append((p, len(items)))
    for it in items:
        d = str(it.get('date') or it.get('day') or (it[0] if isinstance(it, list) else ''))
        byday[(p.split('/')[1], p.split('/')[2].split('=')[1], d)] += 1
        kinds[str(it.get('err') or it.get('error') or it.get('kind') or '')[:60] if isinstance(it, dict) else 'list'] += 1
print(len(G), 'files; example:', json.dumps(ex, ensure_ascii=False)[:600])
print('entries', sum(n for _, n in per))
print('kinds', kinds.most_common(8))
print('top sym-days', byday.most_common(40))
json.dump([[*k, v] for k, v in byday.items()], open('gaps_days.json', 'w'))
