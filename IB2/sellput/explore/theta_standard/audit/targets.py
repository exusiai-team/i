"""由 classified.json 生成补数目标（一天一条），对照现有清单。"""
import json, collections
M = json.load(open('classified.json', encoding='utf-8'))
L = {x['path']: x['size'] for x in json.load(open('listing.json', encoding='utf-8'))}
CA_SUSPECT = {('BABA', 20240613), ('BABA', 20240614), ('BABA', 20250612), ('BABA', 20250613), ('GME', 20251003), ('GME', 20251006),
              ('TSLL', 20251210), ('TSLL', 20251211)}
cur = json.load(open('remaining.remote.json', encoding='utf-8'))
key = lambda rel, d: (rel, d)
cls = {key(m['path'][len('extra/'):], f"{m['day']//10000}-{m['day']//100%100:02d}-{m['day']%100:02d}"): m for m in M}
print('current entries:', len(cur))
for t in cur:
    m = cls.get(key(t['rel'], t['days'][0]))
    if m is None or m['legit']: print('  drop?', t['rel'].rsplit('/', 1)[1], t['days'][0], '->', m and m['reason'])
new = []
skipped = collections.Counter()
for m in M:
    if m['legit']: continue
    if (m['sym'], m['day']) in CA_SUSPECT: skipped['疑似公司行为'] += 1; continue
    rel = m['path'][len('extra/'):]
    d = f"{m['day']//10000}-{m['day']//100%100:02d}-{m['day']%100:02d}"
    new.append({'rel': rel, 'days': [d], 'size': L['extra/' + rel], 'gaps': ('extra/' + rel[:-len('.parquet')] + '.gaps.json') in L, 'why': m['reason']})
new.sort(key=lambda t: (t['days'][0], t['rel']))
curk = {(t['rel'], t['days'][0]) for t in cur}
added = [t for t in new if (t['rel'], t['days'][0]) not in curk]
print('new total', len(new), 'added vs current', len(added), 'skipped', dict(skipped))
print(collections.Counter(t['rel'].split('/')[0] for t in new))
json.dump(new, open('targets.new.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
