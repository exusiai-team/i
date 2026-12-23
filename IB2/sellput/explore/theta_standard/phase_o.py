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
    if not st.get('trade_fixed'):
        fl.append(dict(kind='EOD 成交列为 0', ds='option_eod', sym='全部', day=[20161010, 20170626],
                       reason='重新请求成交列仍为 0；核心标的订阅后可从已存 trade_quote 重算，其余要逐笔成交请求',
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
             '- 探针：' + '；'.join(f'{k} {json.dumps(v, ensure_ascii=False)}' for k, v in st['probes'].items()),
             f"- EOD 成交列为 0 的两天：服务端{'现在给了，按天另存 refetched/' if st.get('trade_fixed') else '重新请求仍为 0，登记已知故障'}",
             f"- 持仓量 / EOD 只有一部分合约的天：查了 {len(pp)} / {len(st['partial'])} 个，重新请求拿到更多并另存的 "
             f"{sum(1 for v in pp.values() if str(v.get('status', '')).startswith('重新请求拿到更多'))} 个",
             f"- 池标的收盘报价为 0：{len(syms)} 只、{len(ROWS)} 个标的·日；对照通过的 {nval} / {len(st.get('pool_val', {}))} 只；"
             f"补了 {sum(1 for v in pd.values() if v.get('status') == '已补')} 个标的·月，{filled} / {hole} 行，读回一致",
             f"- 登记已知故障 {len(fl)} 条（_meta/repair/known_faults.json）；官方文件没动"]
    unfinished = bool(left or left_partial) and time.time() > dl
    if unfinished:
        lines.append(f'- 还没做完：持仓量 {len(left_partial)} 个、收盘报价 {len(left)} 个标的·月，下一轮接着做')
    return dict(unfinished=unfinished, md='\n'.join(lines), results=dict(probes=st['probes'], faults=len(fl)),
                elapsed=round(time.time() - t0))
