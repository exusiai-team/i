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
DIAG_ID = '2026-12-22a'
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


def once(api, client, log=print, deadline_s: float = 840) -> dict | None:
    """补漏一遍开头调：bucket 上还没有本次诊断结果才跑，跑完存 DIAG_MARK / DIAG_JSON，以后跳过。"""
    if api.get_bucket_paths_info(repair.BUCKET, [DIAG_MARK]):
        return None
    res = run(api, client, log, deadline_s)
    repair.WORK.mkdir(parents=True, exist_ok=True)
    pm, pj = repair.WORK / 'diag.md', repair.WORK / 'diag.json'
    pm.write_text(res['md'], encoding='utf-8')
    pj.write_text(json.dumps(res['results'], ensure_ascii=False, default=str), encoding='utf-8')
    api.batch_bucket_files(repair.BUCKET, add=[(str(pj), DIAG_JSON), (str(pm), DIAG_MARK)])
    return res
