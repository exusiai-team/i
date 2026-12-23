"""EOD 收盘报价缺口（2026-12-24）：SPX、SPXW 等期权 EOD 里 bid / ask 两侧同为 0 的月份，查清范围、问 ThetaData、另存补数。

起因：回测（frank-options 分支 bt4，12-23）读 bucket 发现 SPX、SPXW 的 EOD 在 2020-08 → 2021-12 大多数行 bid、ask 为 0
（成交列正常），dte120 与 12 月新下的 dte3650 一样。官方文件一概不动；补的数据单独放、写明来源、读回核对。

步骤（可跨轮续做：进度存 bucket PROG，没做完不写诊断标记，下一轮补漏空档接着做）：
1. scan：全部标的 2019–2023 的 option_eod dte3650 年文件，逐月算「ask > 0」行占比；某月 < FLAG_SHARE 而这只其余月份中位
   ≥ GOOD_SHARE 的月份记为缺口。
2. probe：每只缺口标的取一个缺口日，现在直接问 ThetaData：EOD（看服务端是否已修好）、收盘时点报价 at-time（全部到期日）；
   已存的 Greeks EOD 同月 bid / ask 是否有值。并在相邻正常月的 3 天上，拿各来源和官方 EOD 的 bid / ask 逐值对照，定收盘时点。
3. fill：按来源优先级（服务端 EOD 已修好 > 已存 Greeks EOD > at-time 收盘时点 > 已存 1 分钟报价收盘那一分钟）取对照一致率
   达标的第一个，只给官方 EOD 里 bid、ask 同为 0 的合约·日补 bid / ask（带 source 列），每只每月一个文件：
   rebuilt/option_eod/underlying=<SYM>/year=<YYYY>/<SYM>_eod_closequote_<YYYYMM>.parquet，旁边 .json 记来源、规则、一致率、行数；读回核对。
4. 清单：_meta/repair/eod_quote_gaps.json（标的·月、占比、来源、补了多少、还缺多少）。不碰 remaining.json、不碰官方文件。"""
from __future__ import annotations

import json
import time
from collections import defaultdict
from datetime import date, datetime, timezone

import repair

R, T = repair.R, repair.T
PROG = '_meta/repair/eodq_progress.json'
LIST = '_meta/repair/eod_quote_gaps.json'
PREFIX = 'rebuilt'
YEARS = range(2019, 2024)
FLAG_SHARE, GOOD_SHARE = 0.5, 0.8
MIN_MATCH = 0.90
KEYS = ['date', 'expiration', 'strike', 'right']
QC = ['bid', 'ask', 'bid_size', 'ask_size', 'bid_exchange', 'ask_exchange', 'bid_condition', 'ask_condition']
FIRST = ['SPX', 'SPXW']
WORK = repair.WORK / 'eodq'


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _dl(api, remote: str, local):
    local.parent.mkdir(parents=True, exist_ok=True)
    api.download_bucket_files(repair.BUCKET, [(remote, local)], raise_on_missing_files=True)
    return local


def _load(api, path: str, default):
    p = WORK / ('_' + path.replace('/', '_'))
    try:
        _dl(api, path, p)
        return json.loads(p.read_text(encoding='utf-8'))
    except Exception:  # noqa: BLE001
        return default


def _save(api, path: str, obj):
    p = WORK / ('_' + path.replace('/', '_'))
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    api.batch_bucket_files(repair.BUCKET, add=[(str(p), path)])


def _list(api, ds: str) -> dict[str, int]:
    out = {}
    for it in api.list_bucket_tree(repair.BUCKET, prefix=f'{R.REMOTE}/{ds}', recursive=True):
        if getattr(it, 'type', 'file') == 'file' and it.path.endswith('.parquet'):
            out[it.path[len(R.REMOTE) + 1:]] = int(it.size or 0)
    return out


def _sym(rel: str) -> str:
    return rel.split('/')[1].split('=', 1)[1]


