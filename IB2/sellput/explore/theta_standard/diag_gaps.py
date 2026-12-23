"""补漏缺口的原始返回诊断（2026-12-22，用户要从根上查为什么总是补不上）：只读，不改数据、不改清单。

12-11 起补漏每轮 0 修复，而补漏代码把 thetadl._kind 判成 nodata 的异常和空表都记成「无数据」，原始返回没留下。
这里对清单里抽出的样本，直接用 thetadatadx 的 MarketDataView（不经 thetadl 包装），逐个记下原始结果：
行数、返回了哪几天，或者异常类型和原文。每个样本同时问「缺的那天」和「相邻正常的一天」，并换多种请求方式：
  全链 EOD（*、max_dte）/ 多日区间 EOD / 单到期日 EOD / 持仓量（全链、单到期日）/ Greeks EOD /
  1 分钟报价（单到期日、全链 max_dte）/ 逐笔成交 / 成交+报价 / 1 分钟 OHLC / 当天合约清单（trade、quote）/
  该到期日的有数据日期清单（trade、quote）。
部分缺失（逐合约）样本：原请求、去掉时间窗、换间隔、逐笔、OHLC、日期清单，和相邻正常日。
每条结果打一行 DIAG {json}；汇总存 bucket（DIAG_MARK），存过就不再跑（改 DIAG_ID 重跑）。"""
from __future__ import annotations

import json
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import repair

R, T = repair.R, repair.T
DIAG_ID = '2026-12-22o'   # k：零星缺日第二遍（前一天、后一天分开比，只认同根代码）；j：零星缺日找新代码 / 调整代码、flat files 实测；i：拿掉 g 误加的周末条目，重算准确数字；h：持仓量日期含义 + g 的结果按日期汇总；g：全库逐日扫 EOD / OI 找漏登记的缺日，问 ThetaData 拿得到就进补漏清单；f：Greeks 一阶逐列对照、MARA 2020-01-13 成交+报价还原试验；e：加 Greeks 一阶的 tick 还原；d：c 再跑一遍（验证日也往后找）并读回核对还原文件；c：整天缺失逐条分类 + 部分缺失 tick 还原（rebuild_tick）；a：各种请求方式的原始返回（12-22 13:16 台北）；b：逐笔还原 1 分钟验证、整天缺失补充请求
DIAG_MARK = f'_meta/repair/diag_{DIAG_ID}.md'
DIAG_JSON = f'_meta/repair/diag_{DIAG_ID}.json'
TIMEOUT_MS = 90_000


def ds(d: date) -> str:
    return d.strftime('%Y%m%d')


def weekday_step(d: date, step: int, skip: set) -> date:
    x = d + timedelta(days=step)
    while x.weekday() >= 5 or x in skip or (x.month, x.day) in ((1, 1), (7, 4), (12, 25)) \
            or (x.month == 9 and x.weekday() == 0 and x.day <= 7):      # 劳动节
        x += timedelta(days=step)
    return x


def outcome(fn) -> dict:
    """调一次，记原始结果：行数、返回的日子（最多 8 个）、前几列名；或异常类型、_kind、原文。"""
    import polars as pl
    t = time.time()
    try:
        r = fn()
        df = r.to_polars() if hasattr(r, 'to_polars') else pl.DataFrame(r)
        out = dict(ok=True, rows=df.height, cols=df.columns[:10])
        for c in ('date', 'created'):
            if c in df.columns and df.height:
                v = sorted({str(x)[:10] for x in df[c].unique().to_list()})
                out['days'] = v[:8] + (['…'] if len(v) > 8 else [])
                break
        if 'expiration' in df.columns and df.height:
            out['exps'] = df['expiration'].n_unique()
    except Exception as e:  # noqa: BLE001
        out = dict(ok=False, kind=T._kind(e), err=f'{type(e).__name__}: {str(e)[:300]}')
    out['s'] = round(time.time() - t, 2)
    return out


class Diag:
    def __init__(self, client):
        self.c, self.md = client, client._raw_md
        self.exps: dict[str, list[date]] = {}

    def expirations(self, sym):
        if sym not in self.exps:
            v = self.c.option_list_expirations(sym)['expiration'].to_list()
            self.exps[sym] = sorted(date(int(str(x).replace('-', '')[:4]), int(str(x).replace('-', '')[4:6]),
                                         int(str(x).replace('-', '')[6:8])) for x in v)
        return self.exps[sym]

    def near(self, sym, d, after_days=0):
        return next((e for e in self.expirations(sym) if e >= d + timedelta(days=after_days)), None)

    def day_probes(self, sym: str, d: date, max_dte: int) -> dict:
        md, s = self.md, ds(d)
        e = self.near(sym, d)
        e2 = self.near(sym, d, 20)
        es = ds(e) if e else '*'
        to = dict(timeout_ms=TIMEOUT_MS)
        p = {
            'eod*': lambda: md.option_history_eod(sym, '*', s, s, max_dte=max_dte, **to),
            'eod*区间±3': lambda: md.option_history_eod(sym, '*', ds(d - timedelta(3)), ds(d + timedelta(3)), max_dte=max_dte, **to),
            'eod*无max_dte': lambda: md.option_history_eod(sym, '*', s, s, **to),
            'eod单到期': lambda: md.option_history_eod(sym, es, s, s, **to),
            'eod单到期区间±7': lambda: md.option_history_eod(sym, es, ds(d - timedelta(7)), ds(d + timedelta(7)), **to),
            'oi*': lambda: md.option_history_open_interest(sym, '*', date=s, max_dte=max_dte, **to),
            'oi单到期': lambda: md.option_history_open_interest(sym, es, date=s, **to),
            'oi单到期区间±7': lambda: md.option_history_open_interest(sym, es, start_date=ds(d - timedelta(7)),
                                                                     end_date=ds(d + timedelta(7)), **to),
            'greeks_eod单到期': lambda: md.option_history_greeks_eod(sym, es, s, s, **to),
            'quote1m单到期': lambda: md.option_history_quote(sym, es, interval='1m', date=s, **to),
            'quote1m*dte10': lambda: md.option_history_quote(sym, '*', interval='1m', date=s, max_dte=10, **to),
            'quote1h单到期': lambda: md.option_history_quote(sym, es, interval='1h', date=s, **to),
            'trade单到期': lambda: md.option_history_trade(sym, es, date=s, **to),
            'tq单到期': lambda: md.option_history_trade_quote(sym, es, date=s, use_time_based_trade_quote=False, **to),
            'ohlc1m单到期': lambda: md.option_history_ohlc(sym, es, date=s, interval='1m', **to),
            '合约清单trade': lambda: md.option_list_contracts('trade', s, symbol=sym, **to),
            '合约清单quote': lambda: md.option_list_contracts('quote', s, symbol=sym, **to),
        }
        if e2 and e2 != e:
            p['eod远到期'] = lambda: md.option_history_eod(sym, ds(e2), s, s, **to)
        out = {k: outcome(f) for k, f in p.items()}
        for rt in ('trade', 'quote'):
            r = outcome(lambda: md.option_list_dates(rt, sym, es, **to))
            if r.get('ok'):
                try:
                    v = {str(x).replace('-', '')[:8] for x in self.c._df(md.option_list_dates(rt, sym, es, **to))
                         .to_series(0).to_list()}
                    r = dict(ok=True, has_day=s in v, n=len(v))
                except Exception as ex:  # noqa: BLE001
                    r = dict(ok=False, err=str(ex)[:120])
            out[f'日期清单{rt}'] = r
        out['_exp'] = es
        return out

    def contract_probes(self, sym, d, e, right, k, params) -> dict:
        md, s, es = self.md, ds(d), ds(e)
        rt = {'C': 'call', 'P': 'put', 'call': 'call', 'put': 'put'}.get(right, 'both')
        kk = f'{float(k):.3f}'
        to = dict(timeout_ms=TIMEOUT_MS)
        st, en = T._hms(params.get('start', '0930')), T._hms(params.get('end', '1600'))
        iv = params.get('interval', '1m')
        p = {
            '原请求': lambda: md.option_history_quote(sym, es, interval=iv, date=s, strike=kk, right=rt,
                                                    start_time=st, end_time=en, **to),
            '不限时间窗': lambda: md.option_history_quote(sym, es, interval=iv, date=s, strike=kk, right=rt, **to),
            '双边': lambda: md.option_history_quote(sym, es, interval=iv, date=s, strike=kk, right='both', **to),
            'tick报价': lambda: md.option_history_quote(sym, es, interval='tick', date=s, strike=kk, right=rt, **to),
            '1h报价': lambda: md.option_history_quote(sym, es, interval='1h', date=s, strike=kk, right=rt, **to),
            '整到期1m': lambda: md.option_history_quote(sym, es, interval='1m', date=s, **to),
            '逐笔': lambda: md.option_history_trade(sym, es, date=s, strike=kk, right=rt, **to),
            'eod': lambda: md.option_history_eod(sym, es, s, s, strike=kk, right=rt, **to),
            'ohlc1m': lambda: md.option_history_ohlc(sym, es, date=s, strike=kk, right=rt, interval='1m', **to),
        }
        out = {kx: outcome(f) for kx, f in p.items()}
        r = outcome(lambda: md.option_list_dates('quote', sym, es, strike=kk, right=rt, **to))
        if r.get('ok'):
            v = {str(x).replace('-', '')[:8] for x in
                 self.c._df(md.option_list_dates('quote', sym, es, strike=kk, right=rt, **to)).to_series(0).to_list()}
            r = dict(ok=True, has_day=s in v, n=len(v))
        out['日期清单quote'] = r
        return out


