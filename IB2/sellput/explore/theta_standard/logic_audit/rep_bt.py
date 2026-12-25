"""剔除名单接进回测框架后的实测（IB2/scripts/engine/exclude.py）：用 bucket 里的真实数据跑一遍，看名单里的部分是不是真的读不到。只读 bucket，只打印计数、日期和已公开的回测指标。
用法 rep_bt.py eod | min | run <变体,变体>
  eod  名单里全部日线条目：同一份数据不加名单读到多少、加了读到多少（应为 0），名单以外的行是否一行不差；补回的改读了多少，没有补回文件时是否一行坏数据都不读
  min  1 分钟报价，同上，另看断档时刻的快照是不是空的（不会拿断档前的旧报价顶上）；「*」条目用 SAMPLE 里的标的查
  run  代表变体全段各跑两遍：加名单、不加名单，比逐笔成交和指标"""
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import common as C

TOP = Path(__file__).resolve().parents[5]
IB2 = TOP / 'IB2'
if __name__ == '__main__':          # 子进程（建快照的进程池）会再导入本文件，不重复装
    subprocess.run(['git', '-C', str(TOP), 'sparse-checkout', 'disable'], check=True)
    subprocess.run(['uv', 'pip', 'install', '-q', '-p', sys.executable, 'polars==2.2.0', 'numpy', 'scipy', 'tzdata', 'pyarrow'], check=True)
sys.path[:0] = [str(IB2), str(IB2 / 'download')]
import polars as pl  # noqa: E402
import thetadl  # noqa: E402

from scripts import spec  # noqa: E402
from scripts.engine import exclude as X  # noqa: E402
from scripts.engine import market as mk  # noqa: E402

DATA, NONE = IB2 / 'data', IB2 / 'data' / 'none'
SAMPLE = 'IWM SPY QQQ RUTW SOXL TQQQ'.split()
KEY = ['date', 'expiration', 'strike', 'right']


def lst(prefix):
    for r in C.listing(prefix):
        C.KNOWN[r[0]] = (r[1], r[2])
        yield r


def get(paths):
    paths = sorted(paths)
    parts = [paths[i:i + 60] for i in range(0, len(paths), 60)]
    with ThreadPoolExecutor(3) as ex:
        n = sum(len(x) for x in ex.map(lambda p: C.fetch(p, DATA), parts))
    return n, sum(C.KNOWN[p][0] for p in paths) / 1e9


def refill():
    ps = [r[0] for top in ('rebuilt/', 'refetched/', 'remapped/') for r in lst(top) if r[0].endswith('.parquet') and '_quarantine' not in r[0]]
    print('补回文件 %d 个，%.2f GB' % get(ps), flush=True)


def bad(df, scope, a, b, t0=None, t1=None, contracts=()):
    """df 里落在这一条坏掉的那部分、还能当数据用的行数。"""
    v = df.filter(pl.col('date').is_between(a, b))
    if scope == 'close_quote':
        v = v.filter(pl.col('ask') > 0)
    elif scope == 'trade':
        v = v.filter(pl.col('volume').is_not_null())
    elif scope == 'time':
        v = v.filter(pl.col('minute').is_between(t0, t1))
    elif scope.startswith('dte>='):
        v = v.filter((pl.col('expiration') - pl.col('date')).dt.total_days() >= int(scope[5:]))
    elif scope.startswith('strike%'):
        v = v.filter(pl.col('strike') % float(scope[7:]) != 0)
    elif scope == 'contracts':
        v = v.filter(pl.any_horizontal((pl.col('expiration') == c[0]) & (pl.col('strike') == c[1]) & (pl.col('right') == c[2]) for c in contracts))
    elif scope == 'add':
        return 0
    return v.height


def off(ds):
    """[(标的, Entry, 是否改读)]，「*」展开成 SAMPLE。"""
    drop, swap = X._tables(X.EXCLUDE, X.REPLACE)
    for t, sw in ((drop, False), (swap, True)):
        for (d, s), es in t.items():
            if d == ds:
                for e in es:
                    for n in SAMPLE if s == '*' else [s]:
                        yield n, e, sw, s == '*'


def same(a, b, keys):
    return a.sort(keys).equals(b.sort(keys).select(a.columns), null_equal=True)


