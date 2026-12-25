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
CUTOFF = 20220425          # 数据核查线程：SPX、SPXW、VIX 的官方 EOD 收盘报价从这天起取 17:00（之前 16:15），分两段各自对照
TIMES = ('16:15:00', '16:00:00', '17:00:00', '17:15:00')


def _period(d: int) -> str:
    """对照分组：按季度（各标的取价时点换过不止一次：SPX 等 2022-04-25、XSP 2023 年初、VIXW / RUTW 2026 年初，见 #133），
    2022 年二季度再以 CUTOFF 分前后。每组在离它最近、同组的正常日上对照。"""
    q = f'{d // 10000}Q{(d // 100 % 100 - 1) // 3 + 1}'
    return q + ('b' if q == '2022Q2' and d >= CUTOFF else '')


def pool_closequote(api, client, log, st, eod, deadline) -> None:
    """按（标的, 时段）分组：时段以 CUTOFF 为界。每组先在同时段里自己 EOD 正常的日子上对照四个时点，选一致率最高且达标的，
    再按月补；每行带 quote_time（取报价的时点）和 source。"""
    import polars as pl
    from eodq_pool_list import ROWS
    by = defaultdict(list)
    for sym, d, n, z, vol, sparse in ROWS:
        by[(sym, _period(d))].append(d)
    val = st.setdefault('pool_val', {})
    done = st.setdefault('pool_done', {})
    order = sorted(by, key=lambda k: -len(by[k]))
    for sym, per in order:
        if time.time() > deadline:
            return
        vk = f'{sym}|{per}'
        days = sorted(by[(sym, per)])
        if vk not in val:
            rec = dict(period=per)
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
                same = [t for t in pool if _period(t[0]) == per]
                mid = days[len(days) // 2]
                dist = lambda t: abs((date(t[0] // 10000, t[0] // 100 % 100, t[0] % 100) - date(mid // 10000, mid // 100 % 100, mid % 100)).days)  # noqa: E731
                pool = sorted(same, key=dist) or [t for t in sorted(pool, key=dist) if dist(t) <= 45
                                                  and not ((t[0] >= CUTOFF) != (mid >= CUTOFF))]
                vd = pool[:3]
                rec['check_days'] = [v[0] for v in vd]
                if not vd:
                    rec['source'] = None
                    rec['why'] = '同一季度和前后 45 天里这只的 EOD 都没有收盘报价正常的日子，无从对照，不补'
                else:
                    ev = pl.concat([_read(api, rel).filter(pl.col('date') == d) for d, rel in vd])
                    cand = {}

                    def one_t(hm):
                        try:
                            src = pl.concat([E._at_time(client, sym, d, hm, _dte(sym, rel)) for d, rel in vd])
                            return hm, E._match(ev, src)
                        except Exception as e:  # noqa: BLE001
                            return hm, dict(err=f'{type(e).__name__}: {str(e)[:120]}')
                    with ThreadPoolExecutor(4) as ex:
                        cand = dict(ex.map(one_t, TIMES))
                    rec['check'] = cand
                    best = max((k for k in cand if 'match' in cand[k]), key=lambda k: cand[k]['match'], default=None)
                    if best and cand[best]['match'] >= E.MIN_MATCH and cand[best].get('cover', 0) >= 0.8:
                        rec['source'] = f'at_{best[:2]}{best[3:5]}'
                        rec['time'] = best
                    else:
                        rec['source'] = None
                        rec['why'] = f'对照一致率不够（{json.dumps(cand, ensure_ascii=False)[:200]}），不补'
            except Exception as e:  # noqa: BLE001
                rec = dict(period=per, source=None, why=f'对照出错 {type(e).__name__}: {str(e)[:150]}')
            val[vk] = rec
            log('PHASEO 对照 ' + json.dumps({vk: rec}, ensure_ascii=False, default=str))
            E._save(api, PROG, st)
        rec = val[vk]
        if not rec.get('source'):
            continue
        months = defaultdict(list)
        for d in days:
            months[d // 100].append(d)
        for ym, ds_ in sorted(months.items()):
            k = f'{sym}|{ym}|{per}'
            if k in done:
                continue
            if time.time() > deadline:
                return
            out = dict(sym=sym, month=ym, period=per, days=len(ds_), source=rec['source'], quote_time=rec['time'])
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
                    f = hole.join(src, on=E.KEYS, how='inner').with_columns(
                        pl.lit(rec['source']).alias('source'), pl.lit(rec['time']).alias('quote_time'), pl.lit(sym).alias('symbol'))
                    out.update(hole_rows=hole.height, filled_rows=f.height)
                    if f.height:
                        y = ym // 100
                        rrel = f'option_eod/underlying={sym}/year={y}/{sym}_eod_closequote_{ym}.parquet'
                        if api.get_bucket_paths_info(repair.BUCKET, [f'{E.PREFIX}/{rrel}']):
                            old = pl.read_parquet(E._dl(api, f'{E.PREFIX}/{rrel}', WORK / 'old' / rrel))
                            old = old.join(f.select(E.KEYS), on=E.KEYS, how='anti')
                            if 'quote_time' not in old.columns:      # 12-24 以前写的（SPX、SPXW、VIX 2020–21）：source 里带时点
                                old = old.with_columns(pl.concat_str([pl.col('source').str.slice(3, 2), pl.lit(':'),
                                                                      pl.col('source').str.slice(5, 2), pl.lit(':00')]).alias('quote_time'))
                            f = pl.concat([old.select(f.columns).cast(f.schema), f])
                        p = WORK / 'out' / rrel
                        p.parent.mkdir(parents=True, exist_ok=True)
                        f.write_parquet(p, compression='zstd', compression_level=19)
                        pj = p.parent / (p.name + '.json')
                        pj.write_text(json.dumps(dict(
                            note='ThetaData 官方 EOD 文件里这些合约·日的收盘 bid / ask 两侧同为 0；本文件只补报价列，来源见 source，'
                                 '取报价的时点见 quote_time。官方文件未改动。',
                            official_file=f'{R.REMOTE}/{rel}', source=rec['source'], quote_time=rec['time'], period=per,
                            rule=f'ThetaData at-time 报价（{rec["time"]} 以前最后一笔 NBBO）；时点按同一时段正常日和官方 EOD 对照选出',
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


def pool_trade_days(api, client, log, st, eod, deadline, include_core=False) -> None:
    """服务端 EOD 这两天成交列仍为 0 时：核心 79 只以外的标的逐只请求当天全部逐笔成交，按合约汇总 OHLC、成交量、笔数。
    先在前一交易日上拿同样的汇总和官方 EOD 逐值对照（两种时间窗选一致率高的），一致率达标才写。
    另存 rebuilt/option_eod/underlying=<SYM>/year=<YYYY>/<SYM>_eod_tradeagg_<YYYYMMDD>.parquet（只含有成交的合约）。"""
    import polars as pl
    import manifest as M
    core = set(M.ALL79)
    val = st.setdefault('tradeagg_val', {})
    done = st.setdefault('tradeagg_done', {})
    allsyms = {r.split('/')[1].split('=', 1)[1] for r in eod}
    syms = sorted(allsyms - core)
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
    # 2026-12-25 起核心 79 只也在订阅期内直接请求（原定订阅结束后用已存逐笔成交重算；同一来源，现在请求更快）
    js = sorted(allsyms) if include_core else syms
    jobs = [(s, d) for d in TRADE_DAYS for s in js if f'{s}|{d}' not in done]

    def one(job):
        s, d = job
        rec = dict(sym=s, day=d)
        # 2026-12-25：最大 dte 的文件这天没有行时，换同一年 dte 小一些的 EOD 文件（核心标的 2016 年 dte3650 文件常缺这天）
        cands = []
        for r_ in eod:
            if f'underlying={s}/' not in r_ or f'year={d // 10000}/' not in r_:
                continue
            p_ = T._parse_name(s, r_.rsplit('/', 1)[1][:-len('.parquet')])
            if p_ and p_[0] == 'option-eod' and not p_[1].get('strike_range') and p_[1].get('right', 'both') == 'both':
                cands.append((int(p_[1].get('max_dte') or 0), r_))
        if not cands:
            rec['status'] = '没有文件'
            return rec
        try:
            rel, off = None, None
            for _, r_ in sorted(cands, reverse=True):
                o_ = _read(api, r_, ['date', 'volume']).filter(pl.col('date') == d)
                if o_.height:
                    rel, off = r_, o_
                    break
            if rel is None:
                rec['status'] = '这天没有 EOD 行'
                return rec
            rec['eod_file'] = rel.rsplit('/', 1)[1]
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


K3 = ['expiration', 'strike', 'right']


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
        j = cur.select(*K3, 'open_interest').join(nb.select(*K3, pl.col('open_interest').alias('o2')), on=K3)
        j = j.filter((pl.col('open_interest') > 0) & (pl.col('o2') > 0))
        if not j.height:
            return dict(n=0)
        return dict(n=j.height, ratio=round(float((j['open_interest'] / j['o2']).median()), 4), what='持仓量')

    if ds == 'option_trade_quote' and 'price' in cur.columns:      # 逐笔成交：每个合约当天成交价中位数
        j = (cur.group_by(K3).agg(pl.col('price').median().alias('m'))
             .join(nb.group_by(K3).agg(pl.col('price').median().alias('m2')), on=K3).filter((pl.col('m') > 0) & (pl.col('m2') > 0)))
        return dict(n=j.height, ratio=round(float((j['m'] / j['m2']).median()), 4) if j.height else None, what='成交价')

    def mid(x):
        x = x.sort('ms_of_day') if 'ms_of_day' in x.columns else x
        return (x.with_columns(pl.when((pl.col('bid') > 0) & (pl.col('ask') > 0)).then((pl.col('bid') + pl.col('ask')) / 2)
                              .otherwise(pl.col('close') if 'close' in x.columns else pl.lit(0.0)).alias('m')).filter(pl.col('m') > 0)
                .group_by(K3).agg(pl.col('m').last()))
    j = mid(cur).join(mid(nb).rename({'m': 'm2'}), on=K3)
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
            any_ok = any(okr(c) for c in sides)
            prefix = bool(root) and root != sym and sym.startswith(root)
            # 调整代码（标的+数字）：调整那天的合约就是前一天的旧合约换了名字，后一天官方代码下已是新合约（行权价、每张股数都变了），
            # Greeks EOD 的标的价则是调整后的价格，只和后一天接得上；所以前后有一边接得上就算对（2026-12-24 两边都要求，误判 211 条）
            if adjusted and (any_ok or not sides):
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
    qhave = {it.path for it in api.list_bucket_tree(repair.BUCKET, prefix=QUAR + '/', recursive=True)} if by else set()
    for rel, ws in by.items():
        path = f'{REMAP}/{rel}'
        try:
            loc = WORK / 'rm' / path
            locj = WORK / 'rm' / (path + '.json')
            qrel = rel if f'{QUAR}/{rel}' not in qhave else f"{rel[:-len('.parquet')]}.{E._now()[:19].replace(':', '')}.parquet"
            api.batch_bucket_files(repair.BUCKET, add=[(str(loc), f'{QUAR}/{qrel}'), (str(locj), f'{QUAR}/{qrel}.json')])
            days = {w['day'] for w in ws}
            df = pl.read_parquet(loc).filter(~pl.col('date').is_in(list(days)))
            meta = json.loads(locj.read_text(encoding='utf-8'))
            meta['entries'] = [e for e in meta.get('entries', []) if int(str(e['day']).replace('-', '')) not in days]
            meta['removed'] = meta.get('removed', []) + [dict(day=w['day'], root=w['root'], why=w['verdict'], at=E._now(),
                                                              copy=f'{QUAR}/{qrel}') for w in ws]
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
               suspect=[{k: r.get(k) for k in ('rel', 'day', 'root', 'verdict')} for r in out
                        if str(r.get('verdict', '')).startswith('存疑') or '代码不是加数字' in str(r.get('verdict', ''))],
               unreadable=[r for r in out if 'verdict' not in r], moved=moved, records=out)
    return res


# ------------------------------------------------------------------ 放回 2026-12-24 误拿掉的调整代码数据
RESTORE_ID = '2026-12-24r'
BAD_WHY = '错：和这只前后交易日价格不连续'


def remap_restore(api, log, st) -> dict:
    """12-24 那次 remapped 核对要求前后两天都接得上，把调整代码（标的+数字）的 211 条判成错拿掉了（整文件副本在 _quarantine/，
    那天放回了整天缺口清单）。这里按改过的规则（前后有一边接得上，或两边都配不上合约）逐条重判：对的把那天的行从副本接回
    remapped/<rel>、meta 的 entries 加回、removed 去掉这条，并把整天缺口清单里那条「2026-12-24 放回」拿掉；仍然两边都接不上的留在副本里不动。"""
    import re
    import polars as pl
    if st.get('restore', {}).get('id') == RESTORE_ID:
        return st['restore']
    items = [it.path for it in api.list_bucket_tree(repair.BUCKET, prefix=QUAR + '/', recursive=True)
             if getattr(it, 'type', 'file') == 'file' and it.path.endswith('.parquet')]
    back, keep, errs = [], [], []
    undo = set()
    # 拿掉了哪些、代码是什么：以整天缺口清单里「2026-12-24 放回」那些条目为准（整文件去空被删的，meta 里没留记录）
    pref = '2026-12-24 放回：remapped 里取的是 '
    cand = defaultdict(list)
    for t in repair.load_state(api, log):
        why = str(t.get('why', ''))
        if why.startswith(pref) and why.endswith('，' + BAD_WHY):
            cand[t['rel']].append((int(t['days'][0].replace('-', '')), why[len(pref):-len('，' + BAD_WHY)]))
    for qpath in sorted(items):
        rel = qpath[len(QUAR) + 1:]
        sym, ds = rel.split('/')[1].split('=', 1)[1], rel.split('/')[0]
        path = f'{REMAP}/{rel}'
        if not T._parse_name(sym, rel.rsplit('/', 1)[1][:-len('.parquet')]):
            continue
        try:
            qdf = pl.read_parquet(E._dl(api, qpath, WORK / 'rq' / qpath))
            qmeta = json.loads(E._dl(api, qpath + '.json', WORK / 'rq' / (qpath + '.json')).read_text(encoding='utf-8'))
            try:
                cdf = pl.read_parquet(E._dl(api, path, WORK / 'rc' / path))
                cmeta = json.loads(E._dl(api, path + '.json', WORK / 'rc' / (path + '.json')).read_text(encoding='utf-8'))
            except Exception:  # noqa: BLE001  去空了被删掉的
                cdf, cmeta = None, {k: v for k, v in qmeta.items() if k != 'entries'} | {'entries': [], 'removed': qmeta.get('removed', [])}
            removed = [dict(day=d, root=rt) for d, rt in cand.get(rel, [])]
            if not removed:
                continue
            off = _read(api, rel)
            offdays = sorted(off['date'].unique().to_list())
            ok_days = []
            for r in removed:
                d, root = int(r['day']), r.get('root') or ''
                if re.fullmatch(re.escape(sym) + r'\d+', root) is None:
                    keep.append(dict(rel=rel, day=d, root=root, why='不是 标的+数字 的调整代码'))
                    continue
                cur = qdf.filter(pl.col('date') == d)
                prev = max([x for x in offdays if x < d], default=None)
                nxt = min([x for x in offdays if x > d], default=None)
                cp = _cont(cur, off.filter(pl.col('date') == prev), ds) if prev else dict(n=0)
                cn = _cont(cur, off.filter(pl.col('date') == nxt), ds) if nxt else dict(n=0)
                sides = [c for c in (cp, cn) if c.get('n', 0) >= 5 and c.get('ratio') is not None]
                if (not sides) or any(0.67 <= c['ratio'] <= 1.5 for c in sides):
                    ok_days.append(d)
                    back.append(dict(rel=rel, day=d, root=root, rows=cur.height, prev_check=cp, next_check=cn))
                else:
                    keep.append(dict(rel=rel, day=d, root=root, prev_check=cp, next_check=cn, why='前后两天都接不上'))
            if not ok_days:
                continue
            add_rows = qdf.filter(pl.col('date').is_in(ok_days))
            df = add_rows if cdf is None else pl.concat([cdf.filter(~pl.col('date').is_in(ok_days)), add_rows], how='diagonal_relaxed')
            df = df.sort([c for c in ('date', 'expiration', 'right', 'strike', 'ms_of_day') if c in df.columns])
            ents = [e for e in cmeta.get('entries', []) if int(str(e['day']).replace('-', '')) not in ok_days]
            ents += [e for e in qmeta.get('entries', []) if int(str(e['day']).replace('-', '')) in ok_days]
            cmeta['entries'] = ents
            cmeta['removed'] = [r for r in cmeta.get('removed', []) if int(r.get('day', 0)) not in ok_days]
            cmeta.setdefault('restored', []).extend(dict(day=d, at=E._now(), why='2026-12-24 核对规则误判（要求前后两天都接得上），改规则后重判为对，放回')
                                                    for d in ok_days)
            loc, locj = WORK / 'ro' / path, WORK / 'ro' / (path + '.json')
            loc.parent.mkdir(parents=True, exist_ok=True)
            df.write_parquet(loc, compression='zstd', compression_level=19)
            locj.write_text(json.dumps(cmeta, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
            api.batch_bucket_files(repair.BUCKET, add=[(str(loc), path), (str(locj), path + '.json')])
            n = pl.read_parquet(E._dl(api, path, WORK / 'rk' / path)).height
            if n != df.height:
                errs.append(dict(rel=rel, err=f'读回 {n} ≠ {df.height}'))
                continue
            for d in ok_days:
                undo.add((rel, f'{d // 10000}-{d // 100 % 100:02d}-{d % 100:02d}'))
        except Exception as e:  # noqa: BLE001
            errs.append(dict(rel=rel, err=f'{type(e).__name__}: {str(e)[:150]}'))
    dropped = 0
    if undo:
        cur = repair.load_state(api, log)
        left = [t for t in cur if not ((t['rel'], t['days'][0]) in undo and str(t.get('why', '')).startswith('2026-12-24 放回'))]
        dropped = len(cur) - len(left)
        repair.save_state(api, left)
    res = dict(id=RESTORE_ID, restored=len(back), kept_out=len(keep), errors=errs, dropped_from_remaining=dropped,
               back=back, keep=keep, at=E._now())
    log(f'PHASEO 放回误拿掉的 remapped：放回 {len(back)} 条，仍拿掉 {len(keep)} 条，出错 {len(errs)}，整天缺口清单去掉 {dropped} 条'
        + ''.join(f"\n  仍拿掉 {k['rel'].rsplit('/', 1)[1]} {k['day']} → {k['root']}：{k['why']}" for k in keep)
        + ''.join(f"\n  出错 {x['rel']}：{x['err']}" for x in errs))
    return res


# ------------------------------------------------------------------ repair-*.json 里记「仍缺」却没进整天缺口清单的（如 2024-06-21 1 分钟）
def still_check(api, client, log, st, deadline) -> dict:
    import polars as pl
    from datetime import date as _date, timedelta as _td
    import rebuild_tick as RB
    res = st.setdefault('still', {})
    if 'added' not in res:
        reps = [it.path for it in api.list_bucket_tree(repair.BUCKET, prefix='_meta/repair', recursive=True)
                if getattr(it, 'type', 'file') == 'file' and it.path.rsplit('/', 1)[1].startswith('repair-') and it.path.endswith('.json')]
        still = defaultdict(set)
        for rp in reps:
            try:
                for r in json.loads(E._dl(api, rp, WORK / 'rep' / rp).read_text(encoding='utf-8')):
                    for d in r.get('still') or []:
                        still[r['rel']].add(str(d)[:10])
            except Exception as e:  # noqa: BLE001
                log(f'PHASEO 读 {rp} 出错 {type(e).__name__}')
        cur = repair.load_state(api, log)
        have = {(t['rel'], d) for t in cur for d in t['days']}
        info = {x.path[len(R.REMOTE) + 1:]: x.size for x in api.get_bucket_paths_info(repair.BUCKET, [f'{R.REMOTE}/{r}' for r in still])}
        add, present, gone = [], 0, []
        for rel, ds_ in sorted(still.items()):
            miss = [d for d in sorted(ds_) if (rel, d) not in have]
            if not miss:
                continue
            if rel not in info:
                gone.append(rel)
                continue
            try:
                have_days = {str(x) for x in repair.remote_days(rel, info[rel])}
            except Exception:  # noqa: BLE001
                have_days = set()
            for d in miss:
                if d in have_days:
                    present += 1
                    continue
                add.append({'rel': rel, 'days': [d], 'why': '2026-12-24 补登记：repair-*.json 记仍缺，没进整天缺口清单'})
        if add:
            repair.save_state(api, cur + add)
        res.update(reports=len(reps), still=sum(len(v) for v in still.values()), added=add, present=present, file_gone=gone[:20])
        log(f"PHASEO repair 记录里仍缺：{res['still']} 个文件·日，补进清单 {len(add)}，后来已补上 {present}")
        E._save(api, PROG, st)
    # 1 分钟报价整天缺的：先整天问一次官方，拿不到就用逐笔还原（先在前一交易日 3 个合约上对照），再不行存同月 dte10 文件的那天（标明只有短期部分）
    files1m = E._list(api, 'option_quote_1m')
    eodf = E._list(api, 'option_eod')
    done = res.setdefault('done', {})
    for t in res['added']:
        rel = t['rel']
        if not rel.startswith('option_quote_1m/'):
            continue
        d = t['days'][0]
        k = f'{rel}|{d}'
        if k in done:
            continue
        if time.time() > deadline:
            return res
        sym = rel.split('/')[1].split('=', 1)[1]
        ep, params, _ = T._parse_name(sym, rel.rsplit('/', 1)[1][:-len('.parquet')])
        dd = _date.fromisoformat(d)
        di = int(d.replace('-', ''))
        st_, en_ = T._hms(params['start']), T._hms(params['end'])
        dte = int(params.get('max_dte') or 45)
        rec = dict(rel=rel, day=d)
        try:
            lv = client.option_history_quote(symbol=sym, expiration='*', date=dd, interval='1m', start_time=st_, end_time=en_,
                                             max_dte=dte)
            rec['official_rows'] = lv.height
        except Exception as e:  # noqa: BLE001
            rec['official_err'] = f'{T._kind(e)} {type(e).__name__}: {str(e)[:150]}'
            lv = None
        if lv is not None and lv.height:
            rec['status'] = '官方现在给了整天，留给补漏按原文件补'
            done[k] = rec
            E._save(api, PROG, st)
            continue
        # 逐笔还原
        try:
            erel = _best_file(eodf, 'option_eod', sym, dd.year, 'option-eod')
            ev = _read(api, erel).filter(pl.col('date') == di)
            ct = ev.filter((pl.col('expiration') >= di)).with_columns(
                (pl.col('expiration').cast(pl.String).str.to_date('%Y%m%d') - pl.lit(dd)).dt.total_days().alias('dte')
            ).filter(pl.col('dte') <= dte).select('expiration', 'strike', 'right').unique()
            rec['contracts'] = ct.height
            off_all = _read(api, rel)
            prev = max([x for x in off_all['date'].unique().to_list() if x < di], default=None)
            rb = RB.Rebuilder(client, log)
            ms = RB.grid(params)
            chk = []
            if prev:
                po = off_all.filter(pl.col('date') == prev)
                samp = po.select('expiration', 'strike', 'right').unique().sort('strike').head(400)
                samp = samp.sample(n=min(3, samp.height), seed=1) if samp.height else samp
                pd_ = _date(prev // 10000, prev // 100 % 100, prev % 100)
                for e, kk, rt in samp.iter_rows():
                    ed = _date(e // 10000, e // 100 % 100, e % 100)
                    o = po.filter((pl.col('expiration') == e) & (pl.col('strike') == kk) & (pl.col('right') == rt))
                    tk, _ = rb.tick(sym, ed, pd_, f'{kk:.3f}', 'call' if rt == 'C' else 'put', params)
                    r_, _ = RB.asof(tk, ms, o.head(0))
                    chk.append(RB.match(o, r_))
            rec['check'] = chk
            if not chk or min(chk) < RB.MIN_MATCH:
                raise RuntimeError(f'前一交易日对照不够：{chk}')
            template = off_all.head(0)

            def one(row):
                e, kk, rt = row
                ed = _date(e // 10000, e // 100 % 100, e % 100)
                try:
                    tk, _ = rb.tick(sym, ed, dd, f'{kk:.3f}', 'call' if rt == 'C' else 'put', params)
                    r_, _ = RB.asof(tk, ms, template)
                    return r_
                except Exception:  # noqa: BLE001
                    return None
            with ThreadPoolExecutor(4) as ex:
                parts = [x for x in ex.map(one, ct.iter_rows()) if x is not None and x.height]
            rec['rebuilt_contracts'] = len(parts)
            if not parts:
                raise RuntimeError('逐笔也一个合约都没拿到')
            df = pl.concat(parts).sort('ms_of_day', 'expiration', 'right', 'strike')
            rrel = rel[:-len('.parquet')] + f'.fullday_{di}.parquet'
            p = WORK / 'out' / rrel
            p.parent.mkdir(parents=True, exist_ok=True)
            df.write_parquet(p, compression='zstd', compression_level=19)
            pj = p.parent / (p.name + '.json')
            pj.write_text(json.dumps(dict(note='官方 1 分钟这一整天没有数据（全链请求无数据）；本文件由当天各合约逐笔报价还原，不是官方汇总值。官方文件未改动。',
                                          rule='每个时刻点取 ms_of_day ≤ 该时刻的最后一笔；当天还没有报价的时刻照官方出 0 行',
                                          official_file=f'{R.REMOTE}/{rel}', day=d, contracts=ct.height, rebuilt=len(parts),
                                          check=chk, created=E._now()), ensure_ascii=False, indent=1), encoding='utf-8')
            api.batch_bucket_files(repair.BUCKET, add=[(str(p), f'{E.PREFIX}/{rrel}'), (str(pj), f'{E.PREFIX}/{rrel}.json')])
            n = pl.read_parquet(E._dl(api, f'{E.PREFIX}/{rrel}', WORK / 'chk' / rrel)).height
            (WORK / 'chk' / rrel).unlink(missing_ok=True)
            p.unlink(missing_ok=True)
            rec.update(file=f'{E.PREFIX}/{rrel}', rows=df.height, status='逐笔整天还原' if n == df.height else '读回不一致')
        except Exception as e:  # noqa: BLE001
            rec['tick_err'] = f'{type(e).__name__}: {str(e)[:200]}'
            # 退一步：同月 dte 更小的旧规格文件里这一天（只有短期合约）
            try:
                y, m = dd.year, dd.month
                c = [r for r in files1m if f'underlying={sym}/' in r and f'year={y}/month={m:02d}/' in r and r != rel]
                c = [r for r in c if T._parse_name(sym, r.rsplit('/', 1)[1][:-len('.parquet')])]
                part = None
                for r in sorted(c, key=lambda r: -int(T._parse_name(sym, r.rsplit('/', 1)[1][:-len('.parquet')])[1].get('max_dte') or 0)):
                    x = _read(api, r).filter(pl.col('date') == di)
                    if x.height:
                        part = (r, x)
                        break
                if part is None:
                    rec['status'] = '官方、逐笔、旧规格文件都没有这一天，登记已知故障'
                else:
                    r, x = part
                    pdte = T._parse_name(sym, r.rsplit('/', 1)[1][:-len('.parquet')])[1].get('max_dte')
                    rrel = rel[:-len('.parquet')] + f'.partial_dte{pdte}_{di}.parquet'
                    p = WORK / 'out' / rrel
                    p.parent.mkdir(parents=True, exist_ok=True)
                    x.write_parquet(p, compression='zstd', compression_level=19)
                    pj = p.parent / (p.name + '.json')
                    pj.write_text(json.dumps(dict(note=f'只有一部分：官方 dte{dte} 文件缺这一整天；这里是同月 dte{pdte} 旧规格官方文件里这一天的行，'
                                                       f'只含距到期 {pdte} 天以内的合约。官方文件未改动。',
                                                  partial=True, source_file=f'{R.REMOTE}/{r}', official_file=f'{R.REMOTE}/{rel}',
                                                  day=d, rows=x.height, created=E._now()), ensure_ascii=False, indent=1), encoding='utf-8')
                    api.batch_bucket_files(repair.BUCKET, add=[(str(p), f'{E.PREFIX}/{rrel}'), (str(pj), f'{E.PREFIX}/{rrel}.json')])
                    n = pl.read_parquet(E._dl(api, f'{E.PREFIX}/{rrel}', WORK / 'chk' / rrel)).height
                    (WORK / 'chk' / rrel).unlink(missing_ok=True)
                    p.unlink(missing_ok=True)
                    rec.update(file=f'{E.PREFIX}/{rrel}', rows=x.height,
                               status=f'只存了 dte{pdte} 部分（标明 partial）' if n == x.height else '读回不一致')
            except Exception as e2:  # noqa: BLE001
                rec['status'] = f'出错 {type(e2).__name__}: {str(e2)[:150]}'
        log('PHASEO 整天 1 分钟 ' + json.dumps(rec, ensure_ascii=False, default=str))
        done[k] = rec
        E._save(api, PROG, st)
    return res


# ------------------------------------------------------------------ 2019-08-30 漏登记的整天缺；Greeks EOD 标的价取错的天
AUG30 = 20190830
AUG_EOD = 'SVXY T TGT TLRY TSN TWTR UAL UBER VXX WFC WYNN X XOP XSP ZM'.split()
AUG_OI = ('SQ SRPT STX STZ SVXY SWKS SWN SYK T TAL TBT TCO TDC TDOC TEAM TECL TEVA TGT TJX TLRD TLRY TMF TMO TMUS TNA TNDM TOL '
          'TPR TREE TROW TSN TTD TTWO TWLO TWTR TZA UA UAA UAL UBER UCO UEC ULTA UNG UNP UPRO UPS URI USAC USB UTX V VEEV VGK VIPS '
          'VIXW VKTX VLO VMW VNQ VOD VOO VRTX VST VTNR VVV VXX VZ W WB WDAY WDC WEN WFC WHR WLL WMB WORK WPG WWE WYNN X XAU '
          'XEL XLI XLK XLP XLU XLV XLY XME XOP XRT XSP YUM YY Z ZEN ZM ZS').split()
BAD_UNDER = ([('AAPL', 20190911), ('INTC', 20190912), ('NIO', 20200123), ('CRUS', 20180111), ('CRUS', 20180619),
              ('CRUS', 20180807), ('CRUS', 20181022)] +
             [('DJX', d) for d in (20180109, 20180110, 20180111, 20180112, 20180116, 20180117, 20180118, 20180119, 20180122,
                                   20180123, 20180124, 20180125, 20180126)])


def aug30_and_greeks(api, client, log, st, deadline) -> bool:
    import polars as pl
    res = st.setdefault('aug30', {})
    eod, oi, ge = E._list(api, 'option_eod'), E._list(api, 'option_oi'), E._list(api, 'option_greeks_eod')
    cur = repair.load_state(api, log)
    have = {(t['rel'], d) for t in cur for d in t['days']}
    hist = {}
    for tag in ('g', 'i', 'j', 'k'):     # 各阶段改清单前的备份：看这些条目以前在不在清单里、什么时候被拿掉
        bk = E._load(api, f'_meta/repair/remaining_before_2026-12-22{tag}.json', None)
        if bk is not None:
            hist[tag] = {(t['rel'], d) for t in bk for d in t['days']}
    add = []
    jobs = ([('option_eod', s) for s in AUG_EOD] + [('option_greeks_eod', s) for s in AUG_EOD] + [('option_oi', s) for s in AUG_OI])
    for ds, sym in jobs:
        k = f'{ds}|{sym}'
        if k in res:
            continue
        if time.time() > deadline:
            break
        rec = dict(ds=ds, sym=sym)
        try:
            if ds == 'option_greeks_eod':
                rels = [r for r in ge if f'underlying={sym}/' in r and 'year=2019/month=08/' in r]
            else:
                files = eod if ds == 'option_eod' else oi
                rels = [r for r in files if f'underlying={sym}/' in r and 'year=2019/' in r
                        and ('_201908' in r or '201901-201912' in r or '-201908' in r)]   # 只看含 8 月的文件（原来 12 个月文件逐个读，太慢）
            rec['files'] = [r.rsplit('/', 1)[1] for r in rels]
            if not rels:
                rec['status'] = '没有 2019 年的文件'
            else:
                per = {}
                for rel in rels:
                    dd = sorted(_read(api, rel, ['date'])['date'].unique().to_list())
                    near = [x for x in dd if 20190820 <= x <= 20190910]
                    per[rel] = dict(has=AUG30 in dd, near=near)
                rec['per_file'] = {r.rsplit('/', 1)[1]: v for r, v in per.items()}
                miss = [r for r, v in per.items() if not v['has']]
                rec['in_list'] = [r.rsplit('/', 1)[1] for r in miss if (r, '2019-08-30') in have]
                rec['in_backups'] = {tag: [r.rsplit('/', 1)[1] for r in miss if (r, '2019-08-30') in h] for tag, h in hist.items()}
                # 逐日扫为什么漏：缺日是否连成超过 10 个交易日的一段（当成上市前后），或文件只有一边
                rec['why_missed'] = {r.rsplit('/', 1)[1]: ('前后都有日子' if any(x < AUG30 for x in per[r]['near']) and any(x > AUG30 for x in per[r]['near'])
                                                            else '8-30 前后有一边整段没有（逐日扫当成文件起止或长段缺失跳过）') for r in miss}
                if not miss:
                    rec['status'] = '文件里其实有 2019-08-30'
                else:
                    sel = max(miss)
                    dte = _dte(sym, sel) if ds != 'option_greeks_eod' else 3650
                    try:
                        if ds == 'option_eod':
                            lv = _live_eod(client, sym, AUG30, dte)
                        elif ds == 'option_oi':
                            lv = _live_oi(client, sym, AUG30, dte)
                        else:
                            lv = client.option_history_greeks_eod(symbol=sym, expiration='*', start_date='20190830',
                                                                  end_date='20190830', max_dte=dte)
                        rec['live_rows'] = lv.height
                    except Exception as e:  # noqa: BLE001
                        rec['live_rows'] = 0
                        rec['live_err'] = f'{T._kind(e)} {type(e).__name__}: {str(e)[:150]}'
                    if rec['live_rows']:
                        kind = {'option_eod': 'eod', 'option_oi': 'oi', 'option_greeks_eod': 'greekseod'}[ds]
                        rec['file_ref'] = _save_ref(api, lv, ds, sym, AUG30, kind,
                                                    dict(request=f'{ds} {sym} 2019-08-30 expiration=*', official_file=sel,
                                                         stored_rows=0, live_rows=lv.height), log)
                        rec['status'] = '重新请求拿到了，已另存 refetched/'
                    else:
                        rec['status'] = '重新请求仍没有，登记进整天缺口清单'
                    for r in miss:
                        if (r, '2019-08-30') not in have:
                            add.append({'rel': r, 'days': ['2019-08-30'],
                                        'why': f"2026-12-24 补登记：数据核查线程报 2019-08-30 缺，逐日扫漏了；{rec['status']}"})
                            have.add((r, '2019-08-30'))
        except Exception as e:  # noqa: BLE001
            rec['status'] = f'出错 {type(e).__name__}: {str(e)[:150]}'
        res[k] = rec
        log('PHASEO 2019-08-30 ' + json.dumps(rec, ensure_ascii=False, default=str))
    if add:
        cur2 = repair.load_state(api, log)
        h2 = {(t['rel'], d) for t in cur2 for d in t['days']}
        repair.save_state(api, cur2 + [a for a in add if (a['rel'], a['days'][0]) not in h2])
    E._save(api, PROG, st)
    # Greeks EOD 标的价：每天重新请求一次，和已存的比
    gu = st.setdefault('greeks_under', {})
    for sym, d in BAD_UNDER:
        k = f'{sym}|{d}'
        if k in gu or time.time() > deadline:
            continue
        rec = dict(sym=sym, day=d)
        try:
            y, m = d // 10000, d // 100 % 100
            rels = [r for r in ge if f'underlying={sym}/' in r and f'year={y}/month={m:02d}/' in r]
            s0 = _read(api, rels[0]).filter(pl.col('date') == d) if rels else None
            rec['stored_under'] = float(s0['underlying_price'].median()) if s0 is not None and s0.height else None
            lv = client.option_history_greeks_eod(symbol=sym, expiration='*', start_date=str(d), end_date=str(d),
                                                  max_dte=_dte(sym, rels[0]) if rels else 3650)
            rec['live_under'] = float(lv['underlying_price'].median()) if lv.height else None
            if rec['stored_under'] and rec['live_under'] and abs(rec['live_under'] / rec['stored_under'] - 1) > 0.01:
                rec['file_ref'] = _save_ref(api, lv, 'option_greeks_eod', sym, d, 'greekseod',
                                            dict(request=f'option_greeks_eod {sym} {d}', official_file=rels[0],
                                                 stored_under=rec['stored_under'], live_under=rec['live_under']), log)
                rec['status'] = '重新请求标的价不一样，已另存 refetched/'
            else:
                rec['status'] = '重新请求标的价一样，登记已知故障'
        except Exception as e:  # noqa: BLE001
            rec['status'] = f'出错 {type(e).__name__}: {str(e)[:150]}'
        gu[k] = rec
        log('PHASEO Greeks 标的价 ' + json.dumps(rec, ensure_ascii=False, default=str))
    E._save(api, PROG, st)
    return len(res) >= len(jobs) and len(gu) >= len(BAD_UNDER)


def aug30_md(st) -> list[str]:
    res, gu = st.get('aug30', {}), st.get('greeks_under', {})
    from collections import Counter
    c = Counter(str(v.get('status', ''))[:30] for v in res.values())
    g = Counter(str(v.get('status', ''))[:30] for v in gu.values())
    return [f"- 2019-08-30（EOD {len(AUG_EOD)} 只、Greeks EOD {len(AUG_EOD)} 只、持仓量 {len(AUG_OI)} 只）：查了 {len(res)} 个："
            + '；'.join(f'{k} {n} 个' for k, n in c.most_common()),
            '  - 另存 refetched/ 的：' + ('、'.join(f"{v['sym']} {v['ds']}" for v in res.values() if v.get('file_ref')) or '无'),
            f"- Greeks EOD 标的价取错的 {len(BAD_UNDER)} 天：查了 {len(gu)} 天：" + '；'.join(f'{k} {n} 天' for k, n in g.most_common()),
            '  - 另存 refetched/ 的：' + ('、'.join(f"{v['sym']} {v['day']}" for v in gu.values() if v.get('file_ref')) or '无')]


# ------------------------------------------------------------------ 1 分钟报价：合约行在、整天 bid / ask 都是 0（EOD 当天有报价）
ZERO_DAYS: list = []   # 2026-12-24 数据核查线程改了清单：TSLA / AAPL / ARKK / VIX 去掉，RUT / RUTW 挪到 phase_p（重新请求排在最前）
CHUNK = 250


def zero_quote_fix(api, client, log, st, deadline) -> None:
    """数据核查线程报的 8 个标的·日（官方 1 分钟 dte45 主文件）。逐个交给 _zero_fix_one。"""
    files1m = E._list(api, 'option_quote_1m')
    res = st.setdefault('zero', {})
    for sym, d in ZERO_DAYS:
        rec = res.setdefault(f'{sym}|{d}', dict(sym=sym, day=d))
        if rec.get('status') and not rec['status'].startswith('逐笔还原中'):
            continue
        if time.time() > deadline:
            return
        try:
            y, m = d // 10000, d // 100 % 100
            c = [r for r in files1m if f'underlying={sym}/' in r and f'year={y}/month={m:02d}/' in r]
            rel = max(c, key=lambda r: int(T._parse_name(sym, r.rsplit('/', 1)[1][:-len('.parquet')])[1].get('max_dte') or 0))
        except Exception as e:  # noqa: BLE001
            rec['status'] = f'找不到文件 {type(e).__name__}: {str(e)[:150]}'
            continue
        if not _zero_fix_one(api, client, log, st, PROG, rec, sym, d, f'{R.REMOTE}/{rel}', deadline):
            return


def _zero_contracts(df, d: int, sym: str):
    """这一天 bid、ask 整天都是 0 的合约（expiration, strike, right）。上午结算的指数当天到期的合约不算（开盘就结算了）。"""
    import polars as pl
    day = df.filter(pl.col('date') == d)
    if sym in AM_ROOTS:
        day = day.filter(pl.col('expiration') != d)
    g = day.group_by('expiration', 'strike', 'right').agg(pl.col('ask').max().alias('a'), pl.col('bid').max().alias('b'))
    z = g.filter((pl.col('a') == 0) & (pl.col('b') == 0)).select('expiration', 'strike', 'right').sort('expiration', 'right', 'strike')
    return g.height, z


AM_ROOTS = {'SPX', 'NDX', 'RUT', 'VIX', 'DJX'}


def _zero_fix_one(api, client, log, st, prog, rec, sym, d, remote, deadline, targets_fn=None, win=None,
                  official_only=False, tag='zerofix') -> bool:
    """一个文件·一天：找出整天 bid、ask 都是 0 的合约；先整天重新请求官方 1 分钟（1 秒文件按原规格），这些合约有报价了就只存
    它们的行到 refetched/；还是 0 就逐笔还原（先抽 3 个正常合约对照：优先前一交易日，文件里没有前一天就用同一天，一致率达标才做），
    每 250 个合约一个文件存 rebuilt/、读回；逐笔也没有的登记已知故障。返回 False = 到时间了，下一轮接着做。"""
    import polars as pl
    from datetime import date as _date
    import rebuild_tick as RB
    try:
        name = remote.rsplit('/', 1)[1][:-len('.parquet')]
        ep, params, _ = T._parse_name(sym, name)
        rec['file'] = remote
        q = WORK / 'f' / remote
        if not q.exists():
            E._dl(api, remote, q)
        off = pl.read_parquet(q)
        n_all, zero = (targets_fn or (lambda o: _zero_contracts(o, d, sym)))(off)
        rec.update(contracts=n_all, zero=zero.height, zero_by_right=dict(zero.group_by('right').len().iter_rows()))
        if not zero.height:
            rec['status'] = '文件里没有要补的合约'
            return True
        p2 = dict(params)
        if win:
            p2['start'], p2['end'] = win
        ms = RB.grid(p2)
        msset = set(ms)
        dd = _date(d // 10000, d // 100 % 100, d % 100)
        st_, en_ = T._hms(params['start']), T._hms(params['end'])
        ivl = params.get('interval') or '1m'
        stem = remote[len(R.REMOTE) + 1:] if remote.startswith(R.REMOTE + '/') else remote
        stem = stem[:-len('.parquet')]
        ds = stem.split('/', 1)[0] if not remote.startswith('partial/') else stem.split('/')[4]
        if 'official' not in rec:
            try:
                lv = T.ENDPOINTS[ep](client, sym, dd, dd, dict(params))
                if win:
                    lv = lv.filter(pl.col('ms_of_day').is_in(list(msset)))
                lvz = lv.join(zero, on=['expiration', 'strike', 'right'], how='inner')
                ok = lvz.group_by('expiration', 'strike', 'right').agg(pl.col('ask').max().alias('a')).filter(pl.col('a') > 0)
                rec['official'] = dict(rows=lv.height, zero_contracts_now_quoted=ok.height)
                if ok.height:
                    keep = lvz.join(ok.select('expiration', 'strike', 'right'), on=['expiration', 'strike', 'right'])
                    rec['file_ref'] = _save_ref(api, keep, ds, sym, d, f'quote{ivl}_{tag}',
                                                dict(request=f'{ds} {sym} {d} expiration=* interval={ivl}', window=win, official_file=remote,
                                                     zero_contracts=zero.height, now_quoted=ok.height), log)
            except Exception as e:  # noqa: BLE001
                rec['official'] = dict(err=f'{T._kind(e)} {type(e).__name__}: {str(e)[:150]}')
            E._save(api, prog, st)
        if official_only:
            return True
        if rec['official'].get('zero_contracts_now_quoted'):
            ref = _read_ref_keys(api, rec.get('file_ref'))
            if ref is not None:
                zero = zero.join(ref, on=['expiration', 'strike', 'right'], how='anti')
        if not zero.height:
            rec['status'] = '重新请求官方后都有报价了，已另存 refetched/'
            return True
        rb = RB.Rebuilder(client, log)
        if 'check' not in rec:
            # 对照日：往前找最近一个有正常报价合约的交易日（前一天也整天为 0 时，如 RUT 2026-02-09 / 10），都没有就用当天
            cd, good = d, None
            for cd in sorted([x for x in off['date'].unique().to_list() if x < d], reverse=True) + [d]:
                po = off.filter((pl.col('date') == cd) & pl.col('ms_of_day').is_in(list(msset)))   # 对照合约要在时间窗里有报价
                good = po.group_by('expiration', 'strike', 'right').agg(pl.col('ask').max().alias('a')).filter(pl.col('a') > 0)
                if good.height >= 3:
                    break
            samp = good.sample(n=min(3, good.height), seed=1) if good.height else good
            pd_ = _date(cd // 10000, cd // 100 % 100, cd % 100)
            chk = []
            for e, kk, rt, _a in samp.iter_rows():
                ed = _date(e // 10000, e // 100 % 100, e % 100)
                o = po.filter((pl.col('expiration') == e) & (pl.col('strike') == kk) & (pl.col('right') == rt)
                              & pl.col('ms_of_day').is_in(list(msset)))
                tk, _ = rb.tick(sym, ed, pd_, f'{kk:.3f}', 'call' if rt == 'C' else 'put', p2)
                r_, _ = RB.asof(tk, ms, o.head(0))
                chk.append(RB.match(o, r_))
            rec['check'], rec['check_day'] = chk, cd
            E._save(api, prog, st)
        if not rec['check'] or min(rec['check']) < RB.MIN_MATCH:
            rec['status'] = f"逐笔对照不达标（{rec['check']}），登记已知故障"
            return True
        template = off.head(0)
        rows = list(zero.iter_rows())
        parts_done = rec.setdefault('parts', {})

        def one(row):
            e, kk, rt = row
            ed = _date(e // 10000, e // 100 % 100, e % 100)
            try:
                tk, _ = rb.tick(sym, ed, dd, f'{kk:.3f}', 'call' if rt == 'C' else 'put', p2)
                r_, _ = RB.asof(tk, ms, template)
                return r_ if r_.height and float((r_['ask'] > 0).mean()) > 0 else None
            except Exception:  # noqa: BLE001
                return None
        for i in range(0, len(rows), CHUNK):
            pn = f'{i // CHUNK:02d}'
            if pn in parts_done:
                continue
            if time.time() > deadline:
                rec['status'] = f'逐笔还原中（{len(parts_done)} / {(len(rows) + CHUNK - 1) // CHUNK} 块）'
                E._save(api, prog, st)
                return False
            with ThreadPoolExecutor(4) as ex:
                got = [x for x in ex.map(one, rows[i:i + CHUNK]) if x is not None]
            info = dict(contracts=len(rows[i:i + CHUNK]), rebuilt=len(got))
            if got:
                df = pl.concat(got)
                rrel = f'{stem}.{tag}_{d}_part{pn}.parquet'
                p = WORK / 'out' / rrel
                p.parent.mkdir(parents=True, exist_ok=True)
                df.write_parquet(p, compression='zstd', compression_level=19)
                pj = p.parent / (p.name + '.json')
                pj.write_text(json.dumps(dict(
                    note=rec.get('note') or '官方文件里这些合约这一天 bid、ask 整天为 0，重新请求仍为 0；本文件由逐笔报价还原，不是官方汇总值。官方文件未改动。',
                    window=win,
                    rule='每个时刻点取 ms_of_day ≤ 该时刻的最后一笔；当天还没有报价的时刻照官方出 0 行',
                    official_file=remote, day=d, check=rec['check'], check_day=rec.get('check_day'), **info, created=E._now()),
                    ensure_ascii=False, indent=1), encoding='utf-8')
                api.batch_bucket_files(repair.BUCKET, add=[(str(p), f'{E.PREFIX}/{rrel}'), (str(pj), f'{E.PREFIX}/{rrel}.json')])
                n = pl.read_parquet(E._dl(api, f'{E.PREFIX}/{rrel}', WORK / 'chk' / rrel)).height
                (WORK / 'chk' / rrel).unlink(missing_ok=True)
                p.unlink(missing_ok=True)
                info.update(file=f'{E.PREFIX}/{rrel}', readback='ok' if n == df.height else f'远端 {n} ≠ {df.height}')
            parts_done[pn] = info
            rec['rebuilt_contracts'] = sum(v['rebuilt'] for v in parts_done.values())
            E._save(api, prog, st)
        rec['status'] = f"逐笔还原 {rec.get('rebuilt_contracts', 0)} / {zero.height} 个合约" + \
            ('，其余逐笔也没有，登记已知故障' if rec.get('rebuilt_contracts', 0) < zero.height else '')
    except Exception as e:  # noqa: BLE001
        rec['status'] = f'出错 {type(e).__name__}: {str(e)[:150]}'
    log('PHASEO 整天为 0 的合约 ' + json.dumps(rec, ensure_ascii=False, default=str)[:1500])
    E._save(api, prog, st)
    return True


def _read_ref_keys(api, ref_path):
    import polars as pl
    if not ref_path:
        return None
    try:
        q = WORK / 'ref' / ref_path
        if not q.exists():
            E._dl(api, ref_path if ref_path.startswith(REF + '/') else f'{REF}/{ref_path}', q)
        return pl.read_parquet(q, columns=['expiration', 'strike', 'right']).unique()
    except Exception:  # noqa: BLE001
        return None


# ------------------------------------------------------------------ 12 月每天新补的短块：整天为 0 的合约（2026-12-24 协调线程要）
DEC_PROG = '_meta/repair/dec_zero.json'
DEC_PREFIX = 'partial/2026-12/'
DEC_DS = ('option_quote_1m/',)          # 只查 1 分钟：1 秒短块大，数据核查线程说 1 秒没有这个毛病


def dec_zero(api, client, log=print, deadline_s: float = 900) -> dict | None:
    """每轮补漏都跑：partial/2026-12/ 下新出现的 1 分钟报价短块逐个读一遍，按天找 bid、ask 整天为 0 的合约
    （上午结算的指数当天到期的不算）；有的就照 _zero_fix_one 重新请求、逐笔还原、另存、读回。读过的文件按路径和大小记下，
    下次只读新的。结果在 bucket _meta/repair/dec_zero.json。"""
    import polars as pl
    t0 = time.time()
    dl = t0 + deadline_s
    WORK.mkdir(parents=True, exist_ok=True)
    st = E._load(api, DEC_PROG, {})
    seen = st.setdefault('seen', {})
    todo = st.setdefault('todo', {})
    files = [(it.path, int(it.size or 0)) for it in api.list_bucket_tree(repair.BUCKET, prefix=DEC_PREFIX, recursive=True)
             if getattr(it, 'type', 'file') == 'file' and it.path.endswith('.parquet')
             and any(f'/{x}' in it.path for x in DEC_DS)]
    new = [(p, z) for p, z in files if seen.get(p) != z]
    for path, size in sorted(new, key=lambda x: x[1]):
        if time.time() > dl:
            break
        q = WORK / 'f' / path
        try:
            E._dl(api, path, q)
            df = pl.read_parquet(q, columns=['date', 'expiration', 'strike', 'right', 'bid', 'ask'])
            sym = path.split('underlying=', 1)[1].split('/', 1)[0]
            for d in sorted(df['date'].unique().to_list()):
                n_all, z = _zero_contracts(df, d, sym)
                if z.height:
                    todo.setdefault(f'{path}|{d}', dict(sym=sym, day=d, remote=path, contracts=n_all, zero_found=z.height))
            seen[path] = size
        except Exception as e:  # noqa: BLE001
            log(f'DECZERO 读 {path} 出错 {type(e).__name__}: {str(e)[:150]}')
        q.unlink(missing_ok=True)
        E._save(api, DEC_PROG, st)
    for k, rec in todo.items():
        if rec.get('status') and not rec['status'].startswith('逐笔还原中'):
            continue
        if time.time() > dl:
            break
        if not _zero_fix_one(api, client, log, st, DEC_PROG, rec, rec['sym'], rec['day'], rec['remote'], dl):
            break
        (WORK / 'f' / rec['remote']).unlink(missing_ok=True)
    st['at'] = E._now()
    E._save(api, DEC_PROG, st)
    log(f"DECZERO 12 月短块：读过 {len(seen)} / {len(files)} 个文件，整天为 0 的文件·日 {len(todo)} 个，"
        f"已处理 {sum(1 for v in todo.values() if v.get('status') and not v['status'].startswith('逐笔还原中'))} 个")
    return st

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
            fl.append(dict(kind='EOD 收盘报价为 0', ds='option_eod', sym=s.split('|')[0], period=v.get('period'), reason=v.get('why')))
    for k, v in st.get('pool_done', {}).items():
        if v.get('status') != '已补':
            fl.append(dict(kind='EOD 收盘报价为 0', ds='option_eod', sym=v['sym'], month=v['month'], reason=v.get('status')))
    for k, v in st.get('greeks_under', {}).items():
        if not str(v.get('status', '')).startswith('重新请求标的价不一样'):
            fl.append(dict(kind='Greeks EOD 标的价取错', ds='option_greeks_eod', sym=v['sym'], day=v['day'], reason=v.get('status'),
                           stored_under=v.get('stored_under'), live_under=v.get('live_under')))
    for k, v in st.get('aug30', {}).items():
        if not str(v.get('status', '')).startswith('重新请求拿到了'):
            fl.append(dict(kind='整天缺失', ds=v['ds'], sym=v['sym'], day=AUG30, reason=v.get('status')))
    for k, v in st.get('zero', {}).items():
        if v.get('zero') and not str(v.get('status', '')).startswith('重新请求官方后都有报价'):
            fl.append(dict(kind='1 分钟报价整天为 0', ds='option_quote_1m', sym=v['sym'], day=v['day'], reason=v.get('status'),
                           zero_contracts=v.get('zero'), rebuilt=v.get('rebuilt_contracts')))
    E._save(api, FAULTS, dict(created=E._now(), entries=fl))
    return fl


def run(api, client, log=print, deadline_s: float = 1500) -> dict:
    t0 = time.time()
    dl = t0 + deadline_s
    WORK.mkdir(parents=True, exist_ok=True)
    st = E._load(api, PROG, {})
    eod = E._list(api, 'option_eod')
    oi = E._list(api, 'option_oi')
    if st.get('restore', {}).get('id') != RESTORE_ID:
        st['restore'] = remap_restore(api, log, st)
        st.pop('remap', None)                # 放回以后按新规则重新核对一遍
        E._save(api, PROG, st)
    if 'remap' not in st:
        st['remap'] = remap_check(api, log, st)
        E._save(api, PROG, st)
    still_check(api, client, log, st, dl)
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
    aug30_and_greeks(api, client, log, st, dl)
    zero_quote_fix(api, client, log, st, dl)
    from eodq_pool_list import ROWS
    syms = {r[0] for r in ROWS}
    months = {(r[0], r[1] // 100, _period(r[1])) for r in ROWS}
    left = [m for m in months if f'{m[0]}|{m[1]}|{m[2]}' not in st.get('pool_done', {})
            and st.get('pool_val', {}).get(f'{m[0]}|{m[2]}', {}).get('source', 'x')]
    left_partial = [x for x in st['partial'] if f'{x[0]}|{x[1]}|{x[2]}' not in st.get('partial_done', {})]
    fl = faults(api, st)
    pd = st.get('pool_done', {})
    filled = sum(v.get('filled_rows', 0) for v in pd.values() if v.get('status') == '已补')
    hole = sum(v.get('hole_rows', 0) for v in pd.values())
    nval = sum(1 for v in st.get('pool_val', {}).values() if v.get('source'))
    pp = st.get('partial_done', {})
    lines = ['### 第二批缺口（池标的收盘报价、成交列为 0、持仓量不全）2026-12-22o', '',
             f"- 12-24 第一次核对要求前后两天都接得上，拿掉了 214 条（其中调整代码 211 条）；改成有一边接得上就算对后重判："
             f"放回 {st.get('restore', {}).get('restored')} 条，仍拿掉 {st.get('restore', {}).get('kept_out')} 条"
             f"（另 3 条代码是别家或前缀的照旧拿掉），整天缺口清单去掉 {st.get('restore', {}).get('dropped_from_remaining')} 条",
             f"- remapped 核对：{st['remap']['checked']} 条，错 {st['remap']['wrong']} 条"
             + (('：' + '；'.join(f"{w['rel'].rsplit('/', 1)[1]} {w['day']} → {w['root']}（{w['verdict']}）" for w in st['remap']['wrong_list']))
                if st['remap']['wrong'] else '')
             + (f"；存疑或代码特殊但通过的 {len(st['remap']['suspect'])} 条：" + '；'.join(f"{w['rel'].rsplit('/', 1)[1]} {w['day']} → {w['root']}（{w['verdict']}）" for w in st['remap']['suspect'][:10])
                if st['remap']['suspect'] else '')
             + '；错的整文件先拷到 remapped/_quarantine/，再从 remapped 去掉那天，那天放回整天缺口清单',
             (f"- repair 记录里仍缺却没进清单的：{st['still'].get('still')} 个文件·日里补进清单 {len(st['still'].get('added', []))} 个；"
              f"1 分钟整天缺的处理：" + '；'.join(f"{v['rel'].rsplit('/', 1)[1]} {v['day']} {v.get('status')}" for v in st['still'].get('done', {}).values())
              if st.get('still') else '- repair 记录核对没做'),
             '- 探针：' + '；'.join(f'{k} {json.dumps(v, ensure_ascii=False)}' for k, v in st['probes'].items()),
             f"- EOD 成交列为 0 的两天：服务端{'现在给了，按天另存 refetched/' if st.get('trade_fixed') else '重新请求仍为 0，登记已知故障'}",
             f"- 成交列为 0 的两天、池标的按逐笔成交汇总：对照 {json.dumps(st.get('tradeagg_val', {}).get('check'), ensure_ascii=False)}；"
             f"已补 {sum(1 for v in st.get('tradeagg_done', {}).values() if v.get('status') == '已补')} 个标的·日",
             f"- 持仓量 / EOD 只有一部分合约的天：查了 {len(pp)} / {len(st['partial'])} 个，重新请求拿到更多并另存的 "
             f"{sum(1 for v in pp.values() if str(v.get('status', '')).startswith('重新请求拿到更多'))} 个",
             f"- 池标的收盘报价为 0：{len(syms)} 只、{len(ROWS)} 个标的·日；对照通过的 {nval} / {len(st.get('pool_val', {}))} 组（标的×季度，2022Q2 以 04-25 分前后）；时点用到 {sorted({v.get('time') for v in st.get('pool_val', {}).values() if v.get('time')})}；"
             f"补了 {sum(1 for v in pd.values() if v.get('status') == '已补')} 个标的·月，{filled} / {hole} 行，读回一致",
             f"- 2019-08-30：查了 {len(st.get('aug30', {}))} 个（数据集·标的），重新请求拿到并另存的 "
             f"{sum(1 for v in st.get('aug30', {}).values() if str(v.get('status', '')).startswith('重新请求拿到了'))} 个，"
             f"文件里其实有的 {sum(1 for v in st.get('aug30', {}).values() if v.get('status') == '文件里其实有 2019-08-30')} 个；"
             f"逐日扫漏掉的原因：{json.dumps(dict(__import__('collections').Counter(x for v in st.get('aug30', {}).values() for x in (v.get('why_missed') or {}).values())), ensure_ascii=False)}",
             f"- Greeks EOD 标的价取错的 {len(BAD_UNDER)} 天：重新请求后标的价变了并另存的 "
             f"{sum(1 for v in st.get('greeks_under', {}).values() if str(v.get('status', '')).startswith('重新请求标的价不一样'))} 天",
             '- 1 分钟报价整天为 0 的合约：' + '；'.join(f"{v['sym']} {v['day']} {v.get('zero')}/{v.get('contracts')} 个（{v.get('zero_by_right')}）："
                                                   f"{v.get('status')}" for v in st.get('zero', {}).values()),
             f"- 登记已知故障 {len(fl)} 条（_meta/repair/known_faults.json）；官方文件没动"]
    if not st.get('trade_fixed') and st.get('tradeagg_val', {}).get('win'):
        tdone = st.get('tradeagg_done', {})
        nsy = len({r.split('/')[1].split('=', 1)[1] for r in eod})
        left_partial = left_partial + ([0] if len(tdone) < 2 * (nsy - 79) * 0.9 else [])
    if any(str(v.get('status', '')).startswith('逐笔还原中') or not v.get('status') for v in st.get('zero', {}).values()) \
            or len(st.get('zero', {})) < len(ZERO_DAYS):
        left_partial = left_partial + [0]
    unfinished = bool(left or left_partial) and time.time() > dl
    if unfinished:
        lines.append(f'- 还没做完：持仓量 {len(left_partial)} 个、收盘报价 {len(left)} 个标的·月，下一轮接着做')
    return dict(unfinished=unfinished, md='\n'.join(lines), results=dict(probes=st['probes'], faults=len(fl)),
                elapsed=round(time.time() - t0))
