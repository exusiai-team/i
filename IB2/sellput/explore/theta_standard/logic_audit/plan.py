"""列一遍 bucket，把全部文件分成扫描单元、按字节均分到各分片。只读。输出 plan/listing.tsv、plan/units_<阶段>.json。

阶段 a：一个标的一个单元——日线级数据（option_eod、option_oi、option_greeks_eod、yf_daily、12 月短块、remapped、rebuilt/option_eod）全部年份。
阶段 b：一个标的一年一个单元——盘中数据（quote_1m、quoteb_1s、trade_quote、greeks1_1m）逐月，带上同年 EOD / Greeks EOD 作对照。
阶段 c：其余全部（ohlc_1m、yf_daily、ref、rebuilt/option_quote_1m、_meta、_parts、.gaps.json、所有不认识的文件）一个作业读完。
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path

import common as C

DAILY = {'option_eod', 'option_oi', 'option_greeks_eod'}
INTRA = {'option_quote_1m', 'option_quoteb_1s', 'option_trade_quote', 'option_greeks1_1m'}


def build(rows):
    ps = []
    other = []
    for path, size, h, up in rows:
        p = C.parse(path)
        if p:
            p.update(path=path, size=size)
            ps.append(p)
        else:
            other.append((path, size))
    C.mark_covered([p for p in ps if p['ext'] == 'parquet'])
    a, b = defaultdict(list), defaultdict(list)
    for p in ps:
        if p['ext'] != 'parquet':
            continue
        if p['ds'] in DAILY:
            a[p['sym']].append(p)
        if p['ds'] in INTRA and not p['root'].startswith('rebuilt'):
            b[(p['sym'], p['a'] // 100)].append(p)
    for (sym, y), xs in b.items():       # 对照用的 EOD / Greeks EOD：当年最宽规格的主文件
        for kind in ('eod', 'greekseod'):
            c = [p for p in a.get(sym, []) if p['kind'] == kind and p['a'] // 100 == y and not p.get('cover')
                 and p['root'].startswith(('extra/', 'partial/'))]
            for r in ('extra/', 'partial/'):
                d = [p for p in c if p['root'].startswith(r)]
                if d:
                    top = max(C.rank(p) for p in d)
                    xs += [dict(p, role='ref') for p in d if C.rank(p) == top]
    return ps, other, a, b


def shard(units, n, weight):
    """按权重从大到小放进最空的分片。"""
    load = [0.0] * n
    out = [[] for _ in range(n)]
    for u in sorted(units, key=weight, reverse=True):
        i = load.index(min(load))
        out[i].append(u)
        load[i] += weight(u)
    return out, load


SLIM = ('path', 'size', 'root', 'ds', 'sym', 'kind', 'spec', 'a', 'b', 'dte', 'alldte', 'cover', 'role')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--na', type=int, default=6)
    ap.add_argument('--nb', type=int, default=8)
    ap.add_argument('--syms', default='')
    ap.add_argument('--years', default='')
    ap.add_argument('--listing', default='')
    ap.add_argument('--done', default='', help='已经扫完的单元清单目录（*.done.json），跳过')
    args = ap.parse_args()
    out = Path('plan')
    out.mkdir(exist_ok=True)
    if args.listing:
        rows = [(x[0], int(x[1]), x[2], x[3]) for x in (ln.rstrip('\n').split('\t') for ln in open(args.listing)) if x[0] != 'path']
    else:
        rows = C.listing()
    with open(out / 'listing.tsv', 'w') as f:
        f.write('path\tsize\thash\tuploaded\n')
        for r in rows:
            f.write('\t'.join(map(str, r)) + '\n')
    ps, other, a, b = build(rows)
    done = set()
    if args.done:
        for f in Path(args.done).rglob('*.done.json'):
            done |= {tuple(x) for x in json.load(open(f))}
    syms = set(args.syms.split(',')) - {''}
    years = {int(y) for y in args.years.split(',') if y}
    ua = [dict(stage='a', key=['a', s], files=[{k: p.get(k) for k in SLIM} for p in xs]) for s, xs in a.items()
          if (not syms or s in syms) and ('a', s) not in done]
    ub = [dict(stage='b', key=['b', s, y], files=[{k: p.get(k) for k in SLIM} for p in xs]) for (s, y), xs in b.items()
          if (not syms or s in syms) and (not years or y in years) and ('b', s, y) not in done]
    w = {'quoteb_1s': 1.0, 'quote_1m': 1.6, 'tq': 1.2, 'greeks1_1m': 0.5}

    def wa(u):
        return sum(p['size'] for p in u['files']) + 3e6 + 2e4 * len(u['files'])

    def wb(u):
        return sum(p['size'] * w.get(p['kind'], 0.3) for p in u['files']) + 2e6
    for tag, us, n, wt in (('a', ua, args.na, wa), ('b', ub, args.nb, wb)):
        sh, load = shard(us, n, wt)
        for i, s in enumerate(sh):
            json.dump(s, open(out / f'units_{tag}_{i}.json', 'w'))
        print(f'阶段 {tag}：{len(us)} 个单元，{sum(len(u["files"]) for u in us)} 个文件，'
              f'{sum(p["size"] for u in us for p in u["files"]) / 1e9:.1f} GB；分片负载 {[round(x / 1e9, 1) for x in load]}', flush=True)
    print(f'共 {len(rows)} 个文件；认得名字的 {len(ps)}，其余 {len(other)}', flush=True)


if __name__ == '__main__':
    main()
