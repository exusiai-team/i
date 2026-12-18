"""核实补漏清单里剩下的缺口为什么补不上（2026-12-17）：只读，不改 bucket，不改清单。

对 bucket 上的整天缺失清单（_meta/repair/remaining.json）每一条，问 ThetaData 三件事：
  1. 那天是不是交易日（calendar_year）；
  2. 标的那天有没有 EOD 行情（股票 / ETF 用 stock_history_eod，指数用 index_history_eod）；
  3. 服务端自己的「有数据日期清单」（option_list_dates，取那天之后最近的一个到期日）里有没有那天。
对部分缺失清单（_meta/repair/gaps.json）每一条，问 option_list_dates（带到期日、行权价、单边）里有没有那天。
另外把「远端没有这个文件」的目标所在目录列一遍，看文件是改了名还是真的没有。
结果逐条打印（VERIFY 前缀），汇总写进 GITHUB_STEP_SUMMARY。整体限时 deadline_s，到点没问完的记「没问到」。"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import repair

R, T = repair.R, repair.T
RT = {'option-eod': ('eod', 'quote'), 'put-eod': ('eod', 'quote'), 'events': ('eod', 'quote'),
      'option-greeks-eod': ('eod', 'quote'), 'option-oi': ('open_interest', 'eod', 'quote')}
INDEX = {'SPX', 'SPXW', 'NDX', 'NDXP', 'RUT', 'RUTW', 'VIX', 'VIXW', 'XND', 'DJX', 'XSP', 'OEX', 'XEO'}
INDEX_ROOT = {'SPXW': 'SPX', 'NDXP': 'NDX', 'RUTW': 'RUT', 'VIXW': 'VIX', 'XND': 'NDX'}


def ymd_digits(v) -> str:
    s = re.sub(r'\D', '', str(v))
    return s[:8]


class Asker:
    """缓存同一问题的答案；每个问题只问一次，出错记成字符串。"""

    def __init__(self, client):
        self.c, self.md = client, client._md
        self.lock = threading.Lock()
        self.cache: dict = {}

    def once(self, key, fn):
        with self.lock:
            if key in self.cache:
                return self.cache[key]
        try:
            out = fn()
        except Exception as e:  # noqa: BLE001
            out = ('nodata' if T._kind(e) == 'nodata' else 'err', f'{type(e).__name__}: {str(e)[:100]}')
        with self.lock:
            self.cache[key] = out
        return out

    def trading_day(self, d: date):
        cal = self.once(('cal', d.year), lambda: {str(r['date'])[:10]: r['type'] for r in self.c.calendar_year(d.year).to_dicts()})
        if isinstance(cal, tuple):
            return None, cal[1]
        if d.weekday() >= 5:
            return False, '周末'
        t = cal.get(d.isoformat())
        if t is None:      # calendar_year 只列休市、提前收盘等特殊日子（2026-12-18 实测：310 条全落在这里），没列的就是普通交易日
            return True, '普通交易日'
        return str(t).lower() not in ('full_close', 'closed', 'weekend', 'holiday'), str(t)

    def underlying_eod(self, sym: str, d: date):
        s = d.strftime('%Y%m%d')
        if sym in INDEX:
            root = INDEX_ROOT.get(sym, sym)
            r = self.once(('ieod', root, s), lambda: self.c._df(self.md.index_history_eod(root, s, s)).height)
        else:
            r = self.once(('seod', sym, s), lambda: self.c._df(self.md.stock_history_eod(sym, s, s)).height)
        if isinstance(r, tuple):
            return (False if r[0] == 'nodata' else None), r[1]
        return r > 0, f'{r} 行'

    def expirations(self, sym: str):
        r = self.once(('exp', sym), lambda: sorted(date.fromisoformat(f'{x[:4]}-{x[4:6]}-{x[6:8]}') for x in
                                                   (ymd_digits(v) for v in
                                                    self.c.option_list_expirations(sym)['expiration'].to_list())))
        return r

    def listed(self, ep: str, sym: str, exp: date, d: date, strike=None, right=None):
        """服务端日期清单里有没有 d：True / False / None（问不到），附说明。"""
        kinds = RT.get(ep, ('quote', 'trade'))
        last = ''
        for rt in kinds:
            kw = {}
            if strike is not None:
                kw['strike'] = f'{float(strike):.3f}'
            if right:
                kw['right'] = {'C': 'call', 'P': 'put'}.get(str(right).upper(), str(right))
            key = ('dates', rt, sym, exp, kw.get('strike'), kw.get('right'))
            r = self.once(key, lambda: {ymd_digits(v) for v in
                                        self.c._df(self.md.option_list_dates(rt, sym, exp.strftime('%Y%m%d'), **kw))
                                        .to_series(0).to_list()})
            if isinstance(r, tuple):
                if r[0] == 'nodata':
                    return False, f'{rt}：这个到期日清单为空'
                last = f'{rt}：{r[1]}'
                continue
            return d.strftime('%Y%m%d') in r, f'{rt}：清单 {len(r)} 天'
        return None, last


def whole_day(ask: Asker, t: dict, deadline: float) -> dict:
    rel, d = t['rel'], date.fromisoformat(t['days'][0])
    sym = rel.split('/')[1].split('=', 1)[1]
    name = rel.rsplit('/', 1)[1]
    out = dict(file=name, day=d.isoformat(), sym=sym, why=t.get('why', ''))
    if time.time() > deadline:
        out['verdict'] = '没问到（到时）'
        return out
    ep, _, _ = T._parse_name(sym, name[:-len('.parquet')])
    out['ep'] = ep
    trading, note = ask.trading_day(d)
    out['trading'] = note
    if trading is False:
        out['verdict'] = '不是交易日'
        return out
    has_u, unote = ask.underlying_eod(sym, d)
    out['underlying'] = unote
    exps = ask.expirations(sym)
    if isinstance(exps, tuple):
        out['listed'] = exps[1]
        listed = None
    else:
        later = [e for e in exps if e >= d]
        if not later:
            out['listed'] = '那天之后没有到期日'
            listed = None
        else:
            listed, out['listed'] = ask.listed(ep, sym, later[0], d)
            out['exp'] = later[0].isoformat()
    if has_u is False:
        out['verdict'] = '标的当天没有行情'
    elif listed is False:
        out['verdict'] = '服务端日期清单里没有这天'
    elif listed is True:
        out['verdict'] = '服务端清单里有这天，但请求拿不到'
    else:
        out['verdict'] = '问不到'
    return out


def partial(ask: Asker, g: dict, deadline: float) -> dict:
    rel = g['rel']
    sym = rel.split('/')[1].split('=', 1)[1]
    name = rel.rsplit('/', 1)[1]
    d = date.fromisoformat(str(g['date'])[:10])
    out = dict(file=name, day=d.isoformat(), exp=g.get('expiration'), right=g.get('right'), strike=g.get('strike'),
               check=g.get('check'), tries=g.get('tries'))
    if time.time() > deadline:
        out['verdict'] = '没问到（到时）'
        return out
    ep, _, _ = T._parse_name(sym, name[:-len('.parquet')])
    trading, note = ask.trading_day(d)
    if trading is False:
        out['verdict'] = f'不是交易日（{note}）'
        return out
    if not g.get('expiration'):
        exps = ask.expirations(sym)
        later = [e for e in exps if e >= d] if not isinstance(exps, tuple) else []
        exp, strike, right = (later[0] if later else None), None, None
    else:
        exp = date.fromisoformat(str(g['expiration'])[:10])
        strike, right = g.get('strike'), g.get('right')
    if exp is None:
        out['verdict'] = '问不到（没有到期日）'
        return out
    listed, note = ask.listed(ep, sym, exp, d, strike, right)
    out['listed'] = note
    out['verdict'] = {True: '服务端清单里有这天，但请求拿不到', False: '服务端日期清单里没有这天'}.get(listed, '问不到')
    return out


def missing_files(api, state: list[dict]) -> list[str]:
    size = {x.path[len(R.REMOTE) + 1:] for x in
            api.get_bucket_paths_info(repair.BUCKET, [f"{R.REMOTE}/{t['rel']}" for t in state])}
    lines = []
    for t in state:
        if t['rel'] in size:
            continue
        folder = t['rel'].rsplit('/', 1)[0]
        stem = t['rel'].rsplit('/', 1)[1].split('_')[0]
        try:
            near = sorted(x.path.rsplit('/', 1)[1] for x in api.list_bucket_tree(repair.BUCKET, prefix=f'{R.REMOTE}/{folder}',
                                                                                recursive=True)
                          if getattr(x, 'size', None) is not None and x.path.rsplit('/', 1)[1].startswith(stem))
        except Exception as e:  # noqa: BLE001
            near = [f'列目录出错 {type(e).__name__}: {str(e)[:80]}']
        # 年文件里有没有那天（EOD / OI 的月文件会被并成年区间文件）
        same = t['rel'].rsplit('/', 1)[1].rsplit('_', 1)[0] + '_'
        has = []
        for n in near:
            if not n.startswith(same):
                continue
            try:
                info = api.get_bucket_paths_info(repair.BUCKET, [f'{R.REMOTE}/{folder}/{n}'])
                days = repair.remote_days(f'{folder}/{n}', info[0].size)
                has.append(f"{n} {'有' if date.fromisoformat(t['days'][0]) in days else '没有'}这天")
            except Exception as e:  # noqa: BLE001
                has.append(f'{n} 读不出（{type(e).__name__}）')
        lines.append(f"{t['rel']} {t['days'][0]}：目录 {folder} 下同名开头的文件 {len(near)} 个："
                     f"{', '.join(near[:12]) or '无'}；{'；'.join(has) or '没有同规格的年文件'}")
    return lines


def run(api, client, log=print, deadline_s: float = 420) -> dict:
    t0 = time.time()
    deadline = t0 + deadline_s
    state = repair.load_state(api, log)
    p = repair.WORK / 'gaps_verify.json'
    try:
        api.download_bucket_files(repair.BUCKET, [(repair.GAPS_STATE, p)], raise_on_missing_files=True)
        gaps = json.loads(p.read_text(encoding='utf-8'))
    except Exception as e:  # noqa: BLE001
        log(f'VERIFY 读部分缺失清单失败：{type(e).__name__}: {str(e)[:120]}')
        gaps = []
    log(f'VERIFY 整天缺失 {len(state)} 条，部分缺失 {len(gaps)} 条')
    for s in missing_files(api, state):
        log(f'VERIFY 远端没有文件 {s}')
    ask = Asker(client)
    with ThreadPoolExecutor(4) as ex:
        days = list(ex.map(lambda t: whole_day(ask, t, deadline), state))
        parts = list(ex.map(lambda g: partial(ask, g, deadline), gaps))
    for x in days:
        log('VERIFY 整天 ' + json.dumps(x, ensure_ascii=False))
    for x in parts:
        log('VERIFY 部分 ' + json.dumps(x, ensure_ascii=False))
    dv, pv = Counter(x['verdict'] for x in days), Counter(x['verdict'] for x in parts)
    by_file = Counter(re.sub(r'_\d{6}(-\d{6})?$', '', x['file'][:-len('.parquet')].split('_', 1)[1]) + ' · ' + x['verdict']
                      for x in days)
    md = ['## 补漏剩余缺口核实', '', f'用时 {time.time() - t0:.0f}s', '', f'### 整天缺失 {len(days)} 条']
    md += [f'- {k}：{v}' for k, v in dv.most_common()]
    md += ['', '按数据种类：'] + [f'- {k}：{v}' for k, v in by_file.most_common(30)]
    md += ['', f'### 部分缺失 {len(parts)} 条'] + [f'- {k}：{v}' for k, v in pv.most_common()]
    text = '\n'.join(md)
    log(text)
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a', encoding='utf-8') as f:
            f.write(text + '\n')
    return dict(days=dict(dv), parts=dict(pv), elapsed=time.time() - t0, md=text)


ONCE_ID = '2026-12-18'   # 12-17 那次日历判断有误（全判成不是交易日），改后重跑                       # 改这个值就会在下一轮再核实一次
ONCE_MARK = f'_meta/repair/verify_{ONCE_ID}.md'


def once(api, client, log=print, deadline_s: float = 420) -> dict | None:
    """下载队列每轮开头调：bucket 上还没有本次核实结果（ONCE_MARK）才跑一次，跑完把汇总存到 ONCE_MARK，以后各轮跳过。"""
    if api.get_bucket_paths_info(repair.BUCKET, [ONCE_MARK]):
        return None
    res = run(api, client, log, deadline_s)
    p = repair.WORK / 'verify_once.md'
    p.write_text(res['md'], encoding='utf-8')
    api.batch_bucket_files(repair.BUCKET, add=[(str(p), ONCE_MARK)])
    return res