def check(ds, endpoint, frames):
    """frames 逐个给 (标的, 文件组, 起, 止, 不加名单的研究视图 DataFrame)；逐条核对。"""
    by = defaultdict(list)
    for s, e, sw, star in off(ds):
        by[s].append((e, sw, star))
    c, by_code, wrong, hit = Counter(), defaultdict(Counter), [], set()
    keys = KEY + (['minute'] if endpoint == 'option-quote' else [])
    for sym, p, a, b, df in frames:
        es = [(e.cut(a, b), sw, star, e) for e, sw, star in by[sym] + ([x for x in by[SAMPLE[0]] if x[2]] if sym not in SAMPLE else []) if e.cut(a, b) is not None]     # 「*」条目管所有标的
        if not es:
            continue
        on = X.clean(df.lazy(), endpoint, sym, a, b, p).collect()
        keep, X.DATA = X.DATA, NONE
        none = X.clean(df.lazy(), endpoint, sym, a, b, p).collect()
        X.DATA = keep
        days = pl.any_horizontal(pl.col('date').is_between(e.start, e.end) for e, *_ in es)
        rest = df.filter(~days)
        c['名单以外的行'] += rest.height
        if not (same(rest, on.filter(~days), keys) and same(rest, none.filter(~days), keys)):
            wrong.append((sym, str(a), '名单以外的行变了'))
        if on.select(keys).is_duplicated().any() and not df.select(keys).is_duplicated().any():
            wrong.append((sym, str(a), '并入后有重复'))
        for e, sw, star, full in es:
            arg = (e.scope, e.start, e.end, e.t0, e.t1, e.contracts)
            x, y, z = bad(df, *arg), bad(on, *arg), bad(none, *arg)
            k = by_code[(e.code, '改读' if sw else '剔除', e.scope)]
            k['条'] += (full.code, full.start, full.scope, '*' if star else sym, full.t0) not in hit
            hit.add((full.code, full.start, full.scope, '*' if star else sym, full.t0))
            k['不加名单读到'] += x
            k['加名单读到'] += y
            k['没有补回文件时读到'] += z
            if (not sw and y) or z:
                wrong.append((sym, str(e.start), e.code, e.scope, x, y, z))
            if sw and e.scope != 'add' and y == 0:
                wrong.append((sym, str(e.start), e.code, e.scope, '有补回文件却没读到'))
    print('名单以外的行', f"{c['名单以外的行']:,}", '条目', len(hit))
    for k, v in sorted(by_code.items()):
        print('BT', *k, *(f'{n}={v[n]:,}' for n in ('条', '不加名单读到', '加名单读到', '没有补回文件时读到')), sep='\t')
    print('不对的', len(wrong), Counter(w[2] if len(w) == 3 else w[-1] if isinstance(w[-1], str) else '剔除后仍读到' for w in wrong))
    for w in wrong[:60]:
        print('WR', *w, sep='\t')


def eod():
    refill()
    want = defaultdict(set)
    for s, e, _, _ in off('option_eod'):
        want[s] |= set(range(e.start.year, e.end.year + 1))
    have = defaultdict(list)
    for r in lst('extra/option_eod/'):
        q = C.parse(r[0])
        if q and q['ext'] == 'parquet' and int(r[0].split('/year=')[1][:4]) in want.get(q['sym'], ()):
            have[(q['sym'], int(r[0].split('/year=')[1][:4]))].append((q['dte'], r[0]))
    print('日线文件 %d 个，%.2f GB' % get({p for v in have.values() for _, p in v}), '标的·年', len(have), '名单里没有文件的标的·年', sum(map(len, want.values())) - len(have), flush=True)

    def frames():
        for (s, y), fs in sorted(have.items()):
            p, a, b = {'max_dte': max(x for x, _ in fs)}, date(y, 1, 1), date(y, 12, 31)
            yield s, p, a, b, thetadl.load_cached('option-eod', s, p, a, b)
    check('option_eod', 'option-eod', frames())


def month(d):
    return d.year * 100 + d.month


