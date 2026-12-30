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
PROBE = (('SPY', 20261222), ('MU', 20261222), ('SPXW', 20261222), ('QQQ', 20261222), ('SPXW', 20260715))
PROBE_V = 2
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
    dec_items = [it.path for it in api.list_bucket_tree(R.BUCKET, prefix=f'{DEC}/', recursive=True)
                 if getattr(it, 'type', 'file') == 'file' and it.path.endswith('.parquet') and '/option_oi/' in it.path]
    rels = [r for r in E._list(api, 'option_oi') if '/year=2026/' in r]
    for sym, d in PROBE:
        rec = dict(sym=sym, day=d)
        try:
            pv, nx = _wd(d, -1), _wd(d, 1)
            st_all = _stored_all(api, sym, dec_items, rels, {pv, d, nx})
            segs = []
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
            a, b = (date(2026, 12, 18), date(2026, 12, 23)) if d // 100 == 202612 else (dd - timedelta(days=3), dd + timedelta(days=2))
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


def probe_md(pr: dict) -> str:
    L = ['- 持仓量漏行试请求（12-22 四只、07-15 SPXW；单天 / 原来那样多天一起请求）：']
    for k, v in (pr or {}).items():
        if not isinstance(v, dict):
            L.append(f'  - {k}：{v}')
        elif v.get('error'):
            L.append(f"  - {k.replace('|', ' ')}：出错 {v['error']}")
        else:
            L.append(f"  - {k.replace('|', ' ')}：存的 {v['stored_day']} 个合约，前后两天都有、这天没存 {v['missing']} 个；"
                     f"单天请求返回 {v['fresh_single_day']} 个，要回 {v['recovered']} 个；多天请求这天返回 {v['fresh_range_day']} 个，要回 {v['range_recovered']} 个")
    return '\n'.join(L)


def probe_ok(pr: dict) -> bool:
    return any(isinstance(v, dict) and (v.get('recovered') or 0) > 0 for v in (pr or {}).values())


