"""数据核查线程 12-24 报的第二批缺口（订阅到期前先做要 ThetaData 的部分）：

1. 池标的等 EOD 收盘 bid、ask 同为 0 的 4,105 个标的·日（eodq_pool_list）：同 eod_quote_fill，用 at-time 收盘时点报价补，
   每只先在自己 EOD 正常的日子上对照 16:00 / 16:15 选时点，一致率达标才补；另存 rebuilt/…_eod_closequote_<YYYYMM>.parquet（与已有的合并）。
2. 2016-10-10、2017-06-26 全部标的 EOD 成交列（open/high/low/close/volume/count）为 0、报价正常：现在重新请求 EOD 看服务端改没改；
   改了就按天另存 refetched/；没改就登记为已知故障（核心标的订阅后可从已存 trade_quote 重算）。
3. 持仓量某天只有一部分合约：扫 2018 年全部 OI 文件找 2018-09-04 这类比前后两天少一半以上的标的·日，另加 NDXP 2020-08-11、
   SPY 2019-08-27 / 08-30（EOD 和 OI）；逐个重新请求，比已存的多就按天另存 refetched/，否则登记已知故障。
4. 2019-10-10 持仓量与 2019-10-09 一模一样：重新请求一次比对，一样就登记已知故障。

存放：refetched/<数据集>/underlying=<SYM>/year=<YYYY>/<SYM>_<eod|oi>_<YYYYMMDD>.parquet（ThetaData 官方原样响应，旁边 .json 记请求、
已存行数、新行数）；补不了的进 _meta/repair/known_faults.json（原因、证据）。官方文件一概不动。可跨轮续做（PROG）。"""
from __future__ import annotations

import json
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import repair
import eod_quote_fill as E

R, T = repair.R, repair.T
PROG = '_meta/repair/phase_o_progress.json'
FAULTS = '_meta/repair/known_faults.json'
REF = 'refetched'
WORK = repair.WORK / 'phase_o'


def _ds(d: int) -> str:
    return str(d)


def _best_file(files: dict, ds: str, sym: str, y: int, kind: str) -> str | None:
    c = []
    for r in files:
        if f'underlying={sym}/' not in r or f'year={y}/' not in r:
            continue
        stem = r.rsplit('/', 1)[1][:-len('.parquet')]
        p = T._parse_name(sym, stem)
        if not p or p[0] != kind:
            continue
        prm = p[1]
        if prm.get('strike_range') or prm.get('right', 'both') != 'both':
            continue
        c.append((int(prm.get('max_dte') or 0), r))
    return max(c)[1] if c else None


def _dte(sym: str, rel: str) -> int:
    return int(T._parse_name(sym, rel.rsplit('/', 1)[1][:-len('.parquet')])[1].get('max_dte') or 3650)


def _read(api, rel: str, cols=None):
    import polars as pl
    q = WORK / 'f' / rel
    if not q.exists():
        E._dl(api, f'{R.REMOTE}/{rel}', q)
    return pl.read_parquet(q, columns=cols)