def minute():
    refill()
    want = defaultdict(set)
    for s, e, _, _ in off('option_quote_1m'):
        want[(s, month(e.start))].add((e.start, e.scope == 'time' and e.t1))
    have = defaultdict(list)
    for r in lst('extra/option_quote_1m/'):
        q = C.parse(r[0])
        if q and q['ext'] == 'parquet' and (q['sym'], q['a']) in want:
            have[(q['sym'], q['a'])].append((q['dte'], q['win'], r[0]))
    print('标的·月', len(want), '有文件', len(have), f'{sum(C.KNOWN[x[2]][0] for v in have.values() for x in v) / 1e9:.1f} GB', flush=True)
    snap = Counter()

    def frames():
        ks = sorted(have)
        for i in range(0, len(ks), 40):
            get({x[2] for k in ks[i:i + 40] for x in have[k]})
            for s, m in ks[i:i + 40]:
                dte, win, _ = max(have[(s, m)])
                p = {'interval': '1m', 'start': win[0], 'end': win[1], 'max_dte': dte}
                for d in sorted({d for d, _ in want[(s, m)]}):
                    df = thetadl.load_cached('option-quote', s, p, d, d)
                    for t in sorted({t for x, t in want[(s, m)] if x == d and t}):
                        old = mk.asof_snapshot_lazy(df.lazy(), [t]).collect()
                        new = X.cut_minutes(mk.asof_snapshot_lazy(X.clean(df.lazy(), 'option-quote', s, d, d, p), [t]).collect(), s, d, d)
                        snap['时段末尾的快照'] += 1
                        snap['不加名单有合约'] += old.height
                        snap['加名单有合约'] += new.height
                        if new.height:
                            print('SN', s, d, t, old.height, new.height, X.entries('option_quote_1m', s, d, d)[1][:1] != [], sep='\t')
                    yield s, p, d, d, df
            shutil.rmtree(DATA / 'extra' / 'option_quote_1m')
    check('option_quote_1m', 'option-quote', frames())
    print(dict(snap))


def speed(sym, months):
    """一个月的分钟快照在 runner 上要多久（定回测能不能在时限内跑完）。"""
    import resource
    from datetime import time as clk
    get({r[0] for m in months for r in lst(f'extra/option_quote_1m/underlying={sym}/year={m[:4]}/month={m[4:]}/')})
    for m in months:
        a = date(int(m[:4]), int(m[4:]), 1)
        t0 = time.perf_counter()
        fs, todo = mk._snapshot_plan(sym, (clk(13, 30), clk(15, 50)), a, mk._month_end(a))
        for x in todo:
            mk._snapshot_month(*x)
        print('SP', sym, m, f'{time.perf_counter() - t0:.0f} s', f'{resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6:.1f} GB', len(fs), os.cpu_count(), sep='\t', flush=True)


def one(sym, d):
    """只看一个标的一天的 1 分钟报价：加名单前后各有多少合约（「add」条目：原文件只是少了合约）。"""
    d = date(int(d[:4]), int(d[4:6]), int(d[6:]))
    names = [r[0] for r in lst(f'extra/option_quote_1m/underlying={sym}/year={d.year}/month={d.month:02d}/')]
    get(set(names))
    k = KEY + ['minute']
    for g in sorted({m.groups() for m in (re.search(r'_1m_(\d{4})-(\d{4})_dte(\d+)_\d{6}\.parquet$', n) for n in names) if m}):     # 每种规格各看一遍
        p = {'interval': '1m', 'start': g[0], 'end': g[1], 'max_dte': int(g[2])}
        a = thetadl.load_cached('option-quote', sym, p, d, d)
        b = X.clean(a.lazy(), 'option-quote', sym, d, d, p).collect()
        t = ((b['expiration'] - b['date']).dt.total_days())
        print('ON', sym, d, '规格', '-'.join(g), '合约', a.select(KEY).n_unique(), '→', b.select(KEY).n_unique(), '行', a.height, '→', b.height, '到期天数', t.min(), t.max(),
              '重复', int(b.select(k).is_duplicated().sum()), '原来的行都在', a.join(b, on=k, how='anti').height == 0, sep='\t', flush=True)