def _stored_all(api, sym, dec_items, rels, need):
    """这只在 2026 年整月 / 整年文件和 12 月各短块里、need 这几天的持仓量，拼起来（只读这几天的行）。"""
    import polars as pl
    months = {d // 100 for d in need}
    cand = [x for x in dec_items if f'underlying={sym}/' in x] if 202612 in months else []
    for x in rels:
        if f'underlying={sym}/' not in x:
            continue
        nm = x.rsplit('/', 1)[1]
        if any(f'month={m % 100:02d}/' in x or str(m) in nm for m in months) or '202601-202612' in nm:
            cand.append(f'{R.REMOTE}/{x}')
    parts = []
    for p in cand:
        q = E._dl(api, p, repair.WORK / 'oi' / p)
        try:
            x = (pl.scan_parquet(q).select('date', 'expiration', 'strike', 'right', 'open_interest')
                 .filter(pl.col('date').cast(pl.String).str.replace_all('-', '').cast(pl.Int64).is_in(sorted(need))).collect())
        except Exception:  # noqa: BLE001
            x = None
        q.unlink(missing_ok=True)
        if x is not None and x.height:
            parts.append(x)
    return pl.concat(parts, how='vertical_relaxed') if parts else None


def fill(api, client, log, st, deadline) -> bool:
    """照核查清单逐个（标的, 日期）单天重新请求；只收「前一或后一交易日存过、这天没存」的合约，
    另存 rebuilt/option_oi/underlying=S/year=2026/S_oi_refill_YYYYMM.parquet（source=single_day_request）。
    12-28：清单里的标的也单天请求一次，收「12-24 存过、12-28 没存」的合约。官方文件不动。"""
    import polars as pl
    from collections import defaultdict
    from concurrent.futures import ThreadPoolExecutor
    import oi_missing as M
    res = st.setdefault('oi_fill', {})
    by_sym = defaultdict(set)
    for sym, d, _ in M.ROWS:
        by_sym[sym].add(d)
    for sym in list(by_sym):
        by_sym[sym].add(20261228)
    dec_items = [it.path for it in api.list_bucket_tree(R.BUCKET, prefix=f'{DEC}/', recursive=True)
                 if getattr(it, 'type', 'file') == 'file' and it.path.endswith('.parquet') and '/option_oi/' in it.path]
    nov = [r for r in E._list(api, 'option_oi') if '/year=2026/' in r]
    for sym in sorted(by_sym, key=lambda s: -len(by_sym[s])):
        if sym in res:
            continue
        if time.time() > deadline:
            return False
        rec = dict(sym=sym, days=len(by_sym[sym]))
        try:
            need = {x for d in by_sym[sym] for x in (d, _wd(d, -1), _wd(d, 1))}
            sto = _stored_all(api, sym, dec_items, nov, need)
            bad, got = {}, []

            def one(d):
                dd = date(d // 10000, d // 100 % 100, d % 100)
                try:
                    return d, T._slim_oi(T.ENDPOINTS['option-oi'](client, sym, dd, dd, {'max_dte': 3650}))
                except Exception as e_:  # noqa: BLE001
                    bad[d] = f'{type(e_).__name__}: {str(e_)[:100]}'
                    return d, None
            with ThreadPoolExecutor(4) as ex:
                fres = list(ex.map(one, sorted(by_sym[sym])))
            added = 0
            for d, fr in fres:
                if fr is None or not fr.height:
                    continue
                s_d = _keys(_day(sto, d))
                pv = _keys(_day(sto, _wd(d, -1)))
                nx = _keys(_day(sto, _wd(d, 1))) if d != 20261228 else set()
                want = (pv | nx) - s_d
                frd = _day(fr, d)
                if frd is None or not frd.height or not want:
                    continue
                k = frd.with_columns(pl.col('expiration').cast(pl.String).str.replace_all('-', '').cast(pl.Int64).alias('_e'),
                                     pl.col('strike').cast(pl.Float64).round(3).alias('_k'),
                                     pl.col('right').cast(pl.String).str.slice(0, 1).alias('_r'))
                w = pl.DataFrame(list(want), schema=['_e', '_k', '_r'], orient='row')
                add = k.join(w, on=['_e', '_k', '_r'], how='inner').drop('_e', '_k', '_r')
                if add.height:
                    got.append(add)
                    added += add.height
            rec.update(added=added, bad_days=bad or None)
            if not got:
                rec['status'] = '单天重新请求也没有这些合约，源头没有' if not bad else f'没要到；{len(bad)} 天请求报错'
            else:
                df = pl.concat(got, how='vertical_relaxed').with_columns(pl.lit(sym).alias('symbol'),
                                                                          pl.lit('single_day_request').alias('source'))
                files = []
                for ym in sorted({int(str(x).replace('-', '')[:6]) for x in df['date'].to_list()}):
                    part = df.filter(pl.col('date').cast(pl.String).str.replace_all('-', '').str.slice(0, 6).cast(pl.Int64) == ym)
                    rrel = f'option_oi/underlying={sym}/year={ym // 100}/{sym}_oi_refill_{ym}.parquet'
                    p = repair.WORK / 'oi_out' / rrel
                    p.parent.mkdir(parents=True, exist_ok=True)
                    part.write_parquet(p, compression='zstd', compression_level=19)
                    pj = p.parent / (p.name + '.json')
                    pj.write_text(json.dumps(dict(
                        note='持仓量漏行（数据逻辑核查线程 2026-12-30 查出：前后交易日都有、这天没有）。本文件是 2026-12-30 单天重新请求 ThetaData '
                             '要回来的这些合约·日，只收前一或后一交易日存过、这天没存的合约。官方文件未改动。',
                        rows=part.height, days=sorted({str(x) for x in part['date'].to_list()}), created=E._now()),
                        ensure_ascii=False, indent=1, default=str), encoding='utf-8')
                    api.batch_bucket_files(repair.BUCKET, add=[(str(p), f'{E.PREFIX}/{rrel}'), (str(pj), f'{E.PREFIX}/{rrel}.json')])
                    q = repair.WORK / 'oi_chk' / rrel
                    n = pl.read_parquet(E._dl(api, f'{E.PREFIX}/{rrel}', q)).height
                    q.unlink(missing_ok=True)
                    p.unlink(missing_ok=True)
                    files.append(dict(file=f'{E.PREFIX}/{rrel}', rows=part.height, readback=n))
                rec.update(files=files, status=f'已另存 {added} 行' + (f'；{len(bad)} 天请求报错' if bad else ''))
        except Exception as e:  # noqa: BLE001
            rec['status'] = f'出错 {type(e).__name__}: {str(e)[:150]}'
        if not str(rec['status']).startswith('出错'):
            res[sym] = rec
        log('PHASEP OI 补漏 ' + json.dumps(rec, ensure_ascii=False, default=str)[:600])
        E._save(api, st.get('_prog_path', '_meta/repair/phase_p_progress.json'), st)
    return True


def md(st) -> str:
    f = st.get('oi_fill', {})
    if not f:
        return ''
    from collections import Counter
    c = Counter('已另存' if str(v.get('status', '')).startswith('已另存') else str(v.get('status', ''))[:16] for v in f.values())
    return (f"- 持仓量漏行（核查清单 07-15、11-23..12-24，加 12-28）单天重新请求：{len(f)} 只：" + '；'.join(f'{k} {n} 只' for k, n in c.most_common())
            + f"；另存 {sum(v.get('added', 0) for v in f.values())} 行，文件 rebuilt/option_oi/underlying=S/year=Y/S_oi_refill_YYYYMM.parquet")