def _save_ref(api, df, ds: str, sym: str, d: int, kind: str, meta: dict, log) -> str:
    import polars as pl
    y = d // 10000
    rel = f'{ds}/underlying={sym}/year={y}/{sym}_{kind}_{d}.parquet'
    p = WORK / 'out' / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(p, compression='zstd', compression_level=19)
    pj = p.parent / (p.name + '.json')
    pj.write_text(json.dumps({**meta, 'created': E._now(),
                              'note': 'ThetaData 官方原样响应，2026-12 重新请求这一天得到；已存的官方文件这一天不全或成交列为 0，未改动。'},
                             ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    api.batch_bucket_files(repair.BUCKET, add=[(str(p), f'{REF}/{rel}'), (str(pj), f'{REF}/{rel}.json')])
    q = WORK / 'chk' / rel
    try:
        n = pl.read_parquet(E._dl(api, f'{REF}/{rel}', q)).height
        ok = n == df.height
    finally:
        q.unlink(missing_ok=True)
        p.unlink(missing_ok=True)
    log(f'PHASEO 另存 {REF}/{rel} {df.height} 行，读回 {"一致" if ok else "不一致"}')
    return f'{REF}/{rel}' if ok else ''


def _live_eod(client, sym, d, dte):
    return client.option_history_eod(symbol=sym, expiration='*', start_date=_ds(d), end_date=_ds(d), right='both', max_dte=dte)


def _live_oi(client, sym, d, dte):
    return client.option_history_open_interest(symbol=sym, expiration='*', start_date=_ds(d), end_date=_ds(d),
                                               right='both', max_dte=dte)


# ------------------------------------------------------------------ 探针
def probes(api, client, log, eod, oi) -> dict:
    import polars as pl
    out = {}
    for sym, d in (('SPY', 20161010), ('AAPL', 20161010), ('SPY', 20170626), ('QQQ', 20170626)):
        rel = _best_file(eod, 'option_eod', sym, d // 10000, 'option-eod')
        rec = {}
        try:
            s = _read(api, rel).filter(pl.col('date') == d)
            rec['stored'] = dict(rows=s.height, vol_share=round(float((s['volume'] > 0).mean()), 3) if s.height else None)
            lv = _live_eod(client, sym, d, _dte(sym, rel))
            rec['live'] = dict(rows=lv.height, vol_share=round(float((lv['volume'] > 0).mean()), 3) if lv.height else None,
                               ask_share=round(float((lv['ask'] > 0).mean()), 3) if lv.height else None)
        except Exception as e:  # noqa: BLE001
            rec['err'] = f'{type(e).__name__}: {str(e)[:160]}'
        out[f'EOD 成交列 {sym} {d}'] = rec
    for sym in ('SPY', 'QQQ', 'AAPL'):
        rec = {}
        try:
            rel = _best_file(oi, 'option_oi', sym, 2019, 'option-oi')
            s = _read(api, rel)
            a = s.filter(pl.col('date') == 20191009).select('expiration', 'strike', 'right', 'open_interest')
            b = s.filter(pl.col('date') == 20191010).select('expiration', 'strike', 'right', pl.col('open_interest').alias('oi_b'))
            j = a.join(b, on=['expiration', 'strike', 'right'])
            rec['stored_same_as_prev'] = round(float((j['open_interest'] == j['oi_b']).mean()), 4) if j.height else None
            lv = _live_oi(client, sym, 20191010, _dte(sym, rel)).select('expiration', 'strike', 'right', pl.col('open_interest').alias('oi_l'))
            j2 = a.join(lv, on=['expiration', 'strike', 'right'])
            rec['live_rows'] = lv.height
            rec['live_same_as_prev'] = round(float((j2['open_interest'] == j2['oi_l']).mean()), 4) if j2.height else None
        except Exception as e:  # noqa: BLE001
            rec['err'] = f'{type(e).__name__}: {str(e)[:160]}'
        out[f'持仓量 2019-10-10 与 10-09 {sym}'] = rec
    log('PHASEO 探针 ' + json.dumps(out, ensure_ascii=False, default=str))
    return out


# ------------------------------------------------------------------ 持仓量 / EOD 部分缺失的天
def partial_days(api, log, oi, eod) -> list[tuple]:
    """2018 年 OI 文件里某天行数不到前后交易日较小者 60% 的（只看 2018-09-04），加上点名的几个。"""
    import polars as pl
    cand = []
    rels = sorted(r for r in oi if 'year=2018/' in r)
    by_sym = defaultdict(list)
    for r in rels:
        by_sym[r.split('/')[1].split('=', 1)[1]].append(r)
    for sym, rs in sorted(by_sym.items()):
        rel = _best_file({r: 0 for r in rs}, 'option_oi', sym, 2018, 'option-oi')
        if not rel:
            continue
        try:
            g = (pl.scan_parquet(E._dl(api, f'{R.REMOTE}/{rel}', WORK / 'scan' / rel))
                 .filter(pl.col('date').is_in([20180831, 20180904, 20180905])).group_by('date').len().collect())
            n = dict(g.iter_rows())
            ref = min(n.get(20180831, 0), n.get(20180905, 0))
            if ref >= 20 and n.get(20180904, 0) < 0.6 * ref:
                cand.append(('option_oi', sym, 20180904, n.get(20180904, 0), ref, rel))
        except Exception as e:  # noqa: BLE001
            log(f'PHASEO 扫 {rel} 出错 {type(e).__name__}')
        finally:
            (WORK / 'scan' / rel).unlink(missing_ok=True)
    for ds, sym, d in (('option_oi', 'NDXP', 20200811), ('option_eod', 'SPY', 20190827), ('option_eod', 'SPY', 20190830),
                       ('option_oi', 'SPY', 20190827), ('option_oi', 'SPY', 20190830)):
        files = oi if ds == 'option_oi' else eod
        rel = _best_file(files, ds, sym, d // 10000, 'option-oi' if ds == 'option_oi' else 'option-eod')
        if rel:
            cand.append((ds, sym, d, None, None, rel))
    log(f'PHASEO 部分缺失的天 {len(cand)} 个：' + '、'.join(f'{c[1]} {c[2]} {c[0]}' for c in cand[:80]))
    return cand


def refetch_partial(api, client, log, st, deadline) -> None:
    import polars as pl
    done = st.setdefault('partial_done', {})
    for ds, sym, d, n_day, ref, rel in [tuple(x) for x in st['partial']]:
        key = f'{ds}|{sym}|{d}'
        if key in done:
            continue
        if time.time() > deadline:
            return
        rec = dict(ds=ds, sym=sym, day=d, file=rel)
        try:
            s = _read(api, rel).filter(pl.col('date') == d)
            rec['stored_rows'] = s.height
            rec['neighbour_rows'] = ref
            lv = (_live_oi if ds == 'option_oi' else _live_eod)(client, sym, d, _dte(sym, rel))
            rec['live_rows'] = lv.height
            if lv.height > max(s.height * 1.2, s.height + 10):
                rec['file_ref'] = _save_ref(api, lv, ds, sym, d, 'oi' if ds == 'option_oi' else 'eod',
                                            dict(request=f'{ds} {sym} {d} expiration=* max_dte={_dte(sym, rel)}', official_file=rel,
                                                 stored_rows=s.height, live_rows=lv.height), log)
                rec['status'] = '重新请求拿到更多，已另存' if rec['file_ref'] else '另存读回不一致'
            else:
                rec['status'] = '重新请求也一样少，登记已知故障'
        except Exception as e:  # noqa: BLE001
            rec['status'] = f'出错 {type(e).__name__}: {str(e)[:150]}'
        log('PHASEO 部分 ' + json.dumps(rec, ensure_ascii=False, default=str))
        done[key] = rec
        E._save(api, PROG, st)


# ------------------------------------------------------------------ EOD 成交列为 0 的两天
def refetch_trade_days(api, client, log, st, eod, deadline) -> None:
    """只有探针显示服务端现在给了成交列才做：两天全部有 EOD 文件的标的重新请求，另存 refetched/。"""
    done = st.setdefault('tradeday_done', {})
    syms = sorted({r.split('/')[1].split('=', 1)[1] for r in eod})
    jobs = [(s, d) for d in (20161010, 20170626) for s in syms if f'{s}|{d}' not in done]
    for s, d in jobs:
        if time.time() > deadline:
            return
        rel = _best_file(eod, 'option_eod', s, d // 10000, 'option-eod')
        rec = dict(sym=s, day=d)
        if not rel:
            rec['status'] = '没有文件'
        else:
            try:
                lv = _live_eod(client, s, d, _dte(s, rel))
                if lv.height and float((lv['volume'] > 0).mean()) > 0:
                    rec['file_ref'] = _save_ref(api, lv, 'option_eod', s, d, 'eod',
                                                dict(request=f'option_eod {s} {d} max_dte={_dte(s, rel)}', official_file=rel,
                                                     live_rows=lv.height), log)
                    rec['status'] = '已另存' if rec['file_ref'] else '读回不一致'
                else:
                    rec['status'] = '服务端成交列仍为 0' if lv.height else '服务端没数据'
            except Exception as e:  # noqa: BLE001
                rec['status'] = f'出错 {type(e).__name__}: {str(e)[:120]}'
        done[f'{s}|{d}'] = rec
        if len(done) % 50 == 0:
            E._save(api, PROG, st)
    E._save(api, PROG, st)


# ------------------------------------------------------------------ 池标的收盘报价
def pool_closequote(api, client, log, st, eod, deadline) -> None:
    import polars as pl
    from eodq_pool_list import ROWS
    by = defaultdict(list)
    for sym, d, n, z, vol, sparse in ROWS:
        by[sym].append(d)
    val = st.setdefault('pool_val', {})
    done = st.setdefault('pool_done', {})
    order = sorted(by, key=lambda s: -len(by[s]))
    for sym in order:
        if time.time() > deadline:
            return
        days = sorted(by[sym])
        # 1) 对照：这只自己 EOD 正常（ask>0 占比 ≥ 0.8）的日子，挑离第一个缺口日最近的 3 天
        if sym not in val:
            rec = {}
            try:
                yrs = sorted({d // 10000 for d in days})
                pool = []
                for y in [yrs[0] - 1, *yrs, yrs[-1] + 1]:
                    rel = _best_file(eod, 'option_eod', sym, y, 'option-eod')
                    if not rel:
                        continue
                    x = _read(api, rel, ['date', 'ask'])
                    g = x.group_by('date').agg((pl.col('ask') > 0).mean().alias('s'), pl.len().alias('n'))
                    pool += [(r[0], rel) for r in g.filter((pl.col('s') >= 0.8) & (pl.col('n') >= 4)).iter_rows()]
                pool.sort(key=lambda t: abs(t[0] - days[0]))
                vd = pool[:3]
                rec['check_days'] = [v[0] for v in vd]
                if not vd:
                    rec['source'] = None
                    rec['why'] = '这只的 EOD 没有收盘报价正常的日子，无从对照，不补'
                else:
                    cand = {}
                    for hm in ('16:15:00', '16:00:00'):
                        try:
                            ev = pl.concat([_read(api, rel).filter(pl.col('date') == d) for d, rel in vd])
                            src = pl.concat([E._at_time(client, sym, d, hm, _dte(sym, rel)) for d, rel in vd])
                            cand[hm] = E._match(ev, src)
                        except Exception as e:  # noqa: BLE001
                            cand[hm] = dict(err=f'{type(e).__name__}: {str(e)[:120]}')
                    rec['check'] = cand
                    best = max((k for k in cand if 'match' in cand[k]), key=lambda k: cand[k]['match'], default=None)
                    if best and cand[best]['match'] >= E.MIN_MATCH and cand[best].get('cover', 0) >= 0.8:
                        rec['source'] = f'at_{best[:2]}{best[3:5]}'
                        rec['time'] = best
                    else:
                        rec['source'] = None
                        rec['why'] = f'对照一致率不够（{json.dumps(cand, ensure_ascii=False)[:200]}），不补'
            except Exception as e:  # noqa: BLE001
                rec = dict(source=None, why=f'对照出错 {type(e).__name__}: {str(e)[:150]}')
            val[sym] = rec
            log('PHASEO 对照 ' + json.dumps({sym: rec}, ensure_ascii=False, default=str))
            E._save(api, PROG, st)
        rec = val[sym]
        if not rec.get('source'):
            continue
        # 2) 按月补
        months = defaultdict(list)
        for d in days:
            months[d // 100].append(d)
        for ym, ds_ in sorted(months.items()):
            k = f'{sym}|{ym}'
            if k in done:
                continue
            if time.time() > deadline:
                return
            out = dict(sym=sym, month=ym, days=len(ds_), source=rec['source'])
            try:
                rel = _best_file(eod, 'option_eod', sym, ym // 100, 'option-eod')
                off = _read(api, rel).filter(pl.col('date').is_in(ds_))
                hole = off.filter((pl.col('bid') == 0) & (pl.col('ask') == 0)).select(*E.KEYS)
                with ThreadPoolExecutor(4) as ex:
                    parts = list(ex.map(lambda d: E._at_time(client, sym, d, rec['time'], _dte(sym, rel)), ds_))
                src = pl.concat([p for p in parts if p.height]) if any(p.height for p in parts) else None
                if src is None:
                    out['status'] = '收盘时点报价也没有'
                else:
                    src = src.filter(pl.col('ask') > 0).unique(subset=E.KEYS, keep='last')
                    f = hole.join(src, on=E.KEYS, how='inner').with_columns(pl.lit(rec['source']).alias('source'),
                                                                            pl.lit(sym).alias('symbol'))
                    out.update(hole_rows=hole.height, filled_rows=f.height)
                    if f.height:
                        y = ym // 100
                        rrel = f'option_eod/underlying={sym}/year={y}/{sym}_eod_closequote_{ym}.parquet'
                        old = None
                        if api.get_bucket_paths_info(repair.BUCKET, [f'{E.PREFIX}/{rrel}']):
                            old = pl.read_parquet(E._dl(api, f'{E.PREFIX}/{rrel}', WORK / 'old' / rrel))
                            old = old.join(f.select(E.KEYS), on=E.KEYS, how='anti')
                            f = pl.concat([old.select(f.columns).cast(f.schema), f])
                        p = WORK / 'out' / rrel
                        p.parent.mkdir(parents=True, exist_ok=True)
                        f.write_parquet(p, compression='zstd', compression_level=19)
                        pj = p.parent / (p.name + '.json')
                        pj.write_text(json.dumps(dict(
                            note='ThetaData 官方 EOD 文件里这些合约·日的收盘 bid / ask 两侧同为 0；本文件只补报价列，来源见 source 列。官方文件未改动。',
                            official_file=f'{R.REMOTE}/{rel}', source=rec['source'], rule=f'ThetaData at-time 报价（{rec["time"]} 以前最后一笔 NBBO）',
                            check=rec.get('check'), check_days=rec.get('check_days'), rows=f.height, created=E._now(),
                            keys=E.KEYS), ensure_ascii=False, indent=1, default=str), encoding='utf-8')
                        api.batch_bucket_files(repair.BUCKET, add=[(str(p), f'{E.PREFIX}/{rrel}'), (str(pj), f'{E.PREFIX}/{rrel}.json')])
                        n = pl.read_parquet(E._dl(api, f'{E.PREFIX}/{rrel}', WORK / 'chk' / rrel)).height
                        (WORK / 'chk' / rrel).unlink(missing_ok=True)
                        p.unlink(missing_ok=True)
                        out['readback'] = 'ok' if n == f.height else f'远端 {n} ≠ {f.height}'
                        out['file'] = f'{E.PREFIX}/{rrel}'
                        out['status'] = '已补' if out['readback'] == 'ok' else '读回不一致'
                    else:
                        out['status'] = '收盘时点报价里没有这些合约'
            except Exception as e:  # noqa: BLE001
                out['status'] = f'出错 {type(e).__name__}: {str(e)[:150]}'
            done[k] = out
            log('PHASEO 池补 ' + json.dumps(out, ensure_ascii=False, default=str))
            E._save(api, PROG, st)


# ------------------------------------------------------------------ 成交列为 0 的两天：池标的用逐笔成交重算（订阅期内才能请求）
TRADE_DAYS = {20161010: 20161007, 20170626: 20170623}     # 缺的那天 → 对照用的前一交易日
AGG = ['open', 'high', 'low', 'close', 'volume', 'count']


def _agg_trades(tq):
    import polars as pl
    if tq is None or not tq.height:
        return None
    tq = tq.sort([c for c in ('ms_of_day', 'sequence') if c in tq.columns])
    return tq.group_by(E.KEYS).agg(pl.col('price').first().alias('open'), pl.col('price').max().alias('high'),
                                   pl.col('price').min().alias('low'), pl.col('price').last().alias('close'),
                                   pl.col('size').sum().cast(pl.Int64).alias('volume'), pl.len().cast(pl.Int64).alias('count'))


def _trades(client, sym, d, dte, win):
    r = client.option_history_trade_quote(symbol=sym, expiration='*', date=str(d), start_time=win[0], end_time=win[1],
                                          max_dte=dte)
    return r


def _norm_tq(df):
    import polars as pl
    for c in ('date', 'expiration'):
        if c in df.columns and df.schema[c] != pl.Int32:
            df = df.with_columns(pl.col(c).cast(pl.String).str.replace_all('-', '').str.slice(0, 8).cast(pl.Int32))
    return df.with_columns(pl.col('strike').cast(pl.Float64), pl.col('right').cast(pl.String).str.slice(0, 1).str.to_uppercase())


def _agg_match(official, agg) -> dict:
    import polars as pl
    o = official.filter(pl.col('volume') > 0).select(*E.KEYS, *AGG)
    if not o.height or agg is None:
        return dict(n=o.height, cover=0.0, match=0.0)
    j = o.join(agg, on=E.KEYS, how='inner', suffix='_a')
    if not j.height:
        return dict(n=o.height, cover=0.0, match=0.0)
    eq = pl.lit(True)
    for c in AGG:
        eq = eq & ((pl.col(c).cast(pl.Float64) - pl.col(f'{c}_a').cast(pl.Float64)).abs() < 1e-9)
    return dict(n=o.height, cover=round(j.height / o.height, 4), match=round(j.select(eq.mean()).item(), 4),
                vol_match=round(j.select((pl.col('volume') == pl.col('volume_a')).mean()).item(), 4))


def pool_trade_days(api, client, log, st, eod, deadline) -> None:
    """服务端 EOD 这两天成交列仍为 0 时：核心 79 只以外的标的逐只请求当天全部逐笔成交，按合约汇总 OHLC、成交量、笔数。
    先在前一交易日上拿同样的汇总和官方 EOD 逐值对照（两种时间窗选一致率高的），一致率达标才写。
    另存 rebuilt/option_eod/underlying=<SYM>/year=<YYYY>/<SYM>_eod_tradeagg_<YYYYMMDD>.parquet（只含有成交的合约）。"""
    import polars as pl
    import manifest as M
    core = set(M.ALL79)
    val = st.setdefault('tradeagg_val', {})
    done = st.setdefault('tradeagg_done', {})
    syms = sorted({r.split('/')[1].split('=', 1)[1] for r in eod} - core)
    # 对照：取几只池标的在前一交易日上选时间窗
    if 'win' not in val:
        res = {}
        for win in (('09:30:00', '16:15:00'), ('00:00:00', '20:00:00')):
            ms = []
            big = sorted(((sz, r.split('/')[1].split('=', 1)[1]) for r, sz in eod.items()
                          if 'year=2016/' in r and r.split('/')[1].split('=', 1)[1] in syms), reverse=True)
            for sym in [x[1] for x in big[:8]]:
                for d, prev in TRADE_DAYS.items():
                    rel = _best_file(eod, 'option_eod', sym, prev // 10000, 'option-eod')
                    if not rel:
                        continue
                    try:
                        off = _read(api, rel).filter(pl.col('date') == prev)
                        agg = _agg_trades(_norm_tq(_trades(client, sym, prev, _dte(sym, rel), win)))
                        ms.append(_agg_match(off, agg))
                    except Exception as e:  # noqa: BLE001
                        ms.append(dict(err=f'{type(e).__name__}: {str(e)[:100]}'))
                if len([m for m in ms if 'match' in m]) >= 6:
                    break
            ok = [m for m in ms if 'match' in m and m['n']]
            res['-'.join(w[:5] for w in win)] = dict(samples=len(ok), n=sum(m['n'] for m in ok),
                                                     match=round(sum(m['match'] * m['n'] for m in ok) / max(1, sum(m['n'] for m in ok)), 4),
                                                     vol_match=round(sum(m.get('vol_match', 0) * m['n'] for m in ok) / max(1, sum(m['n'] for m in ok)), 4),
                                                     cover=round(sum(m['cover'] * m['n'] for m in ok) / max(1, sum(m['n'] for m in ok)), 4))
        best = max(res, key=lambda k: (res[k]['vol_match'], res[k]['match']))
        val['check'] = res
        val['win'] = best if res[best]['vol_match'] >= E.MIN_MATCH and res[best]['cover'] >= 0.8 else None
        log('PHASEO 成交汇总对照 ' + json.dumps(val, ensure_ascii=False))
        E._save(api, PROG, st)
    if not val.get('win'):
        return
    a, b = val['win'].split('-')
    win = (f'{a}:00', f'{b}:00')
    jobs = [(s, d) for d in TRADE_DAYS for s in syms if f'{s}|{d}' not in done]

    def one(job):
        s, d = job
        rel = _best_file(eod, 'option_eod', s, d // 10000, 'option-eod')
        rec = dict(sym=s, day=d)
        if not rel:
            rec['status'] = '没有文件'
            return rec
        try:
            off = _read(api, rel, ['date', 'volume']).filter(pl.col('date') == d)
            if not off.height:
                rec['status'] = '这天没有 EOD 行'
                return rec
            if float((off['volume'] > 0).mean()) > 0:
                rec['status'] = '官方这天成交列不为 0，不用补'
                return rec
            agg = _agg_trades(_norm_tq(_trades(client, s, d, _dte(s, rel), win)))
            if agg is None:
                rec['status'] = '当天没有成交'
                return rec
            agg = agg.with_columns(pl.lit(f'trade_quote_{val["win"]}').alias('source'), pl.lit(s).alias('symbol'))
            y = d // 10000
            rrel = f'option_eod/underlying={s}/year={y}/{s}_eod_tradeagg_{d}.parquet'
            p = WORK / 'out' / rrel
            p.parent.mkdir(parents=True, exist_ok=True)
            agg.write_parquet(p, compression='zstd', compression_level=19)
            pj = p.parent / (p.name + '.json')
            pj.write_text(json.dumps(dict(
                note='官方 EOD 这一天成交列（open/high/low/close/volume/count）全为 0、报价正常；本文件按同一天 ThetaData 逐笔成交'
                     '（trade_quote）按合约汇总，只含有成交的合约。官方文件未改动。',
                official_file=f'{R.REMOTE}/{rel}', window=val['win'], check=val.get('check'), rows=agg.height,
                created=E._now(), keys=E.KEYS), ensure_ascii=False, indent=1, default=str), encoding='utf-8')
            api.batch_bucket_files(repair.BUCKET, add=[(str(p), f'{E.PREFIX}/{rrel}'), (str(pj), f'{E.PREFIX}/{rrel}.json')])
            q = WORK / 'chk' / rrel
            n = pl.read_parquet(E._dl(api, f'{E.PREFIX}/{rrel}', q)).height
            q.unlink(missing_ok=True)
            p.unlink(missing_ok=True)
            rec.update(rows=agg.height, file=f'{E.PREFIX}/{rrel}', status='已补' if n == agg.height else f'读回不一致 {n}')
        except Exception as e:  # noqa: BLE001
            rec['status'] = f'出错 {type(e).__name__}: {str(e)[:120]}'
        return rec
    for i in range(0, len(jobs), 16):
        if time.time() > deadline:
            return
        with ThreadPoolExecutor(4) as ex:
            for rec in ex.map(one, jobs[i:i + 16]):
                if not str(rec.get('status', '')).startswith('出错'):
                    done[f'{rec["sym"]}|{rec["day"]}'] = rec
        E._save(api, PROG, st)


# ------------------------------------------------------------------ 核对 remapped/：每条换代码取来的数据是不是这只自己的链
REMAP = 'remapped'
QUAR = 'remapped/_quarantine'


def _cont(cur, nb, ds: str) -> dict:
    """同一批合约在相邻交易日的连续性：EOD 比中间价（或收盘价），Greeks EOD 比标的价，持仓量比数量。返回中位比值与配上的合约数。"""
    import polars as pl
    if not nb.height or not cur.height:
        return dict(n=0)
    if ds == 'option_greeks_eod' and 'underlying_price' in cur.columns:
        a = cur.filter(pl.col('underlying_price') > 0)['underlying_price'].median()
        b = nb.filter(pl.col('underlying_price') > 0)['underlying_price'].median()
        return dict(n=cur.height, ratio=round(float(a) / float(b), 4) if a and b else None, what='标的价')
    if ds == 'option_oi':
        j = cur.select(*E.KEYS, 'open_interest').join(nb.select(*E.KEYS, pl.col('open_interest').alias('o2')), on=E.KEYS)
        j = j.filter((pl.col('open_interest') > 0) & (pl.col('o2') > 0))
        if not j.height:
            return dict(n=0)
        return dict(n=j.height, ratio=round(float((j['open_interest'] / j['o2']).median()), 4), what='持仓量')

    def mid(x):
        return x.with_columns(pl.when((pl.col('bid') > 0) & (pl.col('ask') > 0)).then((pl.col('bid') + pl.col('ask')) / 2)
                              .otherwise(pl.col('close')).alias('m')).filter(pl.col('m') > 0).select(*E.KEYS, 'm')
    j = mid(cur).join(mid(nb).rename({'m': 'm2'}), on=E.KEYS)
    if not j.height:
        return dict(n=0)
    return dict(n=j.height, ratio=round(float((j['m'] / j['m2']).median()), 4), what='中间价')


def remap_check(api, log, st) -> dict:
    import re
    import polars as pl
    items = [it.path for it in api.list_bucket_tree(repair.BUCKET, prefix=REMAP, recursive=True)
             if getattr(it, 'type', 'file') == 'file' and it.path.endswith('.parquet') and '/_quarantine/' not in it.path]
    syms_all = set()
    for ds in ('option_eod', 'option_oi', 'option_greeks_eod'):
        syms_all |= {r.split('/')[1].split('=', 1)[1] for r in E._list(api, ds)}
    out, wrong = [], []
    for path in sorted(items):
        rel = path[len(REMAP) + 1:]
        sym, ds = rel.split('/')[1].split('=', 1)[1], rel.split('/')[0]
        try:
            df = pl.read_parquet(E._dl(api, path, WORK / 'rm' / path))
            meta = json.loads(E._dl(api, path + '.json', WORK / 'rm' / (path + '.json')).read_text(encoding='utf-8'))
            off = _read(api, rel)
        except Exception as e:  # noqa: BLE001
            out.append(dict(rel=rel, status=f'读不了 {type(e).__name__}: {str(e)[:100]}'))
            continue
        offdays = sorted(off['date'].unique().to_list())
        for en in meta.get('entries', []):
            d = int(str(en['day']).replace('-', ''))
            root = en.get('root')
            cur = df.filter(pl.col('date') == d)
            prev = max([x for x in offdays if x < d], default=None)
            nxt = min([x for x in offdays if x > d], default=None)
            cp = _cont(cur, off.filter(pl.col('date') == prev), ds) if prev else dict(n=0)
            cn = _cont(cur, off.filter(pl.col('date') == nxt), ds) if nxt else dict(n=0)
            adjusted = re.fullmatch(re.escape(sym) + r'\d+', root or '') is not None
            other = (root in syms_all) and root != sym and not adjusted

            def okr(c):
                return c.get('ratio') is not None and 0.67 <= c['ratio'] <= 1.5
            sides = [c for c in (cp, cn) if c.get('n', 0) >= 5 and c.get('ratio') is not None]
            cont_ok = bool(sides) and all(okr(c) for c in sides)
            prefix = bool(root) and root != sym and sym.startswith(root)
            if adjusted and (cont_ok or not sides):
                verdict = '对'
            elif prefix:
                verdict = '错：代码只是这只代码的前缀，是另一家公司自己的代码'
            elif other and not cont_ok:
                verdict = '错：取的是另一只在库标的自己的代码，价格也不连续'
            elif other:
                verdict = '存疑：代码是另一只在库标的（同一公司换股份类别也会这样），前后价格连续，先留着'
            elif not sides:
                verdict = '存疑：前后两天都配不上合约，不能核对'
            elif cont_ok:
                verdict = '对（代码不是加数字的调整代码，但前后两天价格连续）'
            else:
                verdict = '错：和这只前后交易日价格不连续'
            rec = dict(rel=rel, day=d, root=root, rows=cur.height, prev=prev, next=nxt, prev_check=cp, next_check=cn,
                       adjusted=adjusted, root_is_other_symbol=other, verdict=verdict)
            out.append(rec)
            if verdict.startswith('错'):
                wrong.append(rec)
    log(f'PHASEO remapped 核对：{len(out)} 条，错 {len(wrong)} 条：' + '；'.join(f"{w['rel'].rsplit('/', 1)[1]} {w['day']} → {w['root']}（{w['verdict']}）" for w in wrong))
    # 拿掉错的：整文件先拷一份到 _quarantine，再把错的日子从 remapped 里去掉（去空了就删），那天放回整天缺口清单
    moved = []
    by = defaultdict(list)
    for w in wrong:
        by[w['rel']].append(w)
    for rel, ws in by.items():
        path = f'{REMAP}/{rel}'
        try:
            loc = WORK / 'rm' / path
            locj = WORK / 'rm' / (path + '.json')
            api.batch_bucket_files(repair.BUCKET, add=[(str(loc), f'{QUAR}/{rel}'), (str(locj), f'{QUAR}/{rel}.json')])
            days = {w['day'] for w in ws}
            df = pl.read_parquet(loc).filter(~pl.col('date').is_in(list(days)))
            meta = json.loads(locj.read_text(encoding='utf-8'))
            meta['entries'] = [e for e in meta.get('entries', []) if int(str(e['day']).replace('-', '')) not in days]
            meta['removed'] = meta.get('removed', []) + [dict(day=w['day'], root=w['root'], why=w['verdict'], at=E._now(),
                                                              copy=f'{QUAR}/{rel}') for w in ws]
            if df.height:
                df.write_parquet(loc, compression='zstd', compression_level=19)
                locj.write_text(json.dumps(meta, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
                api.batch_bucket_files(repair.BUCKET, add=[(str(loc), path), (str(locj), path + '.json')])
            else:
                api.batch_bucket_files(repair.BUCKET, delete=[path, path + '.json'])
            moved.append(dict(rel=rel, days=sorted(days), left_rows=df.height))
        except Exception as e:  # noqa: BLE001
            moved.append(dict(rel=rel, err=f'{type(e).__name__}: {str(e)[:120]}'))
    if moved:
        cur = repair.load_state(api, log)
        have = {(t['rel'], t['days'][0]) for t in cur}
        add = []
        for w in wrong:
            ds_ = f"{w['day'] // 10000}-{w['day'] // 100 % 100:02d}-{w['day'] % 100:02d}"
            if (w['rel'], ds_) not in have:
                add.append({'rel': w['rel'], 'days': [ds_], 'why': f"2026-12-24 放回：remapped 里取的是 {w['root']}，{w['verdict']}"})
        if add:
            repair.save_state(api, cur + add)
    res = dict(checked=len(out), wrong=len(wrong), wrong_list=[{k: w[k] for k in ('rel', 'day', 'root', 'verdict')} for w in wrong],
               suspect=[{k: r[k] for k in ('rel', 'day', 'root', 'verdict')} for r in out if r['verdict'].startswith('存疑')
                        or '代码不是加数字' in r['verdict']], moved=moved, records=out)
    return res


def faults(api, st) -> list[dict]:
    fl = []
    for k, v in st.get('partial_done', {}).items():
        if not str(v.get('status', '')).startswith('重新请求拿到更多'):
            fl.append(dict(kind='部分合约缺失', ds=v['ds'], sym=v['sym'], day=v['day'], reason=v.get('status'),
                           stored_rows=v.get('stored_rows'), live_rows=v.get('live_rows'), neighbour_rows=v.get('neighbour_rows')))
    pr = st.get('probes', {})
    for k, v in pr.items():
        if k.startswith('持仓量 2019-10-10') and v.get('live_same_as_prev') and v['live_same_as_prev'] > 0.95:
            fl.append(dict(kind='持仓量与前一天相同', ds='option_oi', sym=k.split()[-1], day=20191010,
                           reason='重新请求仍与 2019-10-09 相同', evidence=v))
    if any(k.startswith('持仓量 2019-10-10') and v.get('live_same_as_prev') and v['live_same_as_prev'] > 0.95 for k, v in pr.items()):
        fl.append(dict(kind='持仓量与前一天相同', ds='option_oi', sym='全部', day=20191010,
                       reason='抽查的标的重新请求仍与 2019-10-09 相同；数据核查线程统计 706 只都这样，按服务端已知故障登记'))
    if not st.get('trade_fixed'):
        tv = st.get('tradeagg_val', {})
        nd = sum(1 for v in st.get('tradeagg_done', {}).values() if v.get('status') == '已补')
        fl.append(dict(kind='EOD 成交列为 0', ds='option_eod', sym='全部', day=[20161010, 20170626],
                       reason='重新请求成交列仍为 0；核心 79 只订阅后从已存 trade_quote 重算；其余标的'
                              + (f'已按逐笔成交汇总另存 {nd} 个标的·日' if tv.get('win') else '逐笔成交汇总对照不达标或还没做'),
                       evidence={k: v for k, v in pr.items() if k.startswith('EOD 成交列')}))
    for s, v in st.get('pool_val', {}).items():
        if not v.get('source'):
            fl.append(dict(kind='EOD 收盘报价为 0', ds='option_eod', sym=s, reason=v.get('why')))
    for k, v in st.get('pool_done', {}).items():
        if v.get('status') != '已补':
            fl.append(dict(kind='EOD 收盘报价为 0', ds='option_eod', sym=v['sym'], month=v['month'], reason=v.get('status')))
    E._save(api, FAULTS, dict(created=E._now(), entries=fl))
    return fl


def run(api, client, log=print, deadline_s: float = 1500) -> dict:
    t0 = time.time()
    dl = t0 + deadline_s
    WORK.mkdir(parents=True, exist_ok=True)
    st = E._load(api, PROG, {})
    eod = E._list(api, 'option_eod')
    oi = E._list(api, 'option_oi')
    if 'remap' not in st:
        st['remap'] = remap_check(api, log, st)
        E._save(api, PROG, st)
    if 'probes' not in st:
        st['probes'] = probes(api, client, log, eod, oi)
        lv = [v.get('live', {}).get('vol_share') for k, v in st['probes'].items() if k.startswith('EOD 成交列')]
        st['trade_fixed'] = any(x and x > 0.05 for x in lv)
        E._save(api, PROG, st)
    if 'partial' not in st:
        st['partial'] = [list(x) for x in partial_days(api, log, oi, eod)]
        E._save(api, PROG, st)
    refetch_partial(api, client, log, st, dl)
    if st.get('trade_fixed'):
        refetch_trade_days(api, client, log, st, eod, dl)
    if not st.get('trade_fixed'):
        pool_trade_days(api, client, log, st, eod, dl)
    pool_closequote(api, client, log, st, eod, dl)
    from eodq_pool_list import ROWS
    syms = {r[0] for r in ROWS}
    months = {(r[0], r[1] // 100) for r in ROWS}
    left = [m for m in months if f'{m[0]}|{m[1]}' not in st.get('pool_done', {})
            and st.get('pool_val', {}).get(m[0], {}).get('source', 'x')]
    left_partial = [x for x in st['partial'] if f'{x[0]}|{x[1]}|{x[2]}' not in st.get('partial_done', {})]
    fl = faults(api, st)
    pd = st.get('pool_done', {})
    filled = sum(v.get('filled_rows', 0) for v in pd.values() if v.get('status') == '已补')
    hole = sum(v.get('hole_rows', 0) for v in pd.values())
    nval = sum(1 for v in st.get('pool_val', {}).values() if v.get('source'))
    pp = st.get('partial_done', {})
    lines = ['### 第二批缺口（池标的收盘报价、成交列为 0、持仓量不全）2026-12-22o', '',
             f"- remapped 核对：{st['remap']['checked']} 条，错 {st['remap']['wrong']} 条"
             + (('：' + '；'.join(f"{w['rel'].rsplit('/', 1)[1]} {w['day']} → {w['root']}（{w['verdict']}）" for w in st['remap']['wrong_list']))
                if st['remap']['wrong'] else '')
             + (f"；存疑或代码特殊但通过的 {len(st['remap']['suspect'])} 条：" + '；'.join(f"{w['rel'].rsplit('/', 1)[1]} {w['day']} → {w['root']}（{w['verdict']}）" for w in st['remap']['suspect'][:10])
                if st['remap']['suspect'] else '')
             + '；错的整文件先拷到 remapped/_quarantine/，再从 remapped 去掉那天，那天放回整天缺口清单',
             '- 探针：' + '；'.join(f'{k} {json.dumps(v, ensure_ascii=False)}' for k, v in st['probes'].items()),
             f"- EOD 成交列为 0 的两天：服务端{'现在给了，按天另存 refetched/' if st.get('trade_fixed') else '重新请求仍为 0，登记已知故障'}",
             f"- 成交列为 0 的两天、池标的按逐笔成交汇总：对照 {json.dumps(st.get('tradeagg_val', {}).get('check'), ensure_ascii=False)}；"
             f"已补 {sum(1 for v in st.get('tradeagg_done', {}).values() if v.get('status') == '已补')} 个标的·日",
             f"- 持仓量 / EOD 只有一部分合约的天：查了 {len(pp)} / {len(st['partial'])} 个，重新请求拿到更多并另存的 "
             f"{sum(1 for v in pp.values() if str(v.get('status', '')).startswith('重新请求拿到更多'))} 个",
             f"- 池标的收盘报价为 0：{len(syms)} 只、{len(ROWS)} 个标的·日；对照通过的 {nval} / {len(st.get('pool_val', {}))} 只；"
             f"补了 {sum(1 for v in pd.values() if v.get('status') == '已补')} 个标的·月，{filled} / {hole} 行，读回一致",
             f"- 登记已知故障 {len(fl)} 条（_meta/repair/known_faults.json）；官方文件没动"]
    if not st.get('trade_fixed') and st.get('tradeagg_val', {}).get('win'):
        tdone = st.get('tradeagg_done', {})
        nsy = len({r.split('/')[1].split('=', 1)[1] for r in eod})
        left_partial = left_partial + ([0] if len(tdone) < 2 * (nsy - 79) * 0.9 else [])
    unfinished = bool(left or left_partial) and time.time() > dl
    if unfinished:
        lines.append(f'- 还没做完：持仓量 {len(left_partial)} 个、收盘报价 {len(left)} 个标的·月，下一轮接着做')
    return dict(unfinished=unfinished, md='\n'.join(lines), results=dict(probes=st['probes'], faults=len(fl)),
                elapsed=round(time.time() - t0))