def pick_days(state: list[dict], n_per: int = 1) -> list[dict]:
    """整天缺失抽样：按（日期簇，端点）各取 n_per 个；2019-08 那周每个端点另取一个指数、一个 ETF。"""
    def cluster(t):
        d, sym = t['days'][0], t['rel'].split('/')[1].split('=', 1)[1]
        if d.startswith('2019-08'):
            return '2019-08'
        if sym == 'MARA':
            return 'MARA-' + d[:4]
        return d[:7]
    seen, out = defaultdict(int), []
    for t in sorted(state, key=lambda t: (t['days'][0], t['rel'])):
        sym = t['rel'].split('/')[1].split('=', 1)[1]
        ep = T._parse_name(sym, t['rel'].rsplit('/', 1)[1][:-len('.parquet')])[0]
        key = (cluster(t), ep)
        if seen[key] < n_per:
            seen[key] += 1
            out.append({**t, 'sym': sym, 'ep': ep})
    return out


def run(api, client, log=print, deadline_s: float = 840) -> dict:
    t0 = time.time()
    dg = Diag(client)
    state = repair.load_state(api, log)
    p = repair.WORK / 'gaps_diag.json'
    api.download_bucket_files(repair.BUCKET, [(repair.GAPS_STATE, p)], raise_on_missing_files=True)
    gaps = json.loads(p.read_text(encoding='utf-8'))
    try:
        from importlib.metadata import version
        log(f'DIAG 版本 thetadatadx-py {version("thetadatadx-py")}；订阅 {dict(client._client.subscription_info())}')
    except Exception as e:  # noqa: BLE001
        log(f'DIAG 版本读不出 {e}')
    days = pick_days(state)
    gap_days = defaultdict(set)
    for t in state:
        gap_days[t['rel'].split('/')[1].split('=', 1)[1]].add(date.fromisoformat(t['days'][0]))
    jobs = []           # (标签, 函数)
    done_keys = set()
    for t in days:
        sym, d = t['sym'], date.fromisoformat(t['days'][0])
        _, params, _ = T._parse_name(sym, t['rel'].rsplit('/', 1)[1][:-len('.parquet')])
        prev, nxt = weekday_step(d, -1, gap_days[sym]), weekday_step(d, 1, gap_days[sym])
        jobs.append((('原请求', t['rel'], str(d)), lambda sym=sym, d=d, t=t, params=params:
                     outcome(lambda: T.ENDPOINTS[t['ep']](client, sym, d, d, dict(params)))))
        jobs.append((('原请求', t['rel'], str(prev)), lambda sym=sym, d=prev, t=t, params=params:
                     outcome(lambda: T.ENDPOINTS[t['ep']](client, sym, d, d, dict(params)))))
        mx = params.get('max_dte') or 45
        for dd, tag in ((d, '缺'), (prev, '前'), (nxt, '后')):
            if (sym, dd) in done_keys:
                continue
            done_keys.add((sym, dd))
            jobs.append((('当天', sym, str(dd), tag), lambda sym=sym, dd=dd, mx=mx: dg.day_probes(sym, dd, mx)))
    for g in sorted(gaps, key=lambda g: (g['rel'], g['date']))[::max(1, len(gaps) // 6)][:6]:
        sym = g['rel'].split('/')[1].split('=', 1)[1]
        _, params, _ = T._parse_name(sym, g['rel'].rsplit('/', 1)[1][:-len('.parquet')])
        d, e = date.fromisoformat(g['date']), date.fromisoformat(g['expiration'])
        prev = weekday_step(d, -1, set())
        for dd, tag in ((d, '缺'), (prev, '前')):
            jobs.append((('合约', g['rel'], str(dd), tag, g['expiration'], g['right'], g['strike']),
                         lambda sym=sym, dd=dd, e=e, g=g, params=params:
                         dg.contract_probes(sym, dd, e, g['right'], g['strike'], params)))
    log(f'DIAG 样本：整天 {len(days)} 个目标，{len(jobs)} 组请求，部分缺失 {min(6, len(gaps))} 个')
    results = []

    def go(job):
        label, fn = job
        if time.time() - t0 > deadline_s:
            return label, {'_skip': '到时没问'}
        try:
            return label, fn()
        except Exception as e:  # noqa: BLE001
            return label, {'_err': f'{type(e).__name__}: {str(e)[:200]}'}
    with ThreadPoolExecutor(4) as ex:
        for label, r in ex.map(go, jobs):
            results.append(dict(label=list(label), r=r))
            log('DIAG ' + json.dumps(dict(label=list(label), r=r), ensure_ascii=False, default=str))
    md = summarize(results, days)
    return dict(results=results, md=md, elapsed=round(time.time() - t0))


def short(r: dict) -> str:
    if not isinstance(r, dict):
        return str(r)[:40]
    if r.get('ok'):
        if 'has_day' in r:
            return f"{'有' if r['has_day'] else '无'}这天/{r['n']}"
        return f"{r['rows']}行" + (f"·{len(r.get('days', []))}天" if r.get('days') else '')
    if '_skip' in r:
        return '没问'
    return f"✗{r.get('kind', '')}:{(r.get('err') or r.get('_err') or '')[:45]}"


def summarize(results, days) -> str:
    lines = [f'### 补漏缺口原始返回诊断 {DIAG_ID}', '']
    lines.append('**整天缺失：原请求（缺的那天 vs 前一个正常日）**')
    lines.append('')
    for x in results:
        lb, r = x['label'], x['r']
        if lb[0] == '原请求':
            lines.append(f"- {lb[1].rsplit('/', 1)[1]} {lb[2]}：{short(r)}")
    lines += ['', '**同一标的当天各种请求（缺 / 前 / 后）**', '']
    by = defaultdict(dict)
    keys = []
    for x in results:
        lb, r = x['label'], x['r']
        if lb[0] == '当天':
            by[lb[1]][(lb[2], lb[3])] = r
            for k in r:
                if not k.startswith('_') and k not in keys:
                    keys.append(k)
    for sym, m in by.items():
        lines.append(f'- **{sym}**')
        for (d, tag), r in sorted(m.items()):
            lines.append(f"  - {tag} {d}（到期 {r.get('_exp', '')}）：" + '；'.join(f'{k} {short(r[k])}' for k in keys if k in r)
                         + (f" {r.get('_err', '')}{r.get('_skip', '')}" if '_err' in r or '_skip' in r else ''))
    lines += ['', '**部分缺失（逐合约）**', '']
    for x in results:
        lb, r = x['label'], x['r']
        if lb[0] == '合约':
            lines.append(f"- {lb[1].rsplit('/', 1)[1]} {lb[3]} {lb[2]} 到期 {lb[4]} {lb[5]} {lb[6]}："
                         + '；'.join(f'{k} {short(v)}' for k, v in r.items()))
    return '\n'.join(lines)


# ------------------------------------------------------------------ 第二阶段（2026-12-22b）
# a 的结论：部分缺失的合约·日，1m / 1h 汇总报价服务端报 Corrupt / InvalidArgument，但 tick 逐笔报价拿得到；
# 整天缺失那天所有单日请求（EOD、OI、Greeks EOD、报价、成交、OHLC、当天合约清单）都 NotFound，日期清单却说有。
# b：① 用相邻正常日验证「tick → 1 分钟」还原规则和官方 1m 是否逐值一致（两种取法：时刻点及以前最后一笔 / 时刻点以前）；
#    ② 整天缺失再试 tick、1s、at_time、多日区间（报价、成交、OHLC、Greeks EOD）、全市场当天合约清单。

QCOLS = ('bid', 'ask', 'bid_size', 'ask_size', 'bid_exchange', 'ask_exchange', 'bid_condition', 'ask_condition')


def asof_minutes(tick, grid_ms: list[int], strict: bool):
    """tick 报价（ms_of_day 升序）按每个时刻点取「该时刻（含 / 不含）以前最后一笔」，返回与官方 1m 同列的行。"""
    import polars as pl
    t = tick.sort('ms_of_day', maintain_order=True)
    g = pl.DataFrame({'ms_of_day': grid_ms}, schema={'ms_of_day': t.schema['ms_of_day']})
    if strict:
        t = t.with_columns((pl.col('ms_of_day') + 1).alias('ms_of_day'))
    keep = [c for c in t.columns if c != 'ms_of_day']
    out = g.join_asof(t.rename({c: f'_{c}' for c in keep}), on='ms_of_day', strategy='backward')
    return out.rename({f'_{c}': c for c in keep})


def compare(official, rebuilt) -> dict:
    import polars as pl
    cols = [c for c in QCOLS if c in official.columns and c in rebuilt.columns]
    a = official.sort('ms_of_day').select('ms_of_day', *cols)
    b = rebuilt.sort('ms_of_day').select('ms_of_day', *cols)
    j = a.join(b, on='ms_of_day', how='left', suffix='_r')
    res = dict(rows=a.height, cols=cols)
    allm = pl.lit(True)
    for c in cols:
        m = (pl.col(c) == pl.col(f'{c}_r')).fill_null(False) | (pl.col(c).is_null() & pl.col(f'{c}_r').is_null())
        res[c] = round(j.select(m.mean()).item(), 4)
        allm = allm & m
    res['全列一致'] = round(j.select(allm.mean()).item(), 4)
    return res


def rebuild_probe(dg: Diag, sym, d: date, e: date, right, k, params, official_day: date | None) -> dict:
    """在 official_day（相邻正常日）验证还原规则；再在缺的那天 d 还原，报行数。"""
    import polars as pl
    md, es = dg.md, ds(e)
    rt = {'C': 'call', 'P': 'put', 'call': 'call', 'put': 'put'}.get(right, 'both')
    kk = f'{float(k):.3f}'
    st, en = T._hms(params.get('start', '0930')), T._hms(params.get('end', '1600'))
    to = dict(timeout_ms=TIMEOUT_MS)
    out = {}

    def tick(day):
        return dg.c._df(md.option_history_quote(sym, es, interval='tick', date=ds(day), strike=kk, right=rt, **to))

    def grid(day):
        a, b = (int(x[:2]) * 3600 + int(x[3:5]) * 60 for x in (st, en))
        return list(range(a * 1000, b * 1000 + 1, 60_000))
    if official_day:
        try:
            off = dg.c._df(md.option_history_quote(sym, es, interval='1m', date=ds(official_day), strike=kk, right=rt,
                                                   start_time=st, end_time=en, **to))
            tk = tick(official_day)
            out['验证日'] = str(official_day)
            out['官方列'] = off.columns
            out['tick列'] = tk.columns
            out['tick首末'] = [int(tk['ms_of_day'].min()), int(tk['ms_of_day'].max())] if tk.height else None
            for strict in (False, True):
                rb = asof_minutes(tk.select([c for c in tk.columns]), grid(official_day), strict)
                # 多合约（right=both）要按合约分别取：这里按 right 分组
                if 'right' in tk.columns and tk['right'].n_unique() > 1:
                    parts = []
                    for r in sorted(tk['right'].unique().to_list()):
                        x = asof_minutes(tk.filter(pl.col('right') == r), grid(official_day), strict)
                        parts.append(x)
                    rb = pl.concat(parts)
                    cmp = {}
                    for r in sorted(tk['right'].unique().to_list()):
                        cmp[r] = compare(off.filter(pl.col('right') == r), rb.filter(pl.col('right') == r))
                    out['含' if not strict else '不含'] = cmp
                else:
                    out['含' if not strict else '不含'] = compare(off, rb)
            out['官方行数'] = off.height
        except Exception as ex:  # noqa: BLE001
            out['验证出错'] = f'{type(ex).__name__}: {str(ex)[:200]}'
    try:
        tk = tick(d)
        out['缺日tick行数'] = tk.height
        out['缺日tick首末'] = [int(tk['ms_of_day'].min()), int(tk['ms_of_day'].max())] if tk.height else None
    except Exception as ex:  # noqa: BLE001
        out['缺日tick'] = f'{type(ex).__name__}: {str(ex)[:200]}'
    return out


def day_probes_b(dg: Diag, sym: str, d: date) -> dict:
    md, s = dg.md, ds(d)
    e = dg.near(sym, d)
    es = ds(e) if e else '*'
    to = dict(timeout_ms=TIMEOUT_MS)
    a1, b1 = ds(d - timedelta(1)), ds(d + timedelta(1))
    p = {
        'tick报价单到期': lambda: md.option_history_quote(sym, es, interval='tick', date=s, **to),
        '1s报价单到期': lambda: md.option_history_quote(sym, es, interval='1s', date=s, **to),
        '5m报价单到期': lambda: md.option_history_quote(sym, es, interval='5m', date=s, **to),
        'at_time 12:00': lambda: md.option_at_time_quote(sym, es, s, s, '12:00:00', **to),
        '报价多日1m': lambda: md.option_history_quote(sym, es, interval='1m', start_date=a1, end_date=b1, **to),
        '成交多日': lambda: md.option_history_trade(sym, es, start_date=a1, end_date=b1, **to),
        'OHLC多日1m': lambda: md.option_history_ohlc(sym, es, start_date=a1, end_date=b1, interval='1m', **to),
        'GreeksEOD多日': lambda: md.option_history_greeks_eod(sym, es, a1, b1, **to),
        'IV单到期1m': lambda: md.option_history_greeks_implied_volatility(sym, es, date=s, interval='1m', **to),
        '全市场合约quote': lambda: md.option_list_contracts('quote', s, **to),
        '全市场合约trade': lambda: md.option_list_contracts('trade', s, **to),
    }
    out = {k: outcome(f) for k, f in p.items()}
    out['_exp'] = es
    return out


def run_b(api, client, log=print, deadline_s: float = 840) -> dict:
    t0 = time.time()
    dg = Diag(client)
    state = repair.load_state(api, log)
    p = repair.WORK / 'gaps_diag.json'
    api.download_bucket_files(repair.BUCKET, [(repair.GAPS_STATE, p)], raise_on_missing_files=True)
    gaps = json.loads(p.read_text(encoding='utf-8'))
    try:
        from importlib.metadata import version
        log(f'DIAG 版本 thetadatadx-py {version("thetadatadx-py")}')
    except Exception:  # noqa: BLE001
        pass
    jobs = []
    picked = sorted(gaps, key=lambda g: (g['rel'], g['date']))
    picked = picked[::max(1, len(picked) // 12)][:12]
    for g in picked:
        sym = g['rel'].split('/')[1].split('=', 1)[1]
        _, params, _ = T._parse_name(sym, g['rel'].rsplit('/', 1)[1][:-len('.parquet')])
        d, e = date.fromisoformat(g['date']), date.fromisoformat(g['expiration'])
        prev = weekday_step(d, -1, set())
        jobs.append((('还原', g['rel'], g['date'], g['expiration'], g['right'], g['strike'], g.get('check')),
                     lambda sym=sym, d=d, e=e, g=g, params=params, prev=prev:
                     rebuild_probe(dg, sym, d, e, g['right'], g['strike'], params, prev)))
    seen = set()
    for t in pick_days(state):
        sym, d = t['sym'], date.fromisoformat(t['days'][0])
        if (sym, d) in seen:
            continue
        seen.add((sym, d))
        jobs.append((('整天b', sym, str(d)), lambda sym=sym, d=d: day_probes_b(dg, sym, d)))
    # 全市场合约清单的对照：一个缺的日子的前一天
    jobs.append((('整天b', 'SPY', '2019-08-23'), lambda: day_probes_b(dg, 'SPY', date(2019, 8, 23))))
    log(f'DIAG b：{len(jobs)} 组')
    results = []

    def go(job):
        label, fn = job
        if time.time() - t0 > deadline_s:
            return label, {'_skip': '到时没问'}
        try:
            return label, fn()
        except Exception as ex:  # noqa: BLE001
            return label, {'_err': f'{type(ex).__name__}: {str(ex)[:200]}'}
    with ThreadPoolExecutor(4) as ex:
        for label, r in ex.map(go, jobs):
            results.append(dict(label=list(label), r=r))
            log('DIAG ' + json.dumps(dict(label=list(label), r=r), ensure_ascii=False, default=str))
    lines = [f'### 补漏缺口原始返回诊断 {DIAG_ID}', '', '**部分缺失：tick 还原 1 分钟（相邻正常日逐值对照官方 1m）**', '']
    for x in results:
        lb, r = x['label'], x['r']
        if lb[0] == '还原':
            lines.append(f"- {lb[1].rsplit('/', 1)[1]} {lb[2]} 到期 {lb[3]} {lb[4]} {lb[5]}：" + json.dumps(
                {k: v for k, v in r.items() if k not in ('官方列', 'tick列')}, ensure_ascii=False, default=str))
    lines += ['', '**整天缺失补充请求**', '']
    for x in results:
        lb, r = x['label'], x['r']
        if lb[0] == '整天b':
            lines.append(f"- {lb[1]} {lb[2]}（到期 {r.get('_exp', '')}）：" + '；'.join(
                f'{k} {short(v)}' for k, v in r.items() if not k.startswith('_')) + str(r.get('_err', '')))
    cols = next((x['r'] for x in results if x['label'][0] == '还原' and '官方列' in x['r']), {})
    if cols:
        lines += ['', f"官方 1m 列：{cols.get('官方列')}；tick 列：{cols.get('tick列')}"]
    return dict(results=results, md='\n'.join(lines), elapsed=round(time.time() - t0))


# ------------------------------------------------------------------ 第三阶段（2026-12-22c）：整天缺失逐条分类
CATS = {
    'hole': 'ThetaData 那天整只标的都没有（报价、成交、EOD、OI、Greeks 单日都 NotFound，当天合约清单里没有这只）',
    'notrade': '那天这只标的没有任何期权成交（成交类文件本来就该是空的）',
    'nooi': '那天只缺持仓量（其余数据都在；持仓量只能由 OPRA 发布，别处拿不到）',
    'noeod': '那天只缺 EOD（报价在）',
    'now': '现在拿得到了（补漏下一遍会补上）',
    'other': '其它（见明细）',
}


def classify(api, client, log=print, deadline_s: float = 600) -> dict:
    t0 = time.time()
    md = client._raw_md
    state = repair.load_state(api, log)
    cache, lock = {}, __import__('threading').Lock()
    to = dict(timeout_ms=TIMEOUT_MS)

    def ask(key, fn):
        with lock:
            if key in cache:
                return cache[key]
        r = outcome(fn)
        with lock:
            cache[key] = r
        return r

    def one(t):
        if time.time() - t0 > deadline_s:
            return dict(t=t, cat='other', why='到时没问')
        sym = t['rel'].split('/')[1].split('=', 1)[1]
        name = t['rel'].rsplit('/', 1)[1]
        ep, params, _ = T._parse_name(sym, name[:-len('.parquet')])
        d = date.fromisoformat(t['days'][0])
        s = ds(d)
        q = ask(('cq', sym, s), lambda: md.option_list_contracts('quote', s, symbol=sym, **to))
        tr = ask(('ct', sym, s), lambda: md.option_list_contracts('trade', s, symbol=sym, **to))
        info = dict(t=t, sym=sym, ep=ep, day=str(d), quote=short(q), trade=short(tr))
        nf = lambda r: (not r.get('ok')) and r.get('kind') == 'nodata'          # noqa: E731
        if nf(q):
            return {**info, 'cat': 'hole'}
        if not q.get('ok'):
            return {**info, 'cat': 'other', 'why': '合约清单出错'}
        if ep in ('option-trade-quote',) and nf(tr):
            return {**info, 'cat': 'notrade'}
        if ep == 'option-oi':
            r = ask(('oi', sym, s), lambda: md.option_history_open_interest(sym, '*', date=s, **to))
            info['oi'] = short(r)
            return {**info, 'cat': 'nooi' if nf(r) else ('now' if r.get('ok') else 'other')}
        if ep in ('option-eod', 'option-greeks-eod'):
            r = ask(('eod', sym, s), lambda: md.option_history_eod(sym, '*', s, s, **to))
            info['eod'] = short(r)
            return {**info, 'cat': 'noeod' if nf(r) else ('now' if r.get('ok') else 'other')}
        r = outcome(lambda: T.ENDPOINTS[ep](client, sym, d, d, dict(params)))
        info['exact'] = short(r)
        return {**info, 'cat': 'now' if r.get('ok') and r.get('rows') else 'other'}
    with ThreadPoolExecutor(4) as ex:
        rows = list(ex.map(one, state))
    for r in rows:
        log('CLASS ' + json.dumps({k: v for k, v in r.items() if k != 't'} | {'rel': r['t']['rel']}, ensure_ascii=False))
    cnt = defaultdict(lambda: defaultdict(int))
    for r in rows:
        cnt[r['cat']][r.get('ep', '?')] += 1
    holes = defaultdict(set)
    for r in rows:
        if r['cat'] == 'hole':
            holes[r['day']].add(r['sym'])
    lines = ['**整天缺失逐条分类**（共 %d 条）' % len(rows), '']
    for c, m in cnt.items():
        lines.append(f"- {CATS[c]}：{sum(m.values())} 条（" + '，'.join(f'{k} {n}' for k, n in sorted(m.items())) + '）')
    lines += ['', '整只标的整天没有的日子：']
    for d in sorted(holes):
        lines.append(f"- {d}：{len(holes[d])} 只（{'、'.join(sorted(holes[d]))}）")
    other = [r for r in rows if r['cat'] == 'other']
    if other:
        lines += ['', '其它明细（前 30 条）：']
        for r in other[:30]:
            lines.append(f"- {r['t']['rel'].rsplit('/', 1)[1]} {r['t']['days'][0]}：" +
                         '；'.join(f'{k} {r[k]}' for k in ('quote', 'trade', 'oi', 'eod', 'exact', 'why') if k in r))
    return dict(rows=rows, md='\n'.join(lines), elapsed=round(time.time() - t0))


def run_c(api, client, log=print, deadline_s: float = 1500) -> dict:
    import rebuild_tick
    t0 = time.time()
    c = classify(api, client, log, deadline_s=min(600, deadline_s * 0.4))
    b = rebuild_tick.run(api, client, log, deadline_s=max(300, deadline_s - (time.time() - t0)))
    st = b['stat']
    lines = [f'### 补漏缺口诊断与还原 {DIAG_ID}', '', c['md'], '',
             f"**部分缺失：tick 逐笔还原**（共 {len(b['records'])} 条，写进 {b['files']} 个还原文件，放在 bucket rebuilt/ 下，官方文件没动）", '']
    lines += [f'- {k}：{n}' for k, n in sorted(st.items(), key=lambda x: -x[1])]
    ok = [r for r in b['records'] if r.get('status') == '已还原']
    if ok:
        ms = sorted(r['check_match'] for r in ok)
        lines.append(f"- 还原条目在相邻正常日的逐值一致率：最低 {ms[0]}，中位 {ms[len(ms) // 2]}，最高 {ms[-1]}")
    bad = [r for r in b['records'] if r.get('status') != '已还原']
    if bad:
        lines += ['', '没还原的（前 20 条）：']
        lines += [f"- {r['rel'].rsplit('/', 1)[1]} {r['date']}：{r.get('status')}" for r in bad[:20]]
    lines.append(f"- 读回核对：{b['checked']} 条还原条目从 bucket 读回，" +
                 ('行数全部一致' if not b['readback'] else f"{len(b['readback'])} 条不一致：{b['readback'][:5]}"))
    if b['upload_bad']:
        lines.append(f"\n**上传后远端大小不符**：{b['upload_bad'][:5]}")
    return dict(results=dict(classify=[{k: v for k, v in r.items()} for r in c['rows']],
                             rebuild=[{k: v for k, v in r.items() if k != '_df'} for r in b['records']]),
                md='\n'.join(lines), elapsed=round(time.time() - t0))


# ------------------------------------------------------------------ 第六阶段（2026-12-22f）
def greeks_cols(client, sym, e: date, d: date, v: date, right, k, params) -> dict:
    """Greeks 一阶：在验证日 v 逐列对照「tick 按时刻点取」和官方 1m；再看官方 1m 每行的 ms_of_day 与 tick 行的关系。"""
    import polars as pl
    import rebuild_tick as RB
    md, es, kk = client._raw_md, ds(e), f'{float(k):.3f}'
    rt = {'C': 'call', 'P': 'put'}.get(right, right)
    st, en = T._hms(params.get('start', '0930')), T._hms(params.get('end', '1615'))
    off = client._df(md.option_history_greeks_first_order(sym, es, interval='1m', date=ds(v), strike=kk, right=rt,
                                                          start_time=st, end_time=en, timeout_ms=TIMEOUT_MS))
    tk = client._df(md.option_history_greeks_first_order(sym, es, interval='tick', date=ds(v), strike=kk, right=rt,
                                                         start_time='00:00:00', end_time=en, timeout_ms=TIMEOUT_MS))
    rb, _ = RB.asof(tk, RB.grid(params), off.head(0))
    keys = ['ms_of_day']
    j = off.join(rb, on=keys, how='left', suffix='_r')
    per = {}
    for c in off.columns:
        if c in keys or f'{c}_r' not in j.columns:
            continue
        a, b = pl.col(c), pl.col(f'{c}_r')
        m = (a == b) if off.schema[c] in (pl.String, pl.Utf8) else ((a - b).abs() <= 1e-9 * (a.abs() + 1))
        per[c] = round(j.select(m.fill_null(False).mean()).item(), 4)
    out = dict(cols=off.columns, tick_cols=tk.columns, per_col=per, off_rows=off.height, tick_rows=tk.height,
               off_sample=off.head(3).to_dicts(), tick_sample=tk.head(3).to_dicts())
    return out


def mara_tq(client) -> dict:
    """MARA 2020-01-13：成交接口有 1 笔，成交+报价接口无数据。拿这笔成交、该合约 tick 报价，
    并在有成交+报价数据的日子看官方成交+报价的列和配对方式。"""
    md = client._raw_md
    out = {}
    tr = client._df(md.option_history_trade('MARA', '*', date='20200113', start_time='00:00:00', end_time='23:59:59',
                                            timeout_ms=TIMEOUT_MS))
    out['trade'] = tr.to_dicts()
    for d in ('20200108', '20200114', '20200115', '20200116', '20200117', '20200121'):
        try:
            tq = client._df(md.option_history_trade_quote('MARA', '*', date=d, start_time='09:30:00', end_time='16:15:00',
                                                          exclusive=True, use_time_based_trade_quote=False, timeout_ms=TIMEOUT_MS))
            out['tq_day'] = d
            out['tq_cols'] = tq.columns
            out['tq_sample'] = tq.head(3).to_dicts()
            t2 = client._df(md.option_history_trade('MARA', '*', date=d, timeout_ms=TIMEOUT_MS))
            out['trade_same_day'] = t2.head(3).to_dicts()
            break
        except Exception as ex:  # noqa: BLE001
            out.setdefault('tq_err', []).append(f'{d} {type(ex).__name__}: {str(ex)[:80]}')
    if out['trade']:
        r = out['trade'][0]
        try:
            q = client._df(md.option_history_quote('MARA', str(r['expiration']).replace('-', '')[:8], interval='tick',
                                                   date='20200113', strike=f"{float(r['strike']):.3f}",
                                                   right={'C': 'call', 'P': 'put'}.get(r['right'], r['right']),
                                                   start_time='00:00:00', end_time='23:59:59', timeout_ms=TIMEOUT_MS))
            out['quote_rows'] = q.height
            out['quote_near'] = q.filter(q['ms_of_day'] <= r['ms_of_day']).tail(2).to_dicts()
        except Exception as ex:  # noqa: BLE001
            out['quote_err'] = f'{type(ex).__name__}: {str(ex)[:120]}'
    return out


def run_f(api, client, log=print, deadline_s: float = 900) -> dict:
    t0 = time.time()
    p = repair.WORK / 'gaps_f.json'
    p.parent.mkdir(parents=True, exist_ok=True)
    api.download_bucket_files(repair.BUCKET, [(repair.GAPS_STATE, p)], raise_on_missing_files=True)
    gaps = [g for g in json.loads(p.read_text(encoding='utf-8')) if '_greeks1_' in g['rel']]
    res = {}
    for g in gaps:
        sym = g['rel'].split('/')[1].split('=', 1)[1]
        _, params, _ = T._parse_name(sym, g['rel'].rsplit('/', 1)[1][:-len('.parquet')])
        d, e = date.fromisoformat(g['date']), date.fromisoformat(g['expiration'])
        v = weekday_step(d, -1, set())
        try:
            res[f"{sym} {g['date']}"] = greeks_cols(client, sym, e, d, v, g['right'], g['strike'], params)
        except Exception as ex:  # noqa: BLE001
            res[f"{sym} {g['date']}"] = dict(err=f'{type(ex).__name__}: {str(ex)[:200]}')
    try:
        res['MARA 2020-01-13'] = mara_tq(client)
    except Exception as ex:  # noqa: BLE001
        res['MARA 2020-01-13'] = dict(err=f'{type(ex).__name__}: {str(ex)[:200]}')
    for k, v in res.items():
        log('DIAGF ' + json.dumps({k: v}, ensure_ascii=False, default=str))
    md = [f'### 补漏缺口诊断 {DIAG_ID}', '']
    for k, v in res.items():
        md.append(f'- **{k}**：' + json.dumps(v, ensure_ascii=False, default=str)[:3500])
    return dict(results=res, md='\n'.join(md), elapsed=round(time.time() - t0))


# ------------------------------------------------------------------ 第七阶段（2026-12-22g）：全库逐日扫漏登记的缺日
MAX_RUN = 10          # 连续缺 ≤ 10 个交易日才算缺日（更长的是上市前后、停牌、到期日断档）
MIN_SYMS = 50         # 一天至少 50 个标的有 EOD 才算交易日


def _sym(rel: str) -> str:
    return rel.split('/')[1].split('=', 1)[1]


def dayscan(api, log=print, deadline: float | None = None) -> dict:
    """bucket 上全部 option_eod、option_oi 文件逐个读 date 列，找文件覆盖区间内、全市场是交易日、文件却没有的日子。"""
    import polars as pl
    items = api.list_bucket_tree(repair.BUCKET, recursive=True)
    files = {}
    for it in items:
        if getattr(it, 'type', 'file') != 'file':
            continue
        pth = it.path
        if not pth.startswith(R.REMOTE + '/') or not pth.endswith('.parquet'):
            continue
        rel = pth[len(R.REMOTE) + 1:]
        if rel.split('/')[0] in ('option_eod', 'option_oi', 'option_greeks_eod'):
            files[rel] = int(it.size or 0)
    scan = sorted(r for r in files if r.split('/')[0] in ('option_eod', 'option_oi'))
    log(f'DAYSCAN 列表：EOD/OI {len(scan)} 个文件 {sum(files[r] for r in scan) / 1e9:.2f} GB；Greeks EOD {len(files) - len(scan)} 个')
    work = repair.WORK / 'dayscan'
    shutil = __import__('shutil')
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    days: dict[str, set] = {}
    errs = []
    for i in range(0, len(scan), 400):
        if deadline and time.time() > deadline:
            log(f'DAYSCAN 到时，读了 {len(days)}/{len(scan)} 个')
            break
        batch = scan[i:i + 400]
        pairs = [(f'{R.REMOTE}/{r}', work / r) for r in batch]
        for _, q in pairs:
            q.parent.mkdir(parents=True, exist_ok=True)
        try:
            api.download_bucket_files(repair.BUCKET, pairs, raise_on_missing_files=False)
        except Exception as e:  # noqa: BLE001
            errs.append(f'下载第 {i} 批：{type(e).__name__}: {str(e)[:120]}')
        for r, (_, q) in zip(batch, pairs):
            try:
                v = pl.scan_parquet(q).select(pl.col('date').unique()).collect()['date'].to_list()
                days[r] = {int(str(x).replace('-', '')[:8]) for x in v}
            except Exception as e:  # noqa: BLE001
                errs.append(f'{r}：{type(e).__name__}: {str(e)[:100]}')
            q.unlink(missing_ok=True)
        if i % 4000 == 0:
            log(f'DAYSCAN 已读 {len(days)}/{len(scan)}')
    shutil.rmtree(work, ignore_errors=True)
    cnt = defaultdict(set)
    for r, ds_ in days.items():
        if r.startswith('option_eod/'):
            for d in ds_:
                cnt[d].add(_sym(r))
    tdays = sorted(d for d, v in cnt.items() if len(v) >= MIN_SYMS)
    idx = {d: i for i, d in enumerate(tdays)}
    cand = []          # (rel, day int)
    for r, ds_ in days.items():
        have = sorted(d for d in ds_ if d in idx)
        if len(have) < 2:
            continue
        lo, hi = idx[have[0]], idx[have[-1]]
        miss = [tdays[k] for k in range(lo, hi + 1) if tdays[k] not in ds_]
        if not miss:
            continue
        run_ = [miss[0]]
        def flush(run_):
            if len(run_) <= MAX_RUN:
                cand.extend((r, d) for d in run_)
        for d in miss[1:]:
            if idx[d] == idx[run_[-1]] + 1:
                run_.append(d)
            else:
                flush(run_)
                run_ = [d]
        flush(run_)
    log(f'DAYSCAN 交易日 {len(tdays)} 个（{tdays[0] if tdays else ""}–{tdays[-1] if tdays else ""}）；候选缺日 {len(cand)} 条（文件·日）')
    return dict(files=files, days=days, tdays=tdays, cand=cand, errs=errs)


def run_g(api, client, log=print, deadline_s: float = 4 * 3600) -> dict:
    t0 = time.time()
    sc = dayscan(api, log, deadline=t0 + deadline_s * 0.6)
    state = repair.load_state(api, log)
    known = {(t['rel'], t['days'][0]) for t in state}
    fmt = lambda d: f'{str(d)[:4]}-{str(d)[4:6]}-{str(d)[6:8]}'               # noqa: E731
    new = [(r, fmt(d)) for r, d in sc['cand'] if (r, fmt(d)) not in known]
    symday = sorted({(_sym(r), d) for r, d in new})
    log(f'DAYSCAN 不在清单里的：{len(new)} 条，{len(symday)} 个（标的·日）')
    md = client._raw_md
    to = dict(timeout_ms=TIMEOUT_MS)
    verdict = {}

    def ask(sd):
        sym, d = sd
        s = d.replace('-', '')
        q = outcome(lambda: md.option_list_contracts('quote', s, symbol=sym, **to))
        return sd, q

    with ThreadPoolExecutor(4) as ex:
        for sd, q in ex.map(ask, symday):
            verdict[sd] = q
    # 逐（文件·日）用原请求问一次：拿得到 → 真能补（进清单，补漏下一遍补上）；拿不到 → 记原因
    per = []

    def exact(rd):
        r, d = rd
        sym = _sym(r)
        ep, params, _ = T._parse_name(sym, r.rsplit('/', 1)[1][:-len('.parquet')])
        dd = date.fromisoformat(d)
        res = outcome(lambda: T.ENDPOINTS[ep](client, sym, dd, dd, dict(params)))
        return r, d, ep, res
    left = [x for x in new if time.time() - t0 < deadline_s]
    with ThreadPoolExecutor(4) as ex:
        for r, d, ep, res in ex.map(exact, left):
            q = verdict.get((_sym(r), d), {})
            if res.get('ok') and res.get('rows'):
                cat = '拿得到（漏下）'
            elif (not q.get('ok')) and q.get('kind') == 'nodata':
                cat = '整只标的整天没有'
            elif res.get('kind') == 'nodata':
                cat = '这一类数据没有（合约清单里有这只）'
            else:
                cat = '其它'
            per.append(dict(rel=r, day=d, ep=ep, cat=cat, exact=short(res), contracts=short(q)))
    for x in per:
        log('DAYSCAN ' + json.dumps(x, ensure_ascii=False))
    # 进清单：拿得到的（补漏下一遍补上）、整只整天没有的、这一类没有的（都是 ThetaData 侧缺，留着每轮重试）；其它不进
    add = [x for x in per if x['cat'] != '其它']
    # 整只整天没有的，同标的同月的 Greeks EOD 文件也记一条（那天肯定也没有）
    geod = defaultdict(list)
    for rel in sc['files']:
        if rel.startswith('option_greeks_eod/'):
            geod[_sym(rel)].append(rel)
    extra_g = []
    for x in add:
        if x['cat'] != '整只标的整天没有':
            continue
        ym = x['day'][:4] + x['day'][5:7]
        for rel in geod.get(_sym(x['rel']), []):
            if rel.endswith(f'_{ym}.parquet') and (rel, x['day']) not in known:
                extra_g.append(dict(rel=rel, day=x['day'], ep='option-greeks-eod', cat='整只标的整天没有（随 EOD 推断）'))
    seen = set()
    entries = []
    for x in add + extra_g:
        k = (x['rel'], x['day'])
        if k in seen or k in known:
            continue
        seen.add(k)
        entries.append({'rel': x['rel'], 'days': [x['day']], 'why': f"{DIAG_ID} 逐日扫：{x['cat']}"})
    saved = None
    if entries:
        bk = repair.WORK / 'remaining_before.json'
        bk.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding='utf-8')
        api.batch_bucket_files(repair.BUCKET, add=[(str(bk), f'_meta/repair/remaining_before_{DIAG_ID}.json')])
        cur = repair.load_state(api, log)
        curk = {(t['rel'], t['days'][0]) for t in cur}
        repair.save_state(api, cur + [e for e in entries if (e['rel'], e['days'][0]) not in curk])
        saved = len(cur) + len([e for e in entries if (e['rel'], e['days'][0]) not in curk])
    cat = defaultdict(lambda: defaultdict(int))
    for x in per + extra_g:
        cat[x['cat']][x['ep']] += 1
    holes = defaultdict(set)
    for x in per:
        if x['cat'] == '整只标的整天没有':
            holes[x['day']].add(_sym(x['rel']))
    fill = defaultdict(set)
    for x in per:
        if x['cat'] == '拿得到（漏下）':
            fill[x['day'][:7]].add(_sym(x['rel']))
    lines = [f'### 全库逐日扫漏登记的缺日 {DIAG_ID}', '',
             f"扫了 {len(sc['days'])} 个 EOD / OI 文件，交易日 {len(sc['tdays'])} 个；文件区间内缺、且连续不超过 {MAX_RUN} 天的（文件·日）"
             f" {len(sc['cand'])} 条，其中原清单没有的 {len(new)} 条（{len(symday)} 个标的·日）。", '']
    for c, m in cat.items():
        lines.append(f"- {c}：{sum(m.values())} 条（" + '，'.join(f'{k} {n}' for k, n in sorted(m.items())) + '）')
    lines.append(f'- 加进补漏清单 {len(entries)} 条' + (f'，清单现在 {saved} 条（原清单备份在 _meta/repair/remaining_before_{DIAG_ID}.json）' if saved else ''))
    if holes:
        lines += ['', '整只标的整天没有的日子（按日期，前 40 个）：']
        for d in sorted(holes)[:40]:
            v = sorted(holes[d])
            lines.append(f"- {d}：{len(v)} 只（{'、'.join(v[:30])}{'…' if len(v) > 30 else ''}）")
    if fill:
        lines += ['', '拿得到、补漏下一遍会补上的（按月）：']
        for m in sorted(fill)[:40]:
            lines.append(f"- {m}：{len(fill[m])} 只（{'、'.join(sorted(fill[m])[:20])}）")
    other = [x for x in per if x['cat'] == '其它']
    if other:
        lines += ['', '其它（前 20 条）：'] + [f"- {x['rel'].rsplit('/', 1)[1]} {x['day']}：{x['exact']}；合约清单 {x['contracts']}" for x in other[:20]]
    if sc['errs']:
        lines += ['', f"读文件出错 {len(sc['errs'])} 个：{sc['errs'][:3]}"]
    return dict(results=dict(per=per, extra_g=extra_g, entries=len(entries)), md='\n'.join(lines), elapsed=round(time.time() - t0))


# ------------------------------------------------------------------ 第八阶段（2026-12-22h）：持仓量日期含义
def run_h(api, client, log=print, deadline_s: float = 900) -> dict:
    """缺持仓量的那天前后各几天，一次区间请求，看每个 date 下的行数和 ms_of_day 范围（发布时刻），
    有没有把缺的那天错放到相邻日期；再看 Greeks EOD 有没有持仓量列。"""
    import polars as pl
    md = client._raw_md
    res = {}
    for sym, a, b in (('IWM', '20190201', '20190211'), ('JPM', '20190201', '20190211'), ('KRE', '20190201', '20190211'),
                      ('MARA', '20160915', '20161118')):
        try:
            df = client._df(md.option_history_open_interest(sym, '*', start_date=a, end_date=b, timeout_ms=TIMEOUT_MS))
            g = df.group_by('date').agg(pl.len().alias('n'), pl.col('ms_of_day').min().alias('ms_min'),
                                        pl.col('ms_of_day').max().alias('ms_max')).sort('date')
            res[f'{sym} OI {a}-{b}'] = g.to_dicts()
        except Exception as ex:  # noqa: BLE001
            res[f'{sym} OI {a}-{b}'] = f'{type(ex).__name__}: {str(ex)[:150]}'
    try:
        ge = client._df(md.option_history_greeks_eod('IWM', '*', '20190206', '20190206', timeout_ms=TIMEOUT_MS))
        res['IWM Greeks EOD 20190206 列'] = ge.columns
    except Exception as ex:  # noqa: BLE001
        res['IWM Greeks EOD 20190206 列'] = f'{type(ex).__name__}: {str(ex)[:150]}'
    try:   # g 的结果按日期、按年汇总
        pg = repair.WORK / 'diag_g.json'
        api.download_bucket_files(repair.BUCKET, [('_meta/repair/diag_2026-12-22g.json', pg)], raise_on_missing_files=True)
        per = json.loads(pg.read_text(encoding='utf-8'))['per']
        hole = [x for x in per if x['cat'] == '整只标的整天没有']
        sd = {(x['rel'].split('/')[1].split('=', 1)[1], x['day']) for x in hole}
        byday = defaultdict(set)
        for sym, d in sd:
            byday[d].add(sym)
        top = sorted(byday.items(), key=lambda kv: -len(kv[1]))[:25]
        res['g 整只整天没有：按日期（标的数最多的 25 天）'] = [f"{d} {len(v)} 只：{'、'.join(sorted(v)[:12])}" for d, v in top]
        byyear = defaultdict(int)
        for sym, d in sd:
            byyear[d[:4]] += 1
        res['g 整只整天没有：按年（标的·日）'] = dict(sorted(byyear.items()))
        res['g 整只整天没有：一天只缺 1 只的日子 / 缺 ≥5 只的日子'] = [sum(1 for v in byday.values() if len(v) == 1),
                                                                 sum(1 for v in byday.values() if len(v) >= 5)]
        oi = [x for x in per if x['cat'].startswith('这一类数据没有')]
        byd = defaultdict(set)
        for x in oi:
            byd[x['day']].add(x['rel'].split('/')[1].split('=', 1)[1])
        res['g 只缺持仓量：按日期（前 25）'] = [f"{d} {len(v)} 只" for d, v in sorted(byd.items(), key=lambda kv: -len(kv[1]))[:25]]
    except Exception as ex:  # noqa: BLE001
        res['g 汇总'] = f'{type(ex).__name__}: {str(ex)[:150]}'
    for k, v in res.items():
        log('DIAGH ' + json.dumps({k: v}, ensure_ascii=False, default=str))
    md_ = [f'### 补漏缺口诊断 {DIAG_ID}', '']
    for k, v in res.items():
        md_.append(f'- **{k}**：' + json.dumps(v, ensure_ascii=False, default=str)[:3000])
    return dict(results=res, md='\n'.join(md_), elapsed=0)


# ------------------------------------------------------------------ 第九阶段（2026-12-22i）：清掉 g 误加的周末条目，重算
def run_i(api, client, log=print, deadline_s: float = 900) -> dict:
    """g 按「≥50 个标的有 EOD」认交易日，周六偶有发布（如 2019-02-02）也被当成交易日 → 周末的条目是误报。
    只拿掉 g 自己加的、日子是周末的条目（原清单备份在 remaining_before_2026-12-22g.json）。"""
    cur = repair.load_state(api, log)
    wk = lambda d: date.fromisoformat(d).weekday() >= 5                    # noqa: E731
    drop = [t for t in cur if str(t.get('why', '')).startswith('2026-12-22g') and wk(t['days'][0])]
    keep = [t for t in cur if t not in drop]
    if drop:
        bk = repair.WORK / 'remaining_before_i.json'
        bk.write_text(json.dumps(cur, ensure_ascii=False, indent=1), encoding='utf-8')
        api.batch_bucket_files(repair.BUCKET, add=[(str(bk), f'_meta/repair/remaining_before_{DIAG_ID}.json')])
        repair.save_state(api, keep)
    g = [t for t in keep if str(t.get('why', '')).startswith('2026-12-22g')]
    old = [t for t in keep if not str(t.get('why', '')).startswith('2026-12-22g')]
    cat = defaultdict(lambda: defaultdict(int))
    sd = defaultdict(set)
    for t in g:
        ep = t['rel'].split('/')[0]
        c = t['why'].split('：', 1)[1]
        cat[c][ep] += 1
        if c == '整只标的整天没有':
            sd[t['days'][0]].add(t['rel'].split('/')[1].split('=', 1)[1])
    big = {d: v for d, v in sd.items() if len(v) >= 5}
    lines = [f'### 漏登记缺日清点 {DIAG_ID}', '',
             f'- 拿掉误加的周末条目 {len(drop)} 条；清单现在 {len(keep)} 条（原有 {len(old)}，逐日扫新加 {len(g)}）']
    for c, m in cat.items():
        lines.append(f"- {c}：{sum(m.values())} 条（" + '，'.join(f'{k} {n}' for k, n in sorted(m.items())) + '）')
    lines.append(f"- 整只标的整天没有：{sum(len(v) for v in sd.values())} 个（标的·日），分布在 {len(sd)} 天；"
                 f"其中一天缺 ≥5 只的 {len(big)} 天共 {sum(len(v) for v in big.values())} 个："
                 + '；'.join(f'{d} {len(v)} 只' for d, v in sorted(big.items())))
    one = [d for d, v in sd.items() if len(v) == 1]
    lines.append(f'- 一天只缺 1 只的 {len(one)} 天（多半在拆股、并购、改代码前后，那天合约挂在新代码下，见明细）')
    res = dict(dropped=len(drop), keep=len(keep), cat={k: dict(v) for k, v in cat.items()},
               big={d: sorted(v) for d, v in big.items()}, single=sorted((d, sorted(v)[0]) for d, v in sd.items() if len(v) == 1))
    return dict(results=res, md='\n'.join(lines), elapsed=0)


# ------------------------------------------------------------------ 第十阶段（2026-12-22j）
SECOND_PASS = True    # k：第二遍
SPARSE_MAX = 10       # 当天缺的标的不超过这么多只，才当零星缺日去找改了代码的合约（大片缺的是 ThetaData 存储缺）
REMAP = 'remapped'


def _contracts(client, d: str, sym: str | None = None):
    import polars as pl
    md = client._raw_md
    kw = dict(symbol=sym) if sym else {}
    df = client._df(md.option_list_contracts('quote', d, timeout_ms=TIMEOUT_MS, **kw))
    return df.select(pl.col('symbol').cast(pl.String),
                     pl.col('expiration').cast(pl.String).str.replace_all('-', '').str.slice(0, 8).alias('e'),
                     (pl.col('strike').cast(pl.Float64) * 1000).round().cast(pl.Int64).alias('k'),
                     pl.col('right').cast(pl.String).str.slice(0, 1).alias('r'))


def run_j(api, client, log=print, deadline_s: float = 3 * 3600) -> dict:
    import re as _re
    import shutil as _sh

    import polars as pl
    t0 = time.time()
    md = client._raw_md
    res = {}
    # 1) flat files：2019 年这几天实际请求一次
    flat = {}
    for d in ('20190827', '20190828', '20191024'):
        for name in ('option_flat_file_eod', 'option_flat_file_open_interest'):
            flat[f'{name} {d}'] = outcome(lambda: getattr(md, name)(d, timeout_ms=TIMEOUT_MS))
    res['flat'] = flat
    for k, v in flat.items():
        log('DIAGJ flat ' + json.dumps({k: v}, ensure_ascii=False, default=str))
    # 2) 零星缺日：当天缺 ≤ SPARSE_MAX 只的（标的·日）
    state = repair.load_state(api, log)
    holes = defaultdict(set)
    for t in state:
        why = str(t.get('why', ''))
        if t['rel'].split('/')[0] in ('option_eod', 'option_oi') and '整只标的整天没有' in why:
            holes[t['days'][0]].add(_sym(t['rel']))
    # 原清单（没有 why）的条目只取当天缺 ≤ SPARSE_MAX 的；大片缺的日子跳过
    sparse = {d: v for d, v in holes.items() if len(v) <= SPARSE_MAX}
    pairs = sorted((s_, d) for d, v in sparse.items() for s_ in v)
    log(f'DIAGJ 零星缺日 {len(pairs)} 个（标的·日），{len(sparse)} 天')
    found, nomatch = {}, []
    lists = {}

    def near(sym, d, step):
        x = date.fromisoformat(d)
        for _ in range(6):
            x = x + timedelta(days=step)
            while x.weekday() >= 5:
                x = x + timedelta(days=step)
            key = (sym, x)
            if key not in lists:
                try:
                    lists[key] = _contracts(client, ds(x), sym)
                except Exception:  # noqa: BLE001
                    lists[key] = None
            if lists[key] is not None and lists[key].height:
                return x, lists[key]
        return None, None
    by_day = defaultdict(list)
    for sym, d in pairs:
        by_day[d].append(sym)
    for d, syms in sorted(by_day.items()):
        if time.time() - t0 > deadline_s * 0.7:
            nomatch += [(s_, d, '到时没查') for s_ in syms]
            continue
        try:
            uni = _contracts(client, d.replace('-', ''))
        except Exception as e:  # noqa: BLE001
            nomatch += [(s_, d, f'全市场清单出错 {type(e).__name__}') for s_ in syms]
            continue
        for sym in syms:
            pd_, pv = near(sym, d, -1)
            nd_, nv = near(sym, d, 1)
            ref = pl.concat([x for x in (pv, nv) if x is not None]).select('e', 'k', 'r').unique() if (pv is not None or nv is not None) else None
            if ref is None or not ref.height:
                nomatch.append((sym, d, '前后几天也没有这只的合约'))
                continue
            if SECOND_PASS:
                # 拆股、并购那天：旧合约挂到调整代码（CB1、DUST1），新合约第二天才在原代码下挂出来，所以前后两天要分开比
                parts = []
                for side in (pv, nv):
                    if side is None or not side.height:
                        continue
                    sref = side.select('e', 'k', 'r').unique()
                    h = uni.join(sref, on=['e', 'k', 'r'], how='semi').group_by('symbol').len()
                    parts.append(h.with_columns((pl.col('len') / sref.height).alias('ratio')))
                hit = (pl.concat(parts).group_by('symbol').agg(pl.col('len').max(), pl.col('ratio').max())
                       .filter(pl.col('symbol') != sym).sort('ratio', descending=True))
                hit = hit.with_columns((pl.col('ratio') * ref.height).cast(pl.Int64).alias('len'))
            else:
                hit = uni.join(ref, on=['e', 'k', 'r'], how='semi').group_by('symbol').len().sort('len', descending=True)
                hit = hit.filter(pl.col('symbol') != sym)
            var = [r for r in uni['symbol'].unique().to_list() if _re.fullmatch(rf'{_re.escape(sym)}\d', r)]
            best = hit.head(5).to_dicts()
            pick = None
            for b in best:          # 防止撞上不相干的代码（低价股的到期日、行权价常常一样）：要么代码同根（AA → AA1），
                ov = b['len'] / ref.height      # 要么重合 ≥ 90% 且这个代码只在这一天出现（前后交易日都没有它的合约）
                rt = b['symbol']
                same_root = rt.startswith(sym)   # 2026-12-24：去掉 sym.startswith(rt)，SMAR 曾因此配上 SM Energy 的 SM
                if same_root and ov >= 0.3:
                    pick = (rt, ov, '同根代码')
                    break
                if ov >= 0.9 and not SECOND_PASS:
                    one_day = True
                    for x in (pd_, nd_):
                        if x is None:
                            continue
                        try:
                            if _contracts(client, ds(x), rt).height:
                                one_day = False
                        except Exception:  # noqa: BLE001
                            pass
                    if one_day:
                        pick = (rt, ov, '只在这一天出现、合约重合 ≥ 90%')
                        break
            if pick:
                found[(sym, d)] = dict(root=pick[0], overlap=round(pick[1], 3), why=pick[2], ref=ref.height,
                                       others=best[:3], variants=var, prev=str(pd_), next=str(nd_))
            else:
                nomatch.append((sym, d, f'当天没有别的代码挂着这些合约（最接近：{best[:2]}；带数字的代码：{var}）'))
        del uni
    log(f'DIAGJ 找到新代码 {len(found)} 个，没找到 {len(nomatch)} 个')
    # 3) 找到的：按原文件规格用新代码取当天数据，单独存 remapped/<原文件路径>，读回核对
    work = repair.WORK / 'remap'
    _sh.rmtree(work, ignore_errors=True)
    saved, recs = defaultdict(list), []
    for t in state:
        sym, d = _sym(t['rel']), t['days'][0]
        if (sym, d) not in found:
            continue
        m = found[(sym, d)]
        name = t['rel'].rsplit('/', 1)[1][:-len('.parquet')]
        try:
            ep, params, _ = T._parse_name(sym, name)
        except Exception as e:  # noqa: BLE001
            recs.append(dict(rel=t['rel'], day=d, status=f'解析不了文件名 {e}'))
            continue
        dd = date.fromisoformat(d)
        r = outcome(lambda: T.ENDPOINTS[ep](client, m['root'], dd, dd, dict(params)))
        rec = dict(rel=t['rel'], day=d, ep=ep, root=m['root'], overlap=m['overlap'], got=short(r))
        if r.get('ok') and r.get('rows'):
            df = T.ENDPOINTS[ep](client, m['root'], dd, dd, dict(params))
            saved[t['rel']].append((rec, df))
            rec['rows'] = df.height
            rec['status'] = '已取（新代码）'
        else:
            rec['status'] = '新代码那天也没有这类数据'
        recs.append(rec)
        log('DIAGJ ' + json.dumps(rec, ensure_ascii=False, default=str))
    add, now = [], datetime_now()
    saved_rows = {}
    for rel, rs in saved.items():
        try:
            df = pl.concat([x for _, x in rs], how='vertical_relaxed')
        except Exception as e:  # noqa: BLE001
            for rec, _ in rs:
                rec['status'] = f'拼接出错 {type(e).__name__}'
            continue
        f = work / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        prev_entries = []
        try:   # 上一遍已经写过这个文件：合并，不覆盖掉别的日子
            old_f, old_m = work / 'old' / rel, work / 'old' / (rel + '.json')
            old_f.parent.mkdir(parents=True, exist_ok=True)
            api.download_bucket_files(repair.BUCKET, [(f'{REMAP}/{rel}', old_f), (f'{REMAP}/{rel}.json', old_m)],
                                      raise_on_missing_files=True)
            df = pl.concat([pl.read_parquet(old_f), df], how='vertical_relaxed')
            prev_entries = json.loads(old_m.read_text(encoding='utf-8')).get('entries', [])
        except Exception:  # noqa: BLE001
            pass
        rs_n = sum(x.height for _, x in rs)
        saved_rows[rel] = df.height
        df.write_parquet(f, compression='zstd', compression_level=19)
        meta = dict(note='ThetaData 在原代码下这几天没有合约，同一批合约（到期日、行权价、单边对得上）挂在另一个代码下；'
                         '本文件是 ThetaData 官方数据，按原文件规格用那个代码请求，symbol 列保留实际代码。官方原文件未改动。',
                    created=now, entries=prev_entries + [r for r, _ in rs])
        (f.parent / (f.name + '.json')).write_text(json.dumps(meta, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
        add += [(str(f), f'{REMAP}/{rel}'), (str(f.parent / (f.name + '.json')), f'{REMAP}/{rel}.json')]
    if add:
        api.batch_bucket_files(repair.BUCKET, add=add)
    bad = []
    for rel, rs in saved.items():
        q = work / 'check' / rel
        q.parent.mkdir(parents=True, exist_ok=True)
        try:
            api.download_bucket_files(repair.BUCKET, [(f'{REMAP}/{rel}', q)], raise_on_missing_files=True)
            n = pl.read_parquet(q).height
            if n != saved_rows.get(rel, sum(x.height for _, x in rs)):
                bad.append(f'{rel}：远端 {n} 行')
        except Exception as e:  # noqa: BLE001
            bad.append(f'{rel}：读回出错 {type(e).__name__}')
    # 4) 取到的从补漏清单移出（备份）
    got = {(r['rel'], r['day']) for r in recs if r.get('status') == '已取（新代码）'}
    if got and not bad:
        cur = repair.load_state(api, log)
        bk = repair.WORK / 'remaining_before_j.json'
        bk.write_text(json.dumps(cur, ensure_ascii=False, indent=1), encoding='utf-8')
        api.batch_bucket_files(repair.BUCKET, add=[(str(bk), f'_meta/repair/remaining_before_{DIAG_ID}.json')])
        repair.save_state(api, [t for t in cur if (t['rel'], t['days'][0]) not in got])
    st = defaultdict(int)
    for r in recs:
        st[r['status']] += 1
    why = defaultdict(int)
    for _, _, w in nomatch:
        why[w.split('（')[0]] += 1
    lines = [f'### 零星缺日与 flat files {DIAG_ID}', '', '**flat files（2019 年）**']
    lines += [f'- {k}：{short(v)}' for k, v in flat.items()]
    lines += ['', f'**零星缺日（当天缺 ≤ {SPARSE_MAX} 只）**：{len(pairs)} 个（标的·日），{len(sparse)} 天',
              f'- 当天合约挂在另一个代码下的：{len(found)} 个；没找到的：{len(nomatch)} 个（' + '，'.join(f'{k} {n}' for k, n in why.items()) + '）']
    lines += [f'- {k}：{n} 条（文件·日）' for k, n in st.items()]
    lines.append(f"- 写进 {len(saved)} 个文件（bucket {REMAP}/），读回核对：" + ('全部一致' if not bad else f'{len(bad)} 个不一致 {bad[:3]}'))
    if got and not bad:
        lines.append(f'- 已从补漏清单移出 {len(got)} 条（备份 _meta/repair/remaining_before_{DIAG_ID}.json）')
    ex = sorted(found.items())[:25]
    if ex:
        lines += ['', '代码对应（前 25 个）：'] + [f"- {s_} {d} → {m['root']}（{m['why']}，重合 {m['overlap']}，{m['ref']} 个合约）" for (s_, d), m in ex]
    if nomatch:
        lines += ['', '没找到的（前 25 个）：'] + [f'- {s_} {d}：{w[:120]}' for s_, d, w in nomatch[:25]]
    res.update(found={f'{a} {b}': v for (a, b), v in found.items()}, nomatch=nomatch, recs=recs)
    return dict(results=res, md='\n'.join(lines), elapsed=round(time.time() - t0))


def datetime_now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def once(api, client, log=print, deadline_s: float = 1500) -> dict | None:
    """补漏一遍开头调：bucket 上还没有本次诊断结果才跑，跑完存 DIAG_MARK / DIAG_JSON，以后跳过。"""
    if api.get_bucket_paths_info(repair.BUCKET, [DIAG_MARK]):
        return None
    import eod_quote_fill
    import gaps_n
    t0 = time.time()
    res = eod_quote_fill.run(api, client, log, deadline_s=deadline_s)
    if res.get('unfinished'):      # 没做完：进度在 bucket，不写标记，下一轮补漏空档接着做
        return res if res.get('md') else None
    r2 = gaps_n.run(api, client, log, deadline_s=max(120, deadline_s - (time.time() - t0)))
    res = dict(unfinished=r2.get('unfinished'), md=res['md'] + '\n\n' + r2['md'],
               results=dict(eod=res.get('results'), gaps=r2.get('results')), elapsed=round(time.time() - t0))
    if res['unfinished']:
        return res
    import phase_o
    r3 = phase_o.run(api, client, log, deadline_s=max(120, deadline_s - (time.time() - t0)))
    res = dict(unfinished=r3.get('unfinished'), md=res['md'] + '\n\n' + r3['md'],
               results=dict(**res['results'], o=r3.get('results')), elapsed=round(time.time() - t0))
    if res['unfinished']:
        return res
    repair.WORK.mkdir(parents=True, exist_ok=True)
    pm, pj = repair.WORK / 'diag.md', repair.WORK / 'diag.json'
    pm.write_text(res['md'], encoding='utf-8')
    pj.write_text(json.dumps(res['results'], ensure_ascii=False, default=str), encoding='utf-8')
    api.batch_bucket_files(repair.BUCKET, add=[(str(pj), DIAG_JSON), (str(pm), DIAG_MARK)])
    return res


# ------------------------------------------------------------------ 第十二阶段（2026-12-22l）：零星缺日补完后清点（只读）
def run_l(api, client, log=print, deadline_s: float = 600) -> dict:
    """只读：清单现在多少条、按原因和接口分、单只缺日还剩几天、2020-04-23 剩哪几只。"""
    cur = repair.load_state(api, log)
    byep, bywhy = defaultdict(int), defaultdict(int)
    sd = defaultdict(set)
    for t in cur:
        ep = t['rel'].split('/')[0]
        byep[ep] += 1
        w = str(t.get('why', ''))
        c = w.split('：', 1)[1] if w.startswith('2026-12-22g') and '：' in w else ('原清单（下载时登记）' if not w.startswith('2026-12-22') else w[:40])
        bywhy[c] += 1
        if c == '整只标的整天没有':
            sd[t['days'][0]].add(t['rel'].split('/')[1].split('=', 1)[1])
    one = sorted((d, sorted(v)[0]) for d, v in sd.items() if len(v) == 1)
    big = {d: sorted(v) for d, v in sd.items() if len(v) >= 5}
    d0423 = sorted(sd.get('2020-04-23', set()))
    rem = None
    try:
        g = repair.load_gaps(api, log) if hasattr(repair, 'load_gaps') else None
        rem = len(g) if g is not None else None
    except Exception:  # noqa: BLE001
        pass
    lines = [f'### 零星缺日补完后清点 {DIAG_ID}（只读）', '',
             f'- 整天补漏清单现在 {len(cur)} 条（文件·日）' + (f'；部分缺口清单 {rem} 个文件' if rem is not None else ''),
             '- 按原因：' + '，'.join(f'{k} {n}' for k, n in sorted(bywhy.items(), key=lambda kv: -kv[1])),
             '- 按接口：' + '，'.join(f'{k} {n}' for k, n in sorted(byep.items(), key=lambda kv: -kv[1])),
             f'- 整只标的整天没有：{sum(len(v) for v in sd.values())} 个（标的·日），{len(sd)} 天；其中一天只缺 1 只的还剩 {len(one)} 天',
             '- 一天缺 ≥5 只的：' + '；'.join(f'{d} {len(v)} 只' for d, v in sorted(big.items())),
             f'- 2020-04-23 还缺：{len(d0423)} 只 ' + '、'.join(d0423)]
    res = dict(n=len(cur), bywhy=dict(bywhy), byep=dict(byep), single=one, big=big, d0423=d0423)
    for x in lines:
        log('DIAGL ' + x)
    return dict(results=res, md='\n'.join(lines), elapsed=0)
