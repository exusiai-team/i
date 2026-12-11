"""缺日逐条归因。输入 days.jsonl（逐文件交易日与每日行数）、listing.json、gaps/、ref/、exp_eod.json。
输出 classified.json（每条缺日一个 reason）、nodata_mid.json（序列中间的 .nodata 月）、lowrow.json（行数异常少的日子）。
复杂度 O(文件数 × 月内交易日)。"""
import json, re, os, bisect, collections, statistics
from datetime import date, timedelta
import exchange_calendars as xc, polars as pl
cal = xc.get_calendar('XNYS', start='2015-12-01', end='2026-12-31')
SESS = [int(d.strftime('%Y%m%d')) for d in cal.sessions]
HALF = {int(d.strftime('%Y%m%d')) for d in cal.early_closes}
SSET = set(SESS)
i2d = lambda v: date(v // 10000, v // 100 % 100, v % 100)
EXP = {}
for f in os.listdir('ref'):
    EXP[f.split('_')[0]] = sorted(int(x.replace('-', '')) for x in pl.read_parquet('ref/' + f)['expiration'].to_list())
for s, v in json.load(open('exp_eod.json')).items(): EXP.setdefault(s, sorted(v))
def exp_in(sym, d, n):
    e = EXP.get(sym)
    if e is None: return None
    hi = int((i2d(d) + timedelta(days=n)).strftime('%Y%m%d'))
    i = bisect.bisect_left(e, d); return i < len(e) and e[i] <= hi
last = {}
for l in open('days.jsonl', encoding='utf-8'):   # 同一路径取最后一条成功记录；都失败才记失败
    r = json.loads(l)
    if not r.get('err') or r['path'] not in last or last[r['path']].get('err'): last[r['path']] = r
rows = [r for r in last.values() if not r.get('err')]
errs = [r for r in last.values() if r.get('err')]
L = json.load(open('listing.json', encoding='utf-8'))
def meta(p):
    parts = p.split('/'); name = parts[-1]
    m = re.search(r'_(\d{6})(?:-(\d{6}))?\.(parquet|nodata)$', name)
    dm = re.search(r'_dte(\d+|None)_', name)
    return parts[1], parts[2].split('=')[1], name, int(m.group(1)), int(m.group(2) or m.group(1)), (int(dm.group(1)) if dm and dm.group(1) != 'None' else None)
have = collections.defaultdict(set)          # (ds, sym) -> 有数据的日子
for r in rows:
    ds, sym, *_ = meta(r['path']); have[(ds, sym)] |= set(r['days'])
span = {k: (min(v), max(v)) for k, v in have.items() if v}
GAP = collections.Counter()
for f in os.listdir('gaps'):
    p = f.replace('__', '/'); ds, sym = p.split('/')[1], p.split('/')[2].split('=')[1]
    for it in json.load(open('gaps/' + f, encoding='utf-8')).get('gaps', []):
        GAP[(ds, sym, int(it['date'].replace('-', '')))] += 1
def months(a, b):
    y, m = a // 100, a % 100
    while y * 100 + m <= b:
        yield y * 100 + m; m += 1
        if m > 12: y, m = y + 1, 1
miss = []
for r in rows:
    ds, sym, name, a, b, n = meta(r['path'])
    if (ds, sym) not in span: continue
    f0, f1 = span[(ds, sym)]
    lo, hi = max(a * 100 + 1, f0), min(b * 100 + 31, f1)
    i, j = bisect.bisect_left(SESS, lo), bisect.bisect_right(SESS, hi)
    dd = r['days']                                       # 已排序
    # 天数够就不逐日比；文件里可能混有休市日的行（VIX / SPX 等指数在美股假日有 GTH 成交），只数交易日
    if sum(1 for d in dd[bisect.bisect_left(dd, lo):bisect.bisect_right(dd, hi)] if d in SSET) >= j - i:
        continue
    hv = set(dd)
    for d in SESS[i:j]:                                  # 只有确有缺日的文件才逐日找缺哪天
        if d not in hv:
            miss.append(dict(ds=ds, sym=sym, day=d, path=r['path'], dte=n))
VOL = json.load(open('eodvol.json')) if os.path.exists('eodvol.json') else {}
EEXP = json.load(open('eodexp.json')) if os.path.exists('eodexp.json') else {}     # (标的, 日) → 当天 EOD 里已挂牌的最近到期日
# 公司行为：yfinance 拆股记录里的反向拆股 / 非整数调整（分拆）当天起 5 个交易日，期权改成调整后代码（如 UVXY1），原代码查不到
CA = {}
for line in open('yf_splits.txt', encoding='utf-8') if os.path.exists('yf_splits.txt') else []:
    s, rest = line.split(' ', 1)
    for item in filter(None, rest.strip().split(', ')):
        d, r = item.split(' '); r = float(r)
        if r < 1 or abs(r - round(r)) > 1e-6:
            i = bisect.bisect_left(SESS, int(d.replace('-', '')))
            for k in SESS[i:i + 5]: CA[(s, k)] = f'{d} 拆股比例 {r:g}'
OTHER = ['option_quote_1m', 'option_eod', 'option_oi', 'option_trade_quote', 'option_quoteb_1s', 'option_greeks1_1m']
SHORT = lambda o: o.replace('option_', '').replace('_1m', '').replace('trade_quote', 'tq').replace('quoteb_1s', '1s').replace('greeks1', 'greeks')
import functools
@functools.lru_cache(maxsize=None)                # 每个文件只算一次中位数
def med_rows(path):
    c = last[path].get('cnt') or {}
    v = [x for k, x in c.items() if int(k) not in HALF]
    return statistics.median(v) if v else None
# 第一步：合法空日（规格内本就不该有数据）
for m in miss:
    ds, sym, d, n = m['ds'], m['sym'], m['day'], m['dte']
    m['gaps'] = GAP.get((ds, sym, d), 0)
    m['others'] = {SHORT(o): (d in have[(o, sym)]) for o in OTHER if o != ds and (o, sym) in span and span[(o, sym)][0] <= d <= span[(o, sym)][1]}
    v = VOL.get(sym, {}).get(str(d))
    ne = EEXP.get(sym, {}).get(str(d))
    if n is not None and exp_in(sym, d, n) is False:
        m['reason'], m['legit'] = f'合法空日：dte{n} 窗口内没有到期日', True
    elif n is not None and ne is not None and (i2d(ne) - i2d(d)).days > n:
        m['reason'], m['legit'] = f'合法空日：当天已挂牌的最近到期在 {(i2d(ne) - i2d(d)).days} 天后（周度合约还没挂牌），超出 dte{n}', True
    elif (sym, d) in CA:
        m['reason'], m['legit'] = f'公司行为：{CA[(sym, d)]}，期权改为调整后代码，原代码当天查不到', True
    elif sym == 'SMCI' and 20180823 <= d <= 20200504:
        m['reason'], m['legit'] = '合法空日：SMCI 2018-08 被 Nasdaq 摘牌、2020 年重新上市前没有挂牌期权', True
    elif ds == 'option_trade_quote' and v == 0:
        m['reason'], m['legit'] = '合法空日：当天全链成交量 0（EOD）', True
    elif ds == 'option_trade_quote' and v is None and m['others'].get('quote') and (med_rows(m['path']) or 0) < 50:
        m['reason'], m['legit'] = f'疑似无成交：EOD 当天也缺，报价有，该月日中位 {int(med_rows(m["path"]) or 0)} 笔', True
    else:
        m['legit'] = False
# 第二步：真缺的按同日多少只标的、同标的同日哪些数据集也缺来归因（OI 反映前一交易日，不当作当天有交易的证据）
bad_syms = collections.defaultdict(set)
for m in miss:
    if not m['legit']: bad_syms[m['day']].add(m['sym'])
for m in miss:
    if m['legit']: continue
    ds, sym, d = m['ds'], m['sym'], m['day']
    o = {k: v for k, v in m['others'].items() if k != 'oi'}
    gone = [k for k, v in o.items() if not v]; ok = [k for k, v in o.items() if v]
    vol = VOL.get(sym, {}).get(str(d))
    tag = []
    if m['gaps']: tag.append(f'.gaps.json 当天记 {m["gaps"]} 条服务端报错')
    k = len(bad_syms[d])
    if k >= 5: tag.append(f'同日 {k} 只标的都有真缺')
    if ds == 'option_trade_quote' and vol: tag.append(f'EOD 当天成交 {vol} 张却没有逐笔')
    if not o: tag.append('同标的无其他数据集可对照')
    elif not ok: tag.append('同标的当天' + '、'.join([SHORT(ds)] + gone) + '全缺（整天没数据）')
    elif not gone: tag.append('只缺这一类，同日' + '、'.join(ok) + '都有')
    else: tag.append('同日也缺 ' + '、'.join(gone) + '；有 ' + '、'.join(ok))
    m['reason'] = '；'.join(tag)
    m['kind'] = ('服务端报错' if m['gaps'] else '多标的同日' if k >= 5 else '整天全缺' if o and not ok else '只缺一类' if o and not gone else '部分缺')
json.dump(miss, open('classified.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=0)
# 行数异常少（已知每日行数的日子，非半日市，< 该文件中位 15%）
low = []
for r in rows:
    c = {int(k): v for k, v in (r.get('cnt') or {}).items()}
    if sum(c.values()) != r.get('rows'): continue        # 有跨两天的行组没拆行数，某天的行数可能少算，这种文件不判
    c = {k: v for k, v in c.items() if k in SSET}       # 休市日的零星成交不算
    v = [x for k, x in c.items() if k not in HALF]
    if len(v) < 5: continue
    md = statistics.median(v)
    for k, x in c.items():
        if k not in HALF and x < 0.15 * md and md > 1000:
            ds, sym, *_ = meta(r['path']); low.append(dict(ds=ds, sym=sym, day=k, rows=x, median=md, gaps=GAP.get((ds, sym, k), 0), path=r['path']))
json.dump(low, open('lowrow.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=0)
# 序列中间的 .nodata 月：每个（数据集, 标的）的日子排一次序，区间里有没有数据用二分 O(log n)
SORTED = {k: sorted(v) for k, v in have.items()}
def hit(arr, lo, hi):
    i = bisect.bisect_left(arr, lo); return i < len(arr) and arr[i] <= hi
nod = []
for x in L:
    if not x['path'].endswith('.nodata'): continue
    ds, sym, name, a, b, n = meta(x['path'])
    if ds not in OTHER or (ds, sym) not in span: continue
    f0, f1 = span[(ds, sym)]
    if f0 // 100 < a and b < f1 // 100:
        nod.append(dict(ds=ds, sym=sym, ym=f'{a}-{b}', has=[o for o in OTHER if (o, sym) in SORTED and hit(SORTED[(o, sym)], a * 100 + 1, b * 100 + 31)]))
json.dump(nod, open('nodata_mid.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=0)
C = collections.Counter((m['legit'], m.get('kind') or m['reason'].split('：')[1][:12]) for m in miss)
print('files', len(rows), 'err', len(errs), 'missing file-days', len(miss))
for k, v in C.most_common(): print(' ', v, k)
print('lowrow', len(low), 'nodata-mid', len(nod))
