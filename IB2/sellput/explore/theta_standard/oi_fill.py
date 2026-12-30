"""持仓量（option_oi）漏行（2026-12-30 数据逻辑核查线程查出）：11-23 到 12-24 每天都有一部分合约前后两天都有持仓量、偏偏那天没有。
probe()：先在 12-22 的 SPY、MU、SPXW、QQQ 上只读试请求——单天请求和存的那段（多天一起请求）比，看漏掉的合约能不能要回来，
结果写进日志（PHASEP OI 试请求），不写文件。"""
from __future__ import annotations

import json
import time
from datetime import date, timedelta

import repair
import eod_quote_fill as E

R, T = repair.R, repair.T
PROBE = (('SPY', 20261222), ('MU', 20261222), ('SPXW', 20261222), ('QQQ', 20261222))
DEC = 'partial/2026-12'


def _keys(df):
    import polars as pl
    if df is None or not df.height:
        return set()
    x = df.select(pl.col('expiration').cast(pl.String).str.replace_all('-', '').cast(pl.Int64).alias('e'),
                  pl.col('strike').cast(pl.Float64).round(3).alias('k'), pl.col('right').cast(pl.String).str.slice(0, 1).alias('r'))
    return set(x.iter_rows())


def _day(df, d: int):
    import polars as pl
    if df is None or not df.height:
        return df
    c = pl.col('date')
    return df.filter(c.cast(pl.String).str.replace_all('-', '').cast(pl.Int64) == d)


def _stored(api, sym: str, spec='oi'):
    """12 月短块里这只的持仓量（各段拼起来）。"""
    import polars as pl
    items = [it.path for it in api.list_bucket_tree(R.BUCKET, prefix=f'{DEC}/{spec}/', recursive=True)
             if getattr(it, 'type', 'file') == 'file' and it.path.endswith('.parquet') and f'underlying={sym}/' in it.path]
    parts, files = [], []
    for p in items:
        q = E._dl(api, p, repair.WORK / 'oi' / p)
        x = pl.read_parquet(q)
        q.unlink(missing_ok=True)
        if x.height:
            parts.append(x.select('date', 'expiration', 'strike', 'right', 'open_interest'))
            files.append(p.split(f'{DEC}/{spec}/', 1)[1].split('/', 1)[0])
    return (pl.concat(parts, how='vertical_relaxed') if parts else None), files


def _wd(d: int, step: int) -> int:
    x = date(d // 10000, d // 100 % 100, d % 100)
    while True:
        x += timedelta(days=step)
        if x.weekday() < 5 and x != date(2026, 12, 25):
            return int(x.strftime('%Y%m%d'))


def probe(api, client, log=print) -> dict:
    out = {}
    for sym, d in PROBE:
        rec = dict(sym=sym, day=d)
        try:
            st_all, segs = _stored(api, sym)
            pv, nx = _wd(d, -1), _wd(d, 1)
            s_d, s_p, s_n = (_keys(_day(st_all, x)) for x in (d, pv, nx))
            miss = (s_p & s_n) - s_d
            dd = date(d // 10000, d // 100 % 100, d % 100)
            t0 = time.time()
            one = T._slim_oi(T.ENDPOINTS['option-oi'](client, sym, dd, dd, {'max_dte': 3650}))
            f_d = _keys(_day(one, d))
            rec.update(segments=sorted(set(segs)), stored_day=len(s_d), stored_prev=len(s_p), stored_next=len(s_n), missing=len(miss),
                       fresh_single_day=len(f_d), recovered=len(miss & f_d), fresh_not_stored=len(f_d - s_d), stored_not_fresh=len(s_d - f_d),
                       single_s=round(time.time() - t0, 1))
            # 存的那段是多天一起请求的：同样的多天请求再要一次，看是不是多天请求才漏
            a, b = date(2026, 12, 18), date(2026, 12, 23)
            rng = T._slim_oi(T.ENDPOINTS['option-oi'](client, sym, a, b, {'max_dte': 3650}))
            r_d = _keys(_day(rng, d))
            rec.update(fresh_range_day=len(r_d), range_recovered=len(miss & r_d))
            # 漏掉的样例（到期日、行权价、call/put）
            rec['sample_missing'] = sorted(miss)[:5]
        except Exception as e:  # noqa: BLE001
            rec['error'] = f'{type(e).__name__}: {str(e)[:200]}'
        out[f'{sym}|{d}'] = rec
        log('PHASEP OI 试请求 ' + json.dumps(rec, ensure_ascii=False, default=str))
    return out
