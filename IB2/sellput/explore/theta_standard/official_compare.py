"""用 ThetaData 官方工具对照缺口（2026-12-22，用户要用官方的东西对照、把本质挖出来）：只读。

thetadatadx-py 不是 ThetaData 发布的（PyPI 页没有写明隶属关系，它自己的文档把上游数据问题转给 ThetaData 客服）。
这里用两样官方工具对同样的缺口和相邻正常日发同样的请求，记原始返回：
  1. Theta Terminal v3（官方 jar，https://downloads.thetadata.us/ThetaTerminalv3.jar，Java 21，API key 走 THETADATA_API_KEY），
     本机 REST http://127.0.0.1:25503/v3/...；
  2. 官方 Python 库 thetadata（pip install thetadata，直连服务器，不用 Terminal）。
同一账户同一时间只有一个会话：Terminal 和 Python 库先后跑、各自用完就关，都在补漏子进程登录 thetadatadx 之前做完。
结果每条打一行 OFFICIAL {json}；汇总存 bucket（OFFICIAL_MARK），存过就不再跑（改 OFFICIAL_ID 重跑）。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import repair

R, T = repair.R, repair.T
OFFICIAL_ID = '2026-12-22b'   # a：Terminal 部分跑完；官方 Python 库把大结果整个读进内存（7.5 GB）被内存看守停掉，没存结果，循环重跑
ENABLED = True
HEAVY = ('tick报价单到期·正常', '全市场')   # 官方 Python 库整表进内存，跳过这些大结果（Terminal 那边流式数行数）
OFFICIAL_MARK = f'_meta/repair/official_{OFFICIAL_ID}.md'
OFFICIAL_JSON = f'_meta/repair/official_{OFFICIAL_ID}.json'
JAR_URL = 'https://downloads.thetadata.us/ThetaTerminalv3.jar'
BASE = 'http://127.0.0.1:25503/v3'

# （标签，REST 路径，参数）；缺的日子和相邻正常日成对
CASES: list[tuple[str, str, dict]] = []


def _pair(tag, path, miss: str, ok: str, **kw):
    for d, w in ((miss, '缺'), (ok, '正常')):
        p = dict(kw)
        for k in ('date', 'start_date', 'end_date'):
            if p.get(k) == '@':
                p[k] = d
        CASES.append((f'{tag}·{w} {d}', path, p))


# 1) 整只标的整天没有
for sym, miss, ok, exp in (('SQQQ', '20190827', '20190826', '20190920'), ('QQQ', '20190828', '20190827', '20190830'),
                           ('TLT', '20190830', '20190829', '20190906'), ('AAPL', '20191024', '20191023', '20191025')):
    _pair(f'{sym} EOD全链', 'option/history/eod', miss, ok, symbol=sym, expiration='*', start_date='@', end_date='@')
    _pair(f'{sym} OI全链', 'option/history/open_interest', miss, ok, symbol=sym, expiration='*', date='@')
    _pair(f'{sym} 1m报价单到期', 'option/history/quote', miss, ok, symbol=sym, expiration=exp, date='@', interval='1m')
    _pair(f'{sym} tick报价单到期', 'option/history/quote', miss, ok, symbol=sym, expiration=exp, date='@', interval='tick')
    _pair(f'{sym} 成交单到期', 'option/history/trade', miss, ok, symbol=sym, expiration=exp, date='@')
    _pair(f'{sym} 当天合约(quote)', 'option/list/contracts/quote', miss, ok, symbol=sym, date='@')
CASES.append(('SQQQ 日期清单(quote) 到期20190920', 'option/list/dates/quote', dict(symbol='SQQQ', expiration='20190920')))
CASES.append(('全市场当天合约(quote) 20190827', 'option/list/contracts/quote', dict(date='20190827')))
CASES.append(('全市场当天合约(quote) 20190823', 'option/list/contracts/quote', dict(date='20190823')))
# 2) 只缺持仓量
for sym, miss, ok in (('IWM', '20190206', '20190205'), ('JPM', '20190206', '20190205'), ('MARA', '20161012', '20161011')):
    _pair(f'{sym} OI全链', 'option/history/open_interest', miss, ok, symbol=sym, expiration='*', date='@')
    _pair(f'{sym} EOD全链', 'option/history/eod', miss, ok, symbol=sym, expiration='*', start_date='@', end_date='@')
# 3) 汇总报价"数据损坏"的合约·日
for sym, miss, ok, exp, right, k in (('BA', '20210624', '20210623', '20210625', 'call', '277.500'),
                                      ('INTC', '20221025', '20221024', '20221028', 'call', '32.500'),
                                      ('NDXP', '20201110', '20201109', '20201127', 'put', '9025.000')):
    _pair(f'{sym} {exp}{right[0].upper()}{k} 1m报价', 'option/history/quote', miss, ok, symbol=sym, expiration=exp,
          strike=k, right=right, date='@', interval='1m')
    _pair(f'{sym} {exp}{right[0].upper()}{k} tick报价', 'option/history/quote', miss, ok, symbol=sym, expiration=exp,
          strike=k, right=right, date='@', interval='tick')
# 4) 两个 Greeks 一阶缺口
for sym, miss, ok, exp, right, k in (('QQQ', '20161026', '20161025', '20161111', 'call', '110.500'),):
    _pair(f'{sym} Greeks一阶 1m', 'option/history/greeks/first_order', miss, ok, symbol=sym, expiration=exp,
          strike=k, right=right, date='@', interval='1m')
    _pair(f'{sym} Greeks一阶 tick', 'option/history/greeks/first_order', miss, ok, symbol=sym, expiration=exp,
          strike=k, right=right, date='@', interval='tick')
    _pair(f'{sym} IV 1m', 'option/history/greeks/implied_volatility', miss, ok, symbol=sym, expiration=exp,
          strike=k, right=right, date='@', interval='1m')
# 5) MARA 2020-01-13 成交+报价
_pair('MARA 成交+报价全链', 'option/history/trade_quote', '20200113', '20200110', symbol='MARA', expiration='*', date='@')
_pair('MARA 成交全链', 'option/history/trade', '20200113', '20200110', symbol='MARA', expiration='*', date='@')
_pair('MARA 当天合约(trade)', 'option/list/contracts/trade', '20200113', '20200110', symbol='MARA', date='@')


def _summ(status: int | None, body: str, secs: float) -> dict:
    lines = [x for x in body.splitlines() if x.strip()]
    ok = status == 200
    out = dict(http=status, s=round(secs, 2))
    if ok:
        out['rows'] = max(0, len(lines) - 1)        # csv 第一行是表头
        out['head'] = lines[0][:200] if lines else ''
        if len(lines) > 1:
            out['first'] = lines[1][:200]
    else:
        out['err'] = body[:300]
    return out


def http(path: str, params: dict, timeout: float = 180) -> dict:
    """流式读：只留表头、第一行和行数（tick 全链可能上千万行，不整块读进内存）。"""
    url = f'{BASE}/{path}?' + urllib.parse.urlencode(params)
    t = time.time()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            head, first, n = None, None, 0
            for raw in r:
                line = raw.decode('utf-8', 'replace').rstrip('\r\n')
                if not line.strip():
                    continue
                if head is None:
                    head = line[:200]
                    continue
                n += 1
                if first is None:
                    first = line[:200]
            out = dict(http=r.status, s=round(time.time() - t, 2), rows=n, head=head or '')
            if first:
                out['first'] = first
            return out
    except urllib.error.HTTPError as e:
        return _summ(e.code, e.read(4000).decode('utf-8', 'replace'), time.time() - t)
    except Exception as e:  # noqa: BLE001
        return dict(http=None, err=f'{type(e).__name__}: {str(e)[:200]}', s=round(time.time() - t, 2))


def java() -> str | None:
    for k in ('JAVA_HOME_21_X64', 'JAVA_HOME_23_X64', 'JAVA_HOME_25_X64'):
        if os.environ.get(k) and Path(os.environ[k], 'bin', 'java').exists():
            return str(Path(os.environ[k], 'bin', 'java'))
    j = shutil.which('java')
    if j:
        v = subprocess.run([j, '-version'], capture_output=True, text=True).stderr
        if any(f'version "{n}' in v for n in ('21', '22', '23', '24', '25')):
            return j
    return None


def terminal(log, deadline: float) -> list[dict]:
    work = repair.WORK / 'terminal'
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    out = []
    j = java()
    if not j:
        log('OFFICIAL Terminal：没有 Java 21+，装 openjdk-21')
        subprocess.run(['sudo', 'apt-get', 'install', '-y', '-q', 'openjdk-21-jre-headless'], capture_output=True, timeout=600)
        j = java() or shutil.which('java')
    jar = work / 'ThetaTerminalv3.jar'
    urllib.request.urlretrieve(JAR_URL, jar)
    log(f'OFFICIAL Terminal jar {jar.stat().st_size} 字节，java {j}')
    logf = open(work / 'terminal.log', 'w', encoding='utf-8')
    p = subprocess.Popen([j, '-jar', str(jar)], cwd=work, stdout=logf, stderr=subprocess.STDOUT,
                         env={**os.environ})
    try:
        ready = None
        for _ in range(90):
            time.sleep(2)
            if p.poll() is not None:
                break
            r = http('option/list/expirations', dict(symbol='SPY'), timeout=20)
            if r.get('http') == 200:
                ready = r
                break
        logf.flush()
        tail = (work / 'terminal.log').read_text(encoding='utf-8', errors='replace')[-1500:]
        if not ready:
            out.append(dict(label='Terminal 启动', r=dict(err='没起来', log=tail[-800:])))
            return out
        out.append(dict(label='Terminal 启动', r=dict(ok=True, log=tail[-600:])))
        for label, path, params in CASES:
            if time.time() > deadline:
                out.append(dict(label=label, r=dict(err='到时没问')))
                continue
            r = http(path, params)
            out.append(dict(label=label, path=path, params=params, r=r))
            log('OFFICIAL terminal ' + json.dumps(out[-1], ensure_ascii=False))
    finally:
        p.terminate()
        try:
            p.wait(20)
        except subprocess.TimeoutExpired:
            p.kill()
        logf.close()
    return out


PYLIB = r'''
import json, sys, time, datetime as dt
cases = json.loads(sys.stdin.read())
from thetadata import ThetaClient
c = ThetaClient()
def conv(k, v):
    if k in ('date', 'start_date', 'end_date') and len(v) == 8:
        return dt.date(int(v[:4]), int(v[4:6]), int(v[6:]))
    return v
for label, path, params in cases:
    parts = path.split('/')
    name = '_'.join(['option'] + [x for x in parts[1:] if x not in ('quote', 'trade') or parts[1] != 'list'])
    kw = {k: conv(k, v) for k, v in params.items()}
    if parts[1] == 'list' and parts[2] == 'contracts':
        name, kw = 'option_list_contracts', {'request_type': parts[3], **kw}
    if parts[1] == 'list' and parts[2] == 'dates':
        name, kw = 'option_list_dates', {'request_type': parts[3], **kw}
    t = time.time()
    try:
        r = getattr(c, name)(**kw)
        n = len(r) if r is not None else 0
        print(json.dumps(dict(label=label, fn=name, r=dict(ok=True, rows=n, type=type(r).__name__, s=round(time.time()-t, 2))), ensure_ascii=False), flush=True)
    except Exception as e:
        print(json.dumps(dict(label=label, fn=name, r=dict(ok=False, err=f'{type(e).__name__}: {str(e)[:300]}', s=round(time.time()-t, 2))), ensure_ascii=False), flush=True)
'''


def pylib(log, deadline: float) -> list[dict]:
    out = []
    try:
        subprocess.run(['uv', 'pip', 'install', '-q', '-p', sys.executable, 'thetadata'], check=True, timeout=600,
                       capture_output=True, text=True)
        from importlib.metadata import version
        out.append(dict(label='Python 库版本', r=dict(ok=True, version=version('thetadata'))))
    except Exception as e:  # noqa: BLE001
        out.append(dict(label='Python 库安装', r=dict(err=f'{type(e).__name__}: {str(e)[:300]}')))
        return out
    left = max(60, deadline - time.time())
    try:
        p = subprocess.run([sys.executable, '-I', '-c', PYLIB], input=json.dumps([c for c in CASES if not any(h in c[0] for h in HEAVY)]), capture_output=True, text=True,
                           timeout=left, env={**os.environ})
        for line in p.stdout.splitlines():
            if line.startswith('{'):
                out.append(json.loads(line))
                log('OFFICIAL pylib ' + line)
        if p.returncode:
            out.append(dict(label='Python 库退出', r=dict(err=f'返回码 {p.returncode}：{p.stderr[-600:]}')))
    except subprocess.TimeoutExpired as e:
        out.append(dict(label='Python 库', r=dict(err=f'超时 {left:.0f}s')))
    return out


def short(r: dict) -> str:
    if 'rows' in r and (r.get('http') == 200 or r.get('ok')):
        return f"{r['rows']} 行"
    e = (r.get('err') or '')
    return f"✗{r.get('http') or ''} {e[:90]}".replace('\n', ' ')


def render(res: dict) -> str:
    py = {x['label']: x['r'] for x in res.get('pylib', [])}
    for lb, _, _ in CASES:
        if any(h in lb for h in HEAVY):
            py.setdefault(lb, dict(err='（结果太大，Python 库这条没问）'))
    lines = [f'### 官方工具对照 {OFFICIAL_ID}', '', '同一请求：Theta Terminal v3（官方 jar，REST）｜官方 Python 库 thetadata', '']
    for x in res.get('terminal', []):
        if x['label'] == 'Terminal 启动':
            lines.append(f"- Terminal 启动：{'成功' if x['r'].get('ok') else x['r'].get('err')}")
            continue
        lines.append(f"- {x['label']}：{short(x['r'])}｜{short(py.get(x['label'], {})) if py else '（Python 库还没跑）'}")
    for x in res.get('pylib', []):
        if x['label'].startswith('Python 库'):
            lines.append(f"- {x['label']}：{x['r']}")
    return '\n'.join(lines)


def _save(api, res: dict) -> None:
    repair.WORK.mkdir(parents=True, exist_ok=True)
    pm, pj = repair.WORK / 'official.md', repair.WORK / 'official.json'
    pm.write_text(res['md'], encoding='utf-8')
    pj.write_text(json.dumps(res, ensure_ascii=False, default=str), encoding='utf-8')
    api.batch_bucket_files(repair.BUCKET, add=[(str(pj), OFFICIAL_JSON), (str(pm), OFFICIAL_MARK)])


def once(api, log=print, deadline_s: float = 1500) -> dict | None:
    """Terminal 跑完先存一次（之后 Python 库那步就算整个进程被内存看守停掉，也不会每遍从头再跑 Terminal）。"""
    if not ENABLED or api.get_bucket_paths_info(repair.BUCKET, [OFFICIAL_MARK]):
        return None
    t0 = time.time()
    res = dict(terminal=[], pylib=[])
    try:
        res['terminal'] = terminal(log, t0 + deadline_s * 0.6)
    except Exception as e:  # noqa: BLE001
        res['terminal'] = [dict(label='Terminal', r=dict(err=f'{type(e).__name__}: {str(e)[:300]}'))]
    res['md'] = render(res)
    _save(api, res)
    try:
        res['pylib'] = pylib(log, t0 + deadline_s)
    except Exception as e:  # noqa: BLE001
        res['pylib'] = [dict(label='Python 库', r=dict(err=f'{type(e).__name__}: {str(e)[:300]}'))]
    res['md'] = render(res)
    res['elapsed'] = round(time.time() - t0)
    _save(api, res)
    return res