def run(names):
    from scripts.__main__ import load_market
    from scripts.engine.backtest import backtest
    from scripts.evaluate.metrics import summary
    from scripts.plugin import registry
    refill()
    sts = [registry.get(n) for n in names]
    y0, y1 = spec.S0.year - 1, spec.DATA_END.year
    ps, need, tick = set(), {}, {mk.CAL_TICKER}
    for st in sts:
        tick |= set(st.tickers()) | {mk.Market.settle_ticker(s) for s in st.needs()}
        for s, n in st.needs().items():
            need[s] = need.get(s, ()) + tuple(n.minutes)
    for s, ms in need.items():
        ps |= {r[0] for r in lst(f'extra/option_eod/underlying={s}/') if y0 <= int(re.search(r'year=(\d+)', r[0])[1]) <= y1}
        if ms:
            ps |= {r[0] for r in lst(f'extra/option_quote_1m/underlying={s}/') if (m := re.search(r'year=(\d+)/month=(\d+)', r[0])) and 202011 <= int(m[1] + m[2]) <= 202609}
    for t in tick:
        ps |= {r[0] for r in lst(f"extra/yf_daily/underlying={t.replace('^', '_')}/")}
    print('回测数据 %d 个文件，%.1f GB' % get(ps), sorted(need), flush=True)
    for s in need:
        print(X.report([s]))
    for st in sts:                    # 先按平常的用法跑一遍命令行（快照由框架自己的子进程建）
        t0 = time.perf_counter()
        try:
            r = subprocess.run([sys.executable, '-B', '-m', 'scripts', 'run', st.name], cwd=IB2, timeout=600, capture_output=True, text=True)
            print('CLI', st.name, r.returncode, f'{time.perf_counter() - t0:.0f} s', r.stdout[:300].replace('\n', ' '), r.stderr[-600:], sep='\t', flush=True)
        except subprocess.TimeoutExpired as e:
            print('CLI', st.name, '超过 600 秒没跑完', str(e.stdout)[-300:], str(e.stderr)[-600:], sep='\t', flush=True)

    def build(todo):                  # 在本进程里逐月建（一个月约 1 秒、0.6 GB）：runner 上的 spawn 进程池卡住过
        for x in todo:
            mk._snapshot_month(*x)
    mk._build_snapshots = build
    out = {}
    for on in ('1', '0'):
        os.environ['IB2_EXCLUDE'] = on
        for st in sts:
            m = load_market([st])
            r = out[(st.name, on)] = backtest(st, m)
            print('RUN', st.name, '加名单' if on == '1' else '不加名单', {k: round(v, 5) if isinstance(v, float) else v for k, v in summary(r).items()}, '事件', dict(r.events.group_by('kind').len().rows()), sep='\t', flush=True)
            if on == '1':
                for s, n in st.needs().items():
                    drop, _ = X.entries('option_eod', s, spec.S0, spec.DATA_END)
                    left = [d for e in drop if e.scope in ('close_quote', 'day') for d in m.days(e.start, e.end) if m.eod_chain(s, d).filter(pl.col('ask') > 0).height]
                    dm, _ = X.entries('option_quote_1m', s, spec.S0, spec.DATA_END)
                    ls = [(e.start, t) for e in dm for t in n.minutes if (e.scope == 'day' or (e.scope == 'time' and e.t0 <= t <= e.t1)) and m.minute_chain(s, e.start, t) is not None]
                    print('MK', st.name, s, f'日线剔除 {len(drop)} 条，仍有报价的天 {len(left)}', f'分钟剔除 {len(dm)} 条，仍有快照的时刻 {len(ls)}', sep='\t')
    for st in sts:
        a, b = out[(st.name, '1')], out[(st.name, '0')]
        diff = a.trades.join(b.trades, on=a.trades.columns, how='anti', nulls_equal=True), b.trades.join(a.trades, on=a.trades.columns, how='anti', nulls_equal=True)
        eq = a.equity.join(b.equity, on='date', suffix='_b').filter(pl.col('equity') != pl.col('equity_b'))
        print('DF', st.name, '成交', a.trades.height, b.trades.height, '只在加名单', diff[0].height, '只在不加名单', diff[1].height, '净值不同的天', eq.height, '第一天', eq['date'].min(), sep='\t')
        for d in diff:
            print(d.select([c for c in d.columns if c in ('open_at', 'close_at', 'opened', 'closed', 'open_time', 'close_time', 'tag', 'kind', 'underlying', 'qty')]).head(12))


if __name__ == '__main__':
    a = sys.argv[1:]
    if a[0] == 'speed':
        speed(a[1], a[2].split(','))
    elif a[0] == 'one':
        refill()
        [one(x, a[2]) for x in a[1].split(',')]
    elif a[0] == 'run':
        run(a[1].split(','))
    else:
        {'eod': eod, 'min': minute}[a[0]]()