# ------------------------------------------------------------------ 1 scan
def scan(api, log, deadline) -> dict | None:
    import polars as pl
    eod = _list(api, 'option_eod')
    files = sorted(r for r in eod if '_eod_dte3650_' in r and int(r.split('year=')[1][:4]) in YEARS)
    log(f'EODQ scan {len(files)} 个 dte3650 年文件')
    share = defaultdict(dict)    # sym → {YYYYMM: [行, ask>0 占比]}
    for i, rel in enumerate(files):
        if time.time() > deadline:
            return None
        q = WORK / 'scan' / rel
        try:
            _dl(api, f'{R.REMOTE}/{rel}', q)
            g = (pl.scan_parquet(q).select((pl.col('date') // 100).alias('m'), (pl.col('ask') > 0).alias('a'))
                 .group_by('m').agg(pl.len().alias('n'), pl.col('a').mean().alias('s')).collect())
            for m, n, s in g.iter_rows():
                share[_sym(rel)][str(m)] = [int(n), round(float(s), 3)]
        except Exception as e:  # noqa: BLE001
            log(f'EODQ scan {rel} 出错 {type(e).__name__}: {str(e)[:120]}')
        finally:
            q.unlink(missing_ok=True)
        if i % 50 == 0:
            log(f'EODQ scan {i}/{len(files)}')
    flagged = {}
    for s, mm in share.items():
        vals = sorted(v[1] for v in mm.values())
        med = vals[len(vals) // 2] if vals else 0
        bad = sorted(m for m, v in mm.items() if v[1] < FLAG_SHARE and v[0] >= 20)
        if med >= GOOD_SHARE and bad:
            flagged[s] = bad
    log(f'EODQ scan 完：{len(flagged)} 只有收盘报价缺口月份：' + '；'.join(f'{s} {len(v)} 个月' for s, v in sorted(flagged.items())))
    return dict(share=share, flagged=flagged, eod_files=files)


# ------------------------------------------------------------------ 2 probe / 对照
def _eod_rel(eod_files: list[str], sym: str, y: int) -> str | None:
    c = [r for r in eod_files if f'underlying={sym}/' in r and f'year={y}/' in r]
    return c[0] if c else None


def _read_eod(api, rel: str, days: list[int] | None = None, month: int | None = None):
    import polars as pl
    q = WORK / 'eod' / rel
    if not q.exists():
        _dl(api, f'{R.REMOTE}/{rel}', q)
    lf = pl.scan_parquet(q)
    if days:
        lf = lf.filter(pl.col('date').is_in(days))
    if month:
        lf = lf.filter(pl.col('date') // 100 == month)
    return lf.collect()


def _minute_rows(api, rel1m: str, minute_ms: int, days: set[int] | None = None):
    """1 分钟月文件里 ms_of_day == minute_ms 的行（按行组逐块读，内存只装一个行组）。"""
    import polars as pl
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    q = WORK / 'q1m' / rel1m
    _dl(api, f'{R.REMOTE}/{rel1m}', q)
    try:
        f = pq.ParquetFile(q)
        cols = [c for c in ['date', 'ms_of_day', 'expiration', 'strike', 'right', *QC] if c in f.schema_arrow.names]
        parts = []
        for i in range(f.num_row_groups):
            t = f.read_row_group(i, columns=cols)
            t = t.filter(pc.equal(t['ms_of_day'], minute_ms))
            if t.num_rows:
                parts.append(pl.from_arrow(t))
        df = pl.concat(parts) if parts else pl.DataFrame()
        if days and df.height:
            df = df.filter(pl.col('date').is_in(list(days)))
        return df
    finally:
        q.unlink(missing_ok=True)


def _pick_1m(files1m: dict[str, int], sym: str, ym: int) -> str | None:
    y, m = divmod(ym, 100)
    c = [r for r in files1m if f'underlying={sym}/' in r and f'year={y}/month={m:02d}/' in r]
    if not c:
        return None

    def rank(r):
        stem = r.rsplit('/', 1)[1]
        p = T._parse_name(sym, stem[:-len('.parquet')])
        if not p:
            return (-1, -1)
        _, prm, _ = p
        return (int(prm.get('max_dte') or 0), int(prm.get('end', '0')))
    return max(c, key=rank)


def _match(official, src) -> dict:
    """官方 EOD（ask > 0 的行）和来源按合约·日对照：覆盖率与 bid、ask 都逐值相同的比例。"""
    import polars as pl
    o = official.filter(pl.col('ask') > 0).select(*KEYS, 'bid', 'ask')
    if not o.height or not src.height:
        return dict(n=o.height, cover=0.0, match=0.0)
    j = o.join(src.select(*KEYS, pl.col('bid').alias('bid_s'), pl.col('ask').alias('ask_s')), on=KEYS, how='inner')
    if not j.height:
        return dict(n=o.height, cover=0.0, match=0.0)
    eq = ((pl.col('bid') - pl.col('bid_s')).abs() < 1e-9) & ((pl.col('ask') - pl.col('ask_s')).abs() < 1e-9)
    return dict(n=o.height, cover=round(j.height / o.height, 4), match=round(j.select(eq.mean()).item(), 4))


def _norm_src(df):
    import polars as pl
    keep = [c for c in [*KEYS, *QC] if c in df.columns]
    df = df.select(keep)
    for c in ('date', 'expiration'):
        if df.schema[c] != pl.Int32:
            df = df.with_columns(pl.col(c).cast(pl.String).str.replace_all('-', '').str.slice(0, 8).cast(pl.Int32))
    return df.with_columns(pl.col('strike').cast(pl.Float64), pl.col('right').cast(pl.String).str.slice(0, 1).str.to_uppercase())


def _at_time(client, sym, d: int, hhmmss: str, max_dte=3650):
    ds_ = str(d)
    r = client.option_at_time_quote(symbol=sym, expiration='*', start_date=ds_, end_date=ds_, time_of_day=hhmmss,
                                    max_dte=max_dte)
    return _norm_src(r)


def probe(api, client, log, st) -> dict:
    import polars as pl
    eod_files = st['scan']['eod_files']
    files1m = _list(api, 'option_quote_1m')
    gfiles = _list(api, 'option_greeks_eod')
    res = {}
    syms = [s for s in FIRST if s in st['scan']['flagged']] + sorted(s for s in st['scan']['flagged'] if s not in FIRST)
    for sym in syms:
        bad = st['scan']['flagged'][sym]
        share = st['scan']['share'][sym]
        good = sorted(m for m, v in share.items() if v[1] >= GOOD_SHARE)
        first_bad = int(bad[0])
        ref_m = max([int(m) for m in good if int(m) < first_bad] or [int(m) for m in good][:1] or [0])
        rec = dict(bad=bad, ref_month=ref_m)
        try:
            # 缺口月里一个有行的交易日（取中间那个月的第 10 个交易日左右）
            mid = int(bad[len(bad) // 2])
            rel_b = _eod_rel(eod_files, sym, mid // 100)
            eb = _read_eod(api, rel_b, month=mid)
            bd = sorted(eb['date'].unique().to_list())
            day_b = bd[min(9, len(bd) - 1)]
            rec['probe_day'] = day_b
            # 服务端 EOD 现在
            try:
                live = client.option_history_eod(symbol=sym, expiration='*', start_date=str(day_b), end_date=str(day_b),
                                                 right='both', max_dte=3650)
                rec['live_eod'] = dict(rows=live.height, ask_share=round(float((live['ask'] > 0).mean()), 3) if live.height else None)
            except Exception as e:  # noqa: BLE001
                rec['live_eod'] = dict(err=f'{type(e).__name__}: {str(e)[:200]}')
            # 已存 Greeks EOD 同月
            y, m = divmod(mid, 100)
            gr = [r for r in gfiles if f'underlying={sym}/' in r and f'year={y}/month={m:02d}/' in r]
            if gr:
                q = WORK / 'g' / gr[0]
                _dl(api, f'{R.REMOTE}/{gr[0]}', q)
                g = pl.read_parquet(q, columns=[c for c in ['date', 'ask'] if True])
                q.unlink(missing_ok=True)
                rec['greeks_eod'] = dict(file=gr[0].rsplit('/', 1)[1], rows=g.height,
                                         ask_share=round(float((g['ask'] > 0).mean()), 3) if g.height else None)
            # 对照：相邻正常月 3 天
            rel_r = _eod_rel(eod_files, sym, ref_m // 100)
            er = _read_eod(api, rel_r, month=ref_m)
            rdays = sorted(er['date'].unique().to_list())
            vdays = [rdays[len(rdays) // 4], rdays[len(rdays) // 2], rdays[-2]] if len(rdays) >= 4 else rdays
            ev = er.filter(pl.col('date').is_in(vdays))
            rec['check_days'] = vdays
            r1m = _pick_1m(files1m, sym, ref_m)
            rec['ref_1m_file'] = r1m.rsplit('/', 1)[1] if r1m else None
            cand = {}
            if r1m:
                win_end = r1m.rsplit('/', 1)[1].split('_quote_1m_')[1].split('_')[0].split('-')[1]
                mins = [win_end] + (['1600'] if win_end != '1600' else [])   # 平手时取时间窗末（指数 16:15）
                for hm in mins:
                    ms = (int(hm[:2]) * 3600 + int(hm[2:]) * 60) * 1000
                    src = _norm_src(_minute_rows(api, r1m, ms, set(vdays)))
                    cand[f'1m_{hm}'] = _match(ev, src)
            # at-time（全部到期日）在对照日上
            best_hm = None
            if cand:
                best_hm = max(cand, key=lambda k: cand[k]['match']).split('_')[1]
            for hm in ([best_hm] if best_hm else ['1615', '1600']):
                try:
                    src = pl.concat([_at_time(client, sym, d, f'{hm[:2]}:{hm[2:]}:00') for d in vdays])
                    cand[f'at_{hm}'] = _match(ev, src)
                except Exception as e:  # noqa: BLE001
                    cand[f'at_{hm}'] = dict(err=f'{type(e).__name__}: {str(e)[:200]}')
            # at-time 在缺口日有没有报价
            if best_hm:
                try:
                    a = _at_time(client, sym, day_b, f'{best_hm[:2]}:{best_hm[2:]}:00')
                    rec['at_on_gap_day'] = dict(rows=a.height, ask_share=round(float((a['ask'] > 0).mean()), 3) if a.height else None)
                except Exception as e:  # noqa: BLE001
                    rec['at_on_gap_day'] = dict(err=f'{type(e).__name__}: {str(e)[:200]}')
            rec['check'] = cand
            rec['best_minute'] = best_hm
            # 定来源
            src_ = None
            le = rec.get('live_eod', {})
            if le.get('ask_share') and le['ask_share'] >= GOOD_SHARE:
                src_ = 'live_eod'
            elif rec.get('greeks_eod', {}).get('ask_share') and rec['greeks_eod']['ask_share'] >= GOOD_SHARE:
                src_ = 'greeks_eod'
            elif best_hm and cand.get(f'at_{best_hm}', {}).get('match', 0) >= MIN_MATCH \
                    and rec.get('at_on_gap_day', {}).get('ask_share') and rec['at_on_gap_day']['ask_share'] >= 0.3:
                src_ = f'at_{best_hm}'
            elif best_hm and cand.get(f'1m_{best_hm}', {}).get('match', 0) >= MIN_MATCH:
                src_ = f'1m_{best_hm}'
            rec['source'] = src_
        except Exception as e:  # noqa: BLE001
            rec['err'] = f'{type(e).__name__}: {str(e)[:200]}'
            rec['source'] = None
        res[sym] = rec
        log('EODQ probe ' + json.dumps({sym: rec}, ensure_ascii=False, default=str))
    return res


# ------------------------------------------------------------------ 3 fill
def fill_month(api, client, log, st, sym: str, ym: int, files1m: dict) -> dict:
    import polars as pl
    import pyarrow.parquet as pq  # noqa: F401
    pr = st['probe'][sym]
    src = pr['source']
    rel = _eod_rel(st['scan']['eod_files'], sym, ym // 100)
    off = _read_eod(api, rel, month=ym)
    hole = off.filter((pl.col('bid') == 0) & (pl.col('ask') == 0)).select(*KEYS)
    days = sorted(off['date'].unique().to_list())
    out = dict(sym=sym, month=ym, source=src, official_rows=off.height, hole_rows=hole.height)
    if src.startswith('1m_'):
        hm = src.split('_')[1]
        r1m = _pick_1m(files1m, sym, ym)
        if not r1m:
            out['status'] = '这个月没有 1 分钟报价文件'
            return out
        ms = (int(hm[:2]) * 3600 + int(hm[2:]) * 60) * 1000
        s = _norm_src(_minute_rows(api, r1m, ms))
        out['src_file'] = r1m
    elif src.startswith('at_'):
        hm = src.split('_')[1]
        s = pl.concat([_at_time(client, sym, d, f'{hm[:2]}:{hm[2:]}:00') for d in days])
    elif src == 'live_eod':
        a, b = str(days[0]), str(days[-1])
        s = _norm_src(client.option_history_eod(symbol=sym, expiration='*', start_date=a, end_date=b, right='both', max_dte=3650))
    elif src == 'greeks_eod':
        y, m = divmod(ym, 100)
        gr = [r for r in _list(api, 'option_greeks_eod') if f'underlying={sym}/' in r and f'year={y}/month={m:02d}/' in r]
        q = WORK / 'g' / gr[0]
        _dl(api, f'{R.REMOTE}/{gr[0]}', q)
        s = _norm_src(pl.read_parquet(q))
        q.unlink(missing_ok=True)
    else:
        out['status'] = '没有可用来源'
        return out
    s = s.filter(pl.col('ask') > 0).unique(subset=KEYS, keep='last')
    f = hole.join(s, on=KEYS, how='inner').with_columns(pl.lit(src).alias('source'), pl.lit(sym).alias('symbol'))
    out['filled_rows'] = f.height
    out['left_rows'] = hole.height - f.height
    if not f.height:
        out['status'] = '来源里没有这些合约·日的有效报价'
        return out
    y = ym // 100
    rrel = f'option_eod/underlying={sym}/year={y}/{sym}_eod_closequote_{ym}.parquet'
    p = WORK / 'out' / rrel
    p.parent.mkdir(parents=True, exist_ok=True)
    f.write_parquet(p, compression='zstd', compression_level=19)
    meta = dict(note='ThetaData 官方 EOD 文件里这些合约·日的收盘 bid / ask 两侧同为 0（服务端 EOD 没给收盘报价）；'
                     '本文件只补 bid / ask 等报价列，来源见 source 列。官方文件未改动。',
                official_file=f'{R.REMOTE}/{rel}', source=src, created=_now(),
                rule={'1m': '同一合约·日已存 1 分钟报价里收盘那一分钟的行（该时刻以前最后一笔 NBBO）',
                      'at': 'ThetaData at-time 报价（该时刻以前最后一笔 NBBO），全部到期日',
                      'live': '现在重新请求 ThetaData EOD', 'greeks': '已存 Greeks EOD 的收盘报价'}.get(src.split('_')[0], src),
                check=pr.get('check'), check_days=pr.get('check_days'), ref_month=pr.get('ref_month'),
                rows=f.height, hole_rows=hole.height, keys=KEYS)
    pj = p.parent / (p.name + '.json')
    pj.write_text(json.dumps(meta, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    api.batch_bucket_files(repair.BUCKET, add=[(str(p), f'{PREFIX}/{rrel}'), (str(pj), f'{PREFIX}/{rrel}.json')])
    q = WORK / 'check' / rrel
    try:
        _dl(api, f'{PREFIX}/{rrel}', q)
        n = pl.read_parquet(q).height
        out['readback'] = 'ok' if n == f.height else f'远端 {n} 行 ≠ {f.height}'
    except Exception as e:  # noqa: BLE001
        out['readback'] = f'读回出错 {type(e).__name__}'
    finally:
        q.unlink(missing_ok=True)
        p.unlink(missing_ok=True)
    out['file'] = f'{PREFIX}/{rrel}'
    out['status'] = '已补' if out['readback'] == 'ok' else '读回不一致'
    return out


def run(api, client, log=print, deadline_s: float = 1500) -> dict:
    t0 = time.time()
    deadline = t0 + deadline_s
    WORK.mkdir(parents=True, exist_ok=True)
    st = _load(api, PROG, {})
    if not st.get('scan'):
        sc = scan(api, log, deadline)
        if sc is None:
            return dict(unfinished=True, md='', results={}, elapsed=round(time.time() - t0))
        st['scan'] = sc
        _save(api, PROG, st)
    if not st.get('probe'):
        st['probe'] = probe(api, client, log, st)
        st.setdefault('fills', {})
        _save(api, PROG, st)
    files1m = _list(api, 'option_quote_1m')
    todo = []
    order = [s for s in FIRST if s in st['scan']['flagged']] + sorted(s for s in st['scan']['flagged'] if s not in FIRST)
    for s in order:
        if not st['probe'].get(s, {}).get('source'):
            continue
        for m in st['scan']['flagged'][s]:
            if f'{s}|{m}' not in st['fills']:
                todo.append((s, int(m)))
    for s, m in todo:
        if time.time() > deadline:
            break
        try:
            r = fill_month(api, client, log, st, s, m, files1m)
        except Exception as e:  # noqa: BLE001
            r = dict(sym=s, month=m, status=f'出错 {type(e).__name__}: {str(e)[:200]}')
        log('EODQ fill ' + json.dumps(r, ensure_ascii=False, default=str))
        if not str(r.get('status', '')).startswith('出错'):
            st['fills'][f'{s}|{m}'] = r
        _save(api, PROG, st)
    left = [x for x in todo if f'{x[0]}|{x[1]}' not in st['fills']]
    # 清单
    gl = []
    for s, ms in sorted(st['scan']['flagged'].items()):
        for m in ms:
            fr = st['fills'].get(f'{s}|{m}', {})
            gl.append(dict(sym=s, month=int(m), ask_share=st['scan']['share'][s][m][1], rows=st['scan']['share'][s][m][0],
                           source=st['probe'].get(s, {}).get('source'), filled=fr.get('filled_rows'), left=fr.get('left_rows'),
                           hole=fr.get('hole_rows'), status=fr.get('status', '未做'), file=fr.get('file')))
    _save(api, LIST, dict(created=_now(), note='EOD 收盘 bid / ask 两侧为 0 的标的·月；补数在 rebuilt/option_eod/…_eod_closequote_<YYYYMM>.parquet',
                          entries=gl))
    md = _md(st, gl, left)
    return dict(unfinished=bool(left) and time.time() > deadline, md=md, results=dict(probe=st['probe'], list=gl),
                elapsed=round(time.time() - t0))


def _md(st, gl, left) -> str:
    fl = st['scan']['flagged']
    lines = ['### EOD 收盘报价缺口 2026-12-22m', '',
             f"- 扫了 {len(st['scan']['eod_files'])} 个 dte3650 年文件（2019–2023）；收盘 bid / ask 大片为 0 的：{len(fl)} 只、"
             f"{sum(len(v) for v in fl.values())} 个标的·月", '']
    for s in [x for x in FIRST if x in fl] + sorted(x for x in fl if x not in FIRST):
        pr = st['probe'].get(s, {})
        ms = fl[s]
        rows = [g for g in gl if g['sym'] == s]
        filled = sum(g['filled'] or 0 for g in rows)
        hole = sum(g['hole'] or 0 for g in rows)
        lines.append(f"- **{s}** {ms[0]}–{ms[-1]}（{len(ms)} 个月）：现在问 ThetaData EOD {json.dumps(pr.get('live_eod'), ensure_ascii=False)}；"
                     f"已存 Greeks EOD {json.dumps(pr.get('greeks_eod'), ensure_ascii=False)}；缺口日 at-time {json.dumps(pr.get('at_on_gap_day'), ensure_ascii=False)}；"
                     f"相邻正常月对照 {json.dumps(pr.get('check'), ensure_ascii=False)}；用的来源 {pr.get('source')}；"
                     f"补上 {filled} / {hole} 行（{sum(1 for g in rows if g['status'] == '已补')} 个月读回一致）")
    if left:
        lines.append(f'- 还没做完 {len(left)} 个标的·月，下一轮接着做')
    lines.append('- 清单在 bucket _meta/repair/eod_quote_gaps.json；官方文件、remaining.json 都没动')
    return '\n'.join(lines)
